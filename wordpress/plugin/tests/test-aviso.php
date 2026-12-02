<?php
/**
 * Confirmación: el aviso firmado del backend (firma, antigüedad, idempotencia, monto contra el cobro y el pedido).
 *
 * @package PagaConCodi
 */

/** El cobro del vector, guardado como lo guarda el plugin. */
function cobro_guardado( array $cambios = array() ) {
	return array_merge(
		array(
			'id'        => '0123456789abcdef0123',
			'pedido'    => 'wc-1042',
			'pedido_wc' => 1042,
			'centavos'  => 485000,
			'concepto'  => 'Inscripción 2027',
			'medio'     => 'push',
			'estado'    => 'PENDIENTE',
			'celular'   => '•• •••• ••78',
		),
		$cambios
	);
}

/** Un aviso firmado con el secreto del vector (cuerpo propio). */
function aviso_firmado( array $cobro, $id = 'aviso_0123456789abcdef0123', $ts = null ) {
	$v      = vector_firma();
	$ts     = null === $ts ? time() : $ts;
	$cuerpo = json_encode( array( 'type' => 'cobro.pagado', 'cobro' => $cobro ), JSON_UNESCAPED_UNICODE );
	return array(
		'cuerpo' => $cuerpo,
		'enc'    => array(
			'webhook-id'        => $id,
			'webhook-timestamp' => (string) $ts,
			'webhook-signature' => Paga_Con_Codi_Logica::firmar( $v['secreto'], $id, $ts, $cuerpo ),
		),
	);
}

prueba(
	'aviso_firmado_marca_pagado_una_sola_vez',
	function () {
		$v = vector_firma();
		$a = new Almacen_Memoria();
		$a->guardar( cobro_guardado() );
		$r = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'], $a );
		igual( 200, $r['status'] );
		igual( 'pagado', $r['accion'] );
		igual( 'PAGADO', $a->obtener( '0123456789abcdef0123' )['estado'] );
		igual( 'RASTREO-FICTICIO', $a->obtener( '0123456789abcdef0123' )['clave_rastreo'] );
		$otra = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'], $a );
		igual( true, $otra['respuesta']['repetido'] );
		igual( null, $otra['accion'] );
	}
);

prueba(
	'aviso_con_monto_distinto_o_sin_monto_queda_por_revisar',
	function () {
		foreach ( array( 'distinto' => 47, 'sin monto' => null ) as $nombre => $monto ) {
			$a = new Almacen_Memoria();
			$a->guardar( cobro_guardado() );
			$c = array( 'id' => '0123456789abcdef0123', 'pedido' => 'wc-1042', 'estado' => 'PAGADO' );
			if ( null !== $monto ) {
				$c['monto'] = $monto;
			}
			$f = aviso_firmado( $c );
			$r = Paga_Con_Codi_Logica::procesar_aviso( vector_firma()['secreto'], $f['enc'], $f['cuerpo'], time(), $a );
			igual( 'revisar', $r['accion'], $nombre );
			igual( 'REVISAR', $a->obtener( '0123456789abcdef0123' )['estado'], $nombre );
		}
	}
);

prueba(
	'aviso_de_cobro_desconocido_no_gasta_su_webhook_id',
	function () {
		$v = vector_firma();
		$a = new Almacen_Memoria();
		$r = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'], $a );
		igual( 404, $r['status'] );
		igual( array(), $a->avisos );
		$a->guardar( cobro_guardado() );
		$r = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'], $a );
		igual( 'pagado', $r['accion'] );
	}
);

prueba(
	'aviso_sin_firma_o_viejo_no_toca_nada',
	function () {
		$v = vector_firma();
		$a = new Almacen_Memoria();
		$a->guardar( cobro_guardado() );
		$r = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'] + 3600, $a );
		igual( 401, $r['status'] );
		$r = Paga_Con_Codi_Logica::procesar_aviso( $v['secreto'], array(), $v['cuerpo'], $v['timestamp'], $a );
		igual( 401, $r['status'] );
		igual( 'PENDIENTE', $a->obtener( '0123456789abcdef0123' )['estado'] );
		igual( array(), $a->avisos );
	}
);

prueba(
	'ruta_aviso_pasa_el_pedido_de_woocommerce_a_procesando',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		Paga_Con_Codi_Cobros::$almacen->guardar( cobro_guardado() );
		$orden                               = new Orden_Falsa( 1042, '4850.00' );
		$GLOBALS['wp_dobles']['ordenes'][1042] = $orden;
		$f = aviso_firmado( array( 'id' => '0123456789abcdef0123', 'pedido' => 'wc-1042', 'monto' => 4850, 'estado' => 'PAGADO', 'claveRastreo' => 'RASTREO-FICTICIO' ) );
		$r = Paga_Con_Codi_Cobros::aviso( new WP_REST_Request( array(), $f['enc'], $f['cuerpo'] ) );
		igual( 200, $r->get_status() );
		igual( 'processing', $orden->estado );
		igual( 'RASTREO-FICTICIO', $orden->pagado_con );
		$r = Paga_Con_Codi_Cobros::aviso( new WP_REST_Request( array(), $f['enc'], $f['cuerpo'] ) );
		igual( true, $r->get_data()['repetido'] );
	}
);

prueba(
	'ruta_aviso_con_total_del_pedido_cambiado_lo_deja_en_espera',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		Paga_Con_Codi_Cobros::$almacen->guardar( cobro_guardado() );
		$orden                                 = new Orden_Falsa( 1042, '5000.00' );
		$GLOBALS['wp_dobles']['ordenes'][1042] = $orden;
		$f = aviso_firmado( array( 'id' => '0123456789abcdef0123', 'pedido' => 'wc-1042', 'monto' => 4850, 'estado' => 'PAGADO' ) );
		Paga_Con_Codi_Cobros::aviso( new WP_REST_Request( array(), $f['enc'], $f['cuerpo'] ) );
		igual( 'on-hold', $orden->estado );
		igual( null, $orden->pagado_con );
	}
);
