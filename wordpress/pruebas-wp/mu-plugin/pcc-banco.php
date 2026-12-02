<?php
/**
 * Banco de pruebas de Paga con CoDi (SOLO el Docker local de wordpress/pruebas-wp; no va en el zip).
 *
 * El backend de prueba vive en la red de Docker (host «backend», IP privada) con un certificado de una CA de
 * prueba. En producción el backend es API Gateway (host público, certificado público) y nada de esto hace falta.
 * - wp_safe_remote_request rechaza IP privadas: aquí se permite solo el host «backend».
 * - Se confía en la CA de prueba solo para ese host.
 */
add_filter(
	'http_request_host_is_external',
	function ( $externo, $host ) {
		return 'backend' === $host ? true : $externo;
	},
	10,
	2
);
add_filter(
	'http_request_args',
	function ( $args, $url ) {
		if ( 'backend' === wp_parse_url( $url, PHP_URL_HOST ) ) {
			$args['sslcertificates'] = '/pcc-certs/ca.pem';
		}
		return $args;
	},
	10,
	2
);
