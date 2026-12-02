<?php
/**
 * Cliente del backend «PagaConCodi» (HTTP API en AWS). Es la única salida del plugin a internet, y solo va a la
 * URL configurada en Ajustes: sin redirecciones y con `wp_safe_remote_request`.
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Habla con `POST /cobros` y `GET /cobros/{id}`.
 */
final class Paga_Con_Codi_Backend {

	/**
	 * Ajustes del plugin.
	 *
	 * @var array
	 */
	private $ajustes;

	/**
	 * Función HTTP (url, args) → respuesta de WordPress. Las pruebas pasan una falsa.
	 *
	 * @var callable
	 */
	private $http;

	/**
	 * Constructor.
	 *
	 * @param array         $ajustes Ajustes.
	 * @param callable|null $http    Por omisión `wp_safe_remote_request`.
	 */
	public function __construct( array $ajustes, $http = null ) {
		$this->ajustes = $ajustes;
		$this->http    = $http ? $http : 'wp_safe_remote_request';
	}

	/**
	 * Pide un cobro.
	 *
	 * @param array $datos {pedido, centavos, concepto, celular?}.
	 * @return array{ok:bool, status:int, datos?:array}
	 */
	public function crear_cobro( array $datos ) {
		try {
			return $this->enviar( Paga_Con_Codi_Logica::peticion_cobro( $this->ajustes, $datos ) );
		} catch ( InvalidArgumentException $e ) {
			return array( 'ok' => false, 'status' => 400, 'motivo' => $e->getMessage() );
		}
	}

	/**
	 * Estado de un cobro.
	 *
	 * @param string $id Id del cobro.
	 * @return array{ok:bool, status:int, datos?:array}
	 */
	public function estado( $id ) {
		try {
			return $this->enviar( Paga_Con_Codi_Logica::peticion_estado( $this->ajustes, $id ) );
		} catch ( InvalidArgumentException $e ) {
			return array( 'ok' => false, 'status' => 400, 'motivo' => $e->getMessage() );
		}
	}

	/**
	 * Manda la petición, solo si va al backend configurado.
	 *
	 * @param array $p Petición armada por la lógica.
	 * @return array
	 */
	private function enviar( array $p ) {
		if ( ! Paga_Con_Codi_Logica::va_al_backend( $this->ajustes['url_api'], $p['url'] ) ) {
			return array( 'ok' => false, 'status' => 0, 'motivo' => 'url' );
		}
		$args = array(
			'method'      => $p['metodo'],
			'headers'     => $p['encabezados'],
			'timeout'     => 15,
			'redirection' => 0,
			'user-agent'  => 'PagaConCodi/' . PAGA_CON_CODI_VERSION,
		);
		if ( null !== $p['cuerpo'] ) {
			$args['body'] = $p['cuerpo'];
		}
		$r = call_user_func( $this->http, $p['url'], $args );
		if ( is_wp_error( $r ) ) {
			return array( 'ok' => false, 'status' => 0, 'motivo' => 'red' );
		}
		return Paga_Con_Codi_Logica::leer_respuesta( (int) wp_remote_retrieve_response_code( $r ), (string) wp_remote_retrieve_body( $r ) );
	}
}
