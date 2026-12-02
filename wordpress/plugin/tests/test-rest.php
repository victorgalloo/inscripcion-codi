<?php
/**
 * Rutas REST del plugin con un backend falso: nonce, «sí» de la familia, monto del servidor, celular enmascarado,
 * límite, consulta de respaldo y pedido de WooCommerce.
 *
 * @package PagaConCodi
 */

/** Backend falso: guarda lo que se le pidió y responde como wordpress/aws/cobros/app.py. */
final class Backend_Falso {
	public $llamadas = array();
	public $estado   = 'PENDIENTE';
	public $monto    = null;
	public function __invoke( $url, $args ) {
		$this->llamadas[] = array( $url, $args );
		$cuerpo = isset( $args['body'] ) ? json_decode( $args['body'], true ) : null;
		if ( 'POST' === $args['method'] ) {
			$r = array(
				'id'       => '0123456789abcdef0123',
				'pedido'   => $cuerpo['pedido'],
				'medio'    => isset( $cuerpo['celular'] ) ? 'push' : 'qr',
				'monto'    => $cuerpo['monto'],
				'concepto' => $cuerpo['concepto'],
				'estado'   => 'PENDIENTE',
				'expiraEn' => 1765001800,
			);
			$r += isset( $cuerpo['celular'] ) ? array( 'celular' => '•• •••• ••' . substr( $cuerpo['celular'], -2 ) ) : array( 'qrString' => '{"TYP":20,"v":{"DEV":"ficticio"}}' );
			$this->monto = $cuerpo['monto'];
			$this->pedido = $cuerpo['pedido'];
			return array( 'response' => array( 'code' => 201 ), 'body' => json_encode( $r ) );
		}
		return array(
			'response' => array( 'code' => 200 ),
			'body'     => json_encode( array( 'id' => '0123456789abcdef0123', 'pedido' => $this->pedido, 'monto' => $this->monto, 'estado' => $this->estado ) ),
		);
	}
	public $pedido = '';
	public function cuerpo( $i = 0 ) { return json_decode( $this->llamadas[ $i ][1]['body'], true ); }
}

function preparar_rest() {
	update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
	$b                           = new Backend_Falso();
	Paga_Con_Codi_Cobros::$http = $b;
	return $b;
}

function peticion( array $params ) {
	return new WP_REST_Request( $params, array( 'X-WP-Nonce' => 'nonce-bueno' ) );
}

function boton_prueba( $centavos = 485000, $concepto = 'Inscripción 2027' ) {
	return Paga_Con_Codi_Logica::firmar_boton( Paga_Con_Codi_Cobros::llave_botones(), $centavos, $concepto );
}

prueba(
	'rest_sin_nonce_o_con_nonce_malo_es_403',
	function () {
		$sin = Paga_Con_Codi_Cobros::nonce_valido( new WP_REST_Request( array() ) );
		igual( 403, $sin->get_error_data()['status'] );
		$malo = Paga_Con_Codi_Cobros::nonce_valido( new WP_REST_Request( array(), array( 'X-WP-Nonce' => 'otro' ) ) );
		verdad( is_wp_error( $malo ) );
		igual( true, Paga_Con_Codi_Cobros::nonce_valido( peticion( array() ) ) );
	}
);

prueba(
	'push_sin_el_si_de_la_familia_no_llama_al_backend',
	function () {
		$b = preparar_rest();
		foreach ( array( null, false, '0', 'no' ) as $acepta ) {
			$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'celular' => '5512345678', 'acepta' => $acepta ) ) );
			igual( 'paga_con_codi_acepta', $r->get_error_code() );
		}
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'celular' => '55', 'acepta' => true ) ) );
		igual( 'paga_con_codi_celular', $r->get_error_code() );
		igual( array(), $b->llamadas );
	}
);

prueba(
	'el_monto_y_el_concepto_salen_del_servidor_no_del_navegador',
	function () {
		$b = preparar_rest();
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'medio' => 'qr', 'monto' => '1', 'concepto' => 'Otro' ) ) );
		igual( 201, $r->get_status() );
		igual( 4850, $b->cuerpo()['monto'] );
		igual( 'Inscripción 2027', $b->cuerpo()['concepto'] );
		igual( 'https://abc123.execute-api.us-east-1.amazonaws.com/cobros', $b->llamadas[0][0] );
		igual( 0, $b->llamadas[0][1]['redirection'] );
		$alterado = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba() . 'x', 'medio' => 'qr' ) ) );
		igual( 'paga_con_codi_boton', $alterado->get_error_code() );
		igual( 1, count( $b->llamadas ) );
	}
);

prueba(
	'push_guarda_y_devuelve_el_celular_enmascarado',
	function () {
		$b = preparar_rest();
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'celular' => '55 1234 5678', 'acepta' => '1' ) ) );
		igual( 201, $r->get_status() );
		igual( '5512345678', $b->cuerpo()['celular'] ); // Solo al backend, del servidor de WordPress.
		igual( '•• •••• ••78', $r->get_data()['celular'] );
		verdad( false === strpos( json_encode( $r->get_data() ), '5512345678' ) );
		verdad( false === strpos( json_encode( Paga_Con_Codi_Cobros::$almacen->cobros ), '5512345678' ) );
		verdad( false === strpos( json_encode( $r->get_data() ), 'llave-del-sitio' ) );
		igual( 'Bearer llave-del-sitio-de-prueba-ficticia', $b->llamadas[0][1]['headers']['Authorization'] );
	}
);

prueba(
	'qr_devuelve_el_qrstring_para_dibujarlo',
	function () {
		preparar_rest();
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'medio' => 'qr' ) ) );
		igual( 'qr', $r->get_data()['medio'] );
		igual( '{"TYP":20,"v":{"DEV":"ficticio"}}', $r->get_data()['qrString'] );
	}
);

prueba(
	'backend_que_responde_otro_monto_no_se_guarda',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		Paga_Con_Codi_Cobros::$http = function ( $url, $args ) {
			return array( 'response' => array( 'code' => 201 ), 'body' => json_encode( array( 'id' => '0123456789abcdef0123', 'monto' => 1, 'medio' => 'qr' ) ) );
		};
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'medio' => 'qr' ) ) );
		igual( 'paga_con_codi_backend', $r->get_error_code() );
		igual( array(), Paga_Con_Codi_Cobros::$almacen->cobros );
	}
);

prueba(
	'limite_de_solicitudes_por_celular',
	function () {
		$b = preparar_rest();
		$_SERVER['REMOTE_ADDR'] = '203.0.113.7';
		for ( $i = 0; $i < 3; $i++ ) {
			igual( 201, Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'celular' => '5512345678', 'acepta' => true ) ) )->get_status() );
		}
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'celular' => '5512345678', 'acepta' => true ) ) );
		igual( 'paga_con_codi_limite', $r->get_error_code() );
		igual( 3, count( $b->llamadas ) );
	}
);

prueba(
	'consulta_de_respaldo_confirma_el_pago_y_mueve_el_pedido',
	function () {
		$b                                     = preparar_rest();
		$orden                                 = new Orden_Falsa( 1042, '4850.00' );
		$GLOBALS['wp_dobles']['ordenes'][1042] = $orden;
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'pedido_wc' => 1042, 'clave' => 'wc_order_clave', 'medio' => 'qr' ) ) );
		igual( 201, $r->get_status() );
		igual( 4850, $b->cuerpo()['monto'] ); // El total del pedido, leído en el servidor.
		igual( 'Pedido 1042', $b->cuerpo()['concepto'] );
		igual( 'wc-1042', $b->cuerpo()['pedido'] );
		igual( '0123456789abcdef0123', $orden->meta['_paga_con_codi_cobro'] );

		$c = Paga_Con_Codi_Cobros::consultar( peticion( array( 'id' => '0123456789abcdef0123' ) ) );
		igual( 'PENDIENTE', $c->get_data()['estado'] );
		$b->estado                          = 'PAGADO';
		$GLOBALS['wp_dobles']['transients'] = array(); // Pasaron los 4 segundos.
		$c = Paga_Con_Codi_Cobros::consultar( peticion( array( 'id' => '0123456789abcdef0123' ) ) );
		igual( array( 'id' => '0123456789abcdef0123', 'estado' => 'PAGADO' ), $c->get_data() );
		igual( 'processing', $orden->estado );
		igual( 'GET', $b->llamadas[2][1]['method'] );
		igual( 'https://abc123.execute-api.us-east-1.amazonaws.com/cobros/0123456789abcdef0123', $b->llamadas[2][0] );
	}
);

prueba(
	'consulta_dentro_de_4_segundos_no_vuelve_a_llamar_al_backend',
	function () {
		$b = preparar_rest();
		Paga_Con_Codi_Cobros::crear( peticion( array( 'boton' => boton_prueba(), 'medio' => 'qr' ) ) );
		Paga_Con_Codi_Cobros::consultar( peticion( array( 'id' => '0123456789abcdef0123' ) ) );
		Paga_Con_Codi_Cobros::consultar( peticion( array( 'id' => '0123456789abcdef0123' ) ) );
		igual( 2, count( $b->llamadas ) );
	}
);

prueba(
	'pedido_de_otra_pasarela_clave_mala_o_ya_pagado_no_se_cobra',
	function () {
		$b                                     = preparar_rest();
		$orden                                 = new Orden_Falsa( 7, '100.00' );
		$GLOBALS['wp_dobles']['ordenes'][7]    = $orden;
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'pedido_wc' => 7, 'clave' => 'otra', 'medio' => 'qr' ) ) );
		igual( 'paga_con_codi_pedido', $r->get_error_code() );
		$orden->estado = 'processing';
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'pedido_wc' => 7, 'clave' => 'wc_order_clave', 'medio' => 'qr' ) ) );
		igual( 'paga_con_codi_pedido', $r->get_error_code() );
		$orden->estado = 'pending';
		$orden->moneda = 'USD';
		$r = Paga_Con_Codi_Cobros::crear( peticion( array( 'pedido_wc' => 7, 'clave' => 'wc_order_clave', 'medio' => 'qr' ) ) );
		igual( 'paga_con_codi_pedido', $r->get_error_code() );
		igual( array(), $b->llamadas );
	}
);
