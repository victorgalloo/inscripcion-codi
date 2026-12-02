<?php
/**
 * Lógica pura: firma, montos, celular, peticiones al backend, botón firmado.
 *
 * @package PagaConCodi
 */

function ajustes_prueba( array $cambios = array() ) {
	return array_merge(
		array(
			'url_api'        => 'https://abc123.execute-api.us-east-1.amazonaws.com',
			'sitio_id'       => 'colegio-demo',
			'llave_sitio'    => 'llave-del-sitio-de-prueba-ficticia',
			'secreto_aviso'  => 'whsec_' . base64_encode( 'secreto-aviso-al-sitio-32-bytes!' ),
			'beneficiario'   => 'Colegio Ejemplo, S.C. (ficticio)',
			'url_privacidad' => 'https://colegio.example/aviso',
		),
		$cambios
	);
}

function vector_firma() {
	return json_decode( file_get_contents( __DIR__ . '/vector-firma.json' ), true );
}

function encabezados_vector( array $v, array $cambios = array() ) {
	return array_merge(
		array(
			'webhook-id'        => $v['webhookId'],
			'webhook-timestamp' => (string) $v['timestamp'],
			'webhook-signature' => $v['firma'],
		),
		$cambios
	);
}

prueba(
	'firma_del_aviso_igual_que_firma_py',
	function () {
		$v = vector_firma();
		igual( $v['firma'], Paga_Con_Codi_Logica::firmar( $v['secreto'], $v['webhookId'], $v['timestamp'], $v['cuerpo'] ) );
		$r = Paga_Con_Codi_Logica::verificar_firma( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $v['timestamp'] + 10 );
		igual( true, $r['ok'] );
		igual( $v['webhookId'], $r['id'] );
	}
);

prueba(
	'firma_mala_vieja_o_sin_encabezados_se_rechaza',
	function () {
		$v = vector_firma();
		$ts = $v['timestamp'];
		$casos = array(
			'cuerpo cambiado'  => array( $v['secreto'], encabezados_vector( $v ), str_replace( '4850', '1', $v['cuerpo'] ), $ts ),
			'otro secreto'     => array( 'whsec_' . base64_encode( 'otro-secreto-de-prueba-32-bytes!' ), encabezados_vector( $v ), $v['cuerpo'], $ts ),
			'vieja'            => array( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $ts + 301 ),
			'del futuro'       => array( $v['secreto'], encabezados_vector( $v ), $v['cuerpo'], $ts - 301 ),
			'sin firma'        => array( $v['secreto'], encabezados_vector( $v, array( 'webhook-signature' => '' ) ), $v['cuerpo'], $ts ),
			'timestamp texto'  => array( $v['secreto'], encabezados_vector( $v, array( 'webhook-timestamp' => 'ayer' ) ), $v['cuerpo'], $ts ),
			'v2 en vez de v1'  => array( $v['secreto'], encabezados_vector( $v, array( 'webhook-signature' => 'v2,' . substr( $v['firma'], 3 ) ) ), $v['cuerpo'], $ts ),
			'secreto vacío'    => array( '', encabezados_vector( $v ), $v['cuerpo'], $ts ),
		);
		foreach ( $casos as $nombre => $c ) {
			$r = Paga_Con_Codi_Logica::verificar_firma( $c[0], $c[1], $c[2], $c[3] );
			igual( false, $r['ok'], $nombre );
		}
	}
);

prueba(
	'firma_acepta_varias_firmas_y_encabezados_con_mayusculas_o_guion_bajo',
	function () {
		$v   = vector_firma();
		$enc = array(
			'Webhook-Id'        => $v['webhookId'],
			'WEBHOOK_TIMESTAMP' => (string) $v['timestamp'],
			'webhook-signature' => 'v1,AAAA ' . $v['firma'],
		);
		igual( true, Paga_Con_Codi_Logica::verificar_firma( $v['secreto'], $enc, $v['cuerpo'], $v['timestamp'] )['ok'] );
	}
);

prueba(
	'montos_en_centavos_y_sin_monto_nunca_coincide',
	function () {
		igual( 485000, Paga_Con_Codi_Logica::a_centavos( '4850.00' ) );
		igual( 485000, Paga_Con_Codi_Logica::a_centavos( 4850 ) );
		igual( 1, Paga_Con_Codi_Logica::a_centavos( 0.01 ) );
		verdad( Paga_Con_Codi_Logica::montos_coinciden( 4850, '4850.00' ) );
		verdad( Paga_Con_Codi_Logica::montos_coinciden( 0.1 + 0.2, 0.3 ) );
		verdad( ! Paga_Con_Codi_Logica::montos_coinciden( 4850, 4850.01 ) );
		foreach ( array( null, '', 'abc', true, array(), '-5', '4,850' ) as $malo ) {
			verdad( ! Paga_Con_Codi_Logica::montos_coinciden( $malo, 4850 ), var_export( $malo, true ) );
		}
	}
);

prueba(
	'monto_y_concepto_validos',
	function () {
		igual( null, Paga_Con_Codi_Logica::error_monto( '4850' ) );
		igual( null, Paga_Con_Codi_Logica::error_monto( '0.01' ) );
		igual( 'monto_rango', Paga_Con_Codi_Logica::error_monto( '0' ) );
		igual( 'monto_rango', Paga_Con_Codi_Logica::error_monto( '1000000.01' ) );
		igual( 'monto_decimales', Paga_Con_Codi_Logica::error_monto( '10.555' ) );
		igual( null, Paga_Con_Codi_Logica::error_concepto( 'Inscripción 2027' ) );
		igual( null, Paga_Con_Codi_Logica::error_concepto( str_repeat( 'ñ', 40 ) ) ); // 40 caracteres, 80 bytes.
		igual( 'concepto_largo', Paga_Con_Codi_Logica::error_concepto( str_repeat( 'x', 41 ) ) );
		igual( 'concepto_vacio', Paga_Con_Codi_Logica::error_concepto( '  ' ) );
		igual( 'concepto_caracteres', Paga_Con_Codi_Logica::error_concepto( "a\nb" ) );
		igual( 'Pedido 123456789012345678901234567890123', Paga_Con_Codi_Logica::recortar( 'Pedido 1234567890123456789012345678901234567890' ) );
		igual( '$4,850.00 MXN', Paga_Con_Codi_Logica::formatear_monto( 485000 ) );
	}
);

prueba(
	'celular_se_normaliza_y_se_enmascara',
	function () {
		igual( '5512345678', Paga_Con_Codi_Logica::normalizar_celular( '55 1234-5678' ) );
		igual( '5512345678', Paga_Con_Codi_Logica::normalizar_celular( '+52 55 1234 5678' ) );
		igual( '5512345678', Paga_Con_Codi_Logica::normalizar_celular( '5215512345678' ) );
		igual( null, Paga_Con_Codi_Logica::normalizar_celular( '551234' ) );
		igual( null, Paga_Con_Codi_Logica::normalizar_celular( array( '5512345678' ) ) );
		igual( '•• •••• ••78', Paga_Con_Codi_Logica::enmascarar_celular( '5512345678' ) );
		igual( '•• •••• ••78', Paga_Con_Codi_Logica::celular_seguro( '•• •••• ••78' ) );
		igual( '•• •••• ••78', Paga_Con_Codi_Logica::celular_seguro( '5512345678' ) ); // Si llegara completo, se enmascara.
	}
);

prueba(
	'peticion_de_cobro_al_backend',
	function () {
		$p = Paga_Con_Codi_Logica::peticion_cobro(
			ajustes_prueba( array( 'url_api' => 'https://abc123.execute-api.us-east-1.amazonaws.com/' ) ),
			array( 'pedido' => 'wc-1042', 'centavos' => 485000, 'concepto' => 'Inscripción 2027', 'celular' => '55 1234 5678' )
		);
		igual( 'POST', $p['metodo'] );
		igual( 'https://abc123.execute-api.us-east-1.amazonaws.com/cobros', $p['url'] );
		igual( 'colegio-demo', $p['encabezados']['X-Sitio'] );
		igual( 'Bearer llave-del-sitio-de-prueba-ficticia', $p['encabezados']['Authorization'] );
		igual( 'application/json', $p['encabezados']['Content-Type'] );
		igual(
			array( 'pedido' => 'wc-1042', 'monto' => 4850, 'concepto' => 'Inscripción 2027', 'celular' => '5512345678' ),
			json_decode( $p['cuerpo'], true )
		);
		verdad( false === strpos( $p['cuerpo'], 'llave' ), 'la llave no va en el cuerpo' );
		$qr = Paga_Con_Codi_Logica::peticion_cobro( ajustes_prueba(), array( 'pedido' => 'pcc-1', 'centavos' => 1, 'concepto' => 'Prueba' ) );
		igual( array( 'pedido' => 'pcc-1', 'monto' => 0.01, 'concepto' => 'Prueba' ), json_decode( $qr['cuerpo'], true ) );
		$e = Paga_Con_Codi_Logica::peticion_estado( ajustes_prueba(), '0123456789abcdef0123' );
		igual( 'https://abc123.execute-api.us-east-1.amazonaws.com/cobros/0123456789abcdef0123', $e['url'] );
	}
);

prueba(
	'peticion_rechaza_ajustes_incompletos_url_no_https_o_datos_malos',
	function () {
		$casos = array(
			array( ajustes_prueba( array( 'url_api' => 'http://abc.example' ) ), array() ),
			array( ajustes_prueba( array( 'url_api' => 'https://usuario:clave@abc.example' ) ), array() ),
			array( ajustes_prueba( array( 'url_api' => 'https://abc.example/?x=1' ) ), array() ),
			array( ajustes_prueba( array( 'llave_sitio' => '' ) ), array() ),
			array( ajustes_prueba( array( 'secreto_aviso' => 'whsec_!!' ) ), array() ),
			array( ajustes_prueba(), array( 'centavos' => 0 ) ),
			array( ajustes_prueba(), array( 'centavos' => '4850' ) ),
			array( ajustes_prueba(), array( 'concepto' => str_repeat( 'x', 41 ) ) ),
			array( ajustes_prueba(), array( 'celular' => '123' ) ),
			array( ajustes_prueba(), array( 'pedido' => 'wc 1; DROP' ) ),
		);
		foreach ( $casos as $i => $c ) {
			$datos = array_merge( array( 'pedido' => 'wc-1', 'centavos' => 100, 'concepto' => 'Prueba' ), $c[1] );
			try {
				Paga_Con_Codi_Logica::peticion_cobro( $c[0], $datos );
				throw new Exception( "caso $i no lanzó" );
			} catch ( InvalidArgumentException $e ) {
				verdad( true );
			}
		}
		try {
			Paga_Con_Codi_Logica::peticion_estado( ajustes_prueba(), '../sitio#otro' );
			throw new Exception( 'id malo no lanzó' );
		} catch ( InvalidArgumentException $e ) {
			verdad( true );
		}
	}
);

prueba(
	'solo_se_llama_al_host_del_backend_configurado',
	function () {
		$base = 'https://abc123.execute-api.us-east-1.amazonaws.com';
		verdad( Paga_Con_Codi_Logica::va_al_backend( $base, $base . '/cobros' ) );
		verdad( ! Paga_Con_Codi_Logica::va_al_backend( $base, 'https://api.pey.mx/codi/pn' ) );
		verdad( ! Paga_Con_Codi_Logica::va_al_backend( $base, $base . '.malo.example/cobros' ) );
		verdad( ! Paga_Con_Codi_Logica::va_al_backend( $base, 'https://abc123.execute-api.us-east-1.amazonaws.com:8443/cobros' ) );
		verdad( ! Paga_Con_Codi_Logica::va_al_backend( 'http://abc.example', 'http://abc.example/cobros' ) );
	}
);

prueba(
	'boton_firmado_no_se_puede_cambiar_desde_el_navegador',
	function () {
		$token = Paga_Con_Codi_Logica::firmar_boton( 'llave-botones', 485000, 'Inscripción 2027' );
		igual( array( 'centavos' => 485000, 'concepto' => 'Inscripción 2027' ), Paga_Con_Codi_Logica::leer_boton( 'llave-botones', $token ) );
		list( $datos, $firma ) = explode( '.', $token );
		$otro = rtrim( strtr( base64_encode( json_encode( array( 'm' => 1, 'c' => 'Inscripción 2027' ) ) ), '+/', '-_' ), '=' );
		igual( null, Paga_Con_Codi_Logica::leer_boton( 'llave-botones', $otro . '.' . $firma ) );
		igual( null, Paga_Con_Codi_Logica::leer_boton( 'otra-llave', $token ) );
		igual( null, Paga_Con_Codi_Logica::leer_boton( 'llave-botones', $datos ) );
		igual( null, Paga_Con_Codi_Logica::leer_boton( '', $token ) );
		igual( null, Paga_Con_Codi_Logica::leer_boton( 'llave-botones', array( $token ) ) );
	}
);

prueba(
	'estado_consultado_solo_paga_con_monto_y_pedido_iguales',
	function () {
		$local = array( 'centavos' => 485000, 'pedido' => 'wc-1042', 'estado' => 'PENDIENTE' );
		igual( 'PAGADO', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'PAGADO', 'monto' => 4850, 'pedido' => 'wc-1042' ) ) );
		igual( 'REVISAR', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'PAGADO', 'monto' => 47, 'pedido' => 'wc-1042' ) ) );
		igual( 'REVISAR', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'PAGADO', 'pedido' => 'wc-1042' ) ) );
		igual( 'REVISAR', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'PAGADO', 'monto' => 4850, 'pedido' => 'wc-9' ) ) );
		igual( 'VENCIDO', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'VENCIDO' ) ) );
		igual( 'PENDIENTE', Paga_Con_Codi_Logica::estado_consultado( $local, array( 'estado' => 'PENDIENTE' ) ) );
		igual( 'pagar', Paga_Con_Codi_Logica::decidir_pedido( 485000, '4850.00' ) );
		igual( 'revisar', Paga_Con_Codi_Logica::decidir_pedido( 485000, '4900.00' ) );
	}
);

prueba(
	'limite_por_clave',
	function () {
		$guardado = array();
		$l        = new Paga_Con_Codi_Limite(
			function ( $k ) use ( &$guardado ) {
				return isset( $guardado[ $k ] ) ? $guardado[ $k ] : false;
			},
			function ( $k, $n, $s ) use ( &$guardado ) {
				$guardado[ $k ] = $n;
			}
		);
		verdad( $l->permitir( 'a', 2, 60 ) );
		verdad( $l->permitir( 'a', 2, 60 ) );
		verdad( ! $l->permitir( 'a', 2, 60 ) );
		verdad( $l->permitir( 'b', 2, 60 ) );
	}
);
