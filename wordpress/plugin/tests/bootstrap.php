<?php
/**
 * Dobles mínimos de WordPress para probar el plugin con `php` solo (sin WordPress, sin red, sin base de datos).
 * Cada doble hace lo justo que el plugin usa; lo que no, no existe (si el plugin lo llama, la prueba truena).
 *
 * @package PagaConCodi
 */

define( 'ABSPATH', __DIR__ . '/' );
define( 'ARRAY_A', 'ARRAY_A' );
define( 'DAY_IN_SECONDS', 86400 );
define( 'PAGA_CON_CODI_VERSION', '0.1.0' );
define( 'PAGA_CON_CODI_DIR', dirname( __DIR__ ) . '/paga-con-codi/' );
define( 'PAGA_CON_CODI_URL', 'https://colegio.example/wp-content/plugins/paga-con-codi/' );

$GLOBALS['wp_dobles'] = array();

/** Estado de los dobles; se reinicia en cada prueba. */
function dobles_reiniciar() {
	$GLOBALS['wp_dobles'] = array(
		'opciones'     => array(),
		'transients'   => array(),
		'capacidad'    => true,
		'errores'      => array(),
		'acciones'     => array(),
		'nonce_valido' => 'nonce-bueno',
		'scripts'      => array(),
		'ordenes'      => array(),
	);
}
dobles_reiniciar();

function __( $t, $d = 'default' ) { return $t; }
function esc_html__( $t, $d = 'default' ) { return esc_html( $t ); }
function esc_attr__( $t, $d = 'default' ) { return esc_attr( $t ); }
function esc_html_e( $t, $d = 'default' ) { echo esc_html( $t ); }
function esc_html( $t ) { return htmlspecialchars( (string) $t, ENT_QUOTES, 'UTF-8' ); }
function esc_attr( $t ) { return htmlspecialchars( (string) $t, ENT_QUOTES, 'UTF-8' ); }
function esc_url( $u ) { return preg_match( '#^https?://#', (string) $u ) ? htmlspecialchars( (string) $u, ENT_QUOTES, 'UTF-8' ) : ''; }
function esc_url_raw( $u, $protocolos = null ) {
	$esquema = strtolower( (string) parse_url( (string) $u, PHP_URL_SCHEME ) );
	return in_array( $esquema, $protocolos ? $protocolos : array( 'http', 'https' ), true ) ? (string) $u : '';
}
function sanitize_text_field( $t ) { return trim( preg_replace( '/[\r\n\t ]+/', ' ', strip_tags( (string) $t ) ) ); }
function wp_unslash( $v ) { return is_string( $v ) ? stripslashes( $v ) : $v; }
function wp_json_encode( $v ) { return json_encode( $v ); }
function absint( $v ) { return abs( (int) $v ); }
function rest_sanitize_boolean( $v ) { return is_string( $v ) ? in_array( strtolower( $v ), array( '1', 'true', 'yes', 'on' ), true ) : (bool) $v; }
function wp_rand( $a, $b ) { return 4242424; }
function wp_generate_password( $n ) { return str_repeat( 'k', $n ); }
function get_bloginfo( $c ) { return 'Colegio Ejemplo (ficticio)'; }
function get_privacy_policy_url() { return 'https://colegio.example/privacidad'; }
function rest_url( $r ) { return 'https://colegio.example/wp-json/' . $r; }
function admin_url( $r ) { return 'https://colegio.example/wp-admin/' . $r; }
function current_user_can( $c ) { return $GLOBALS['wp_dobles']['capacidad']; }
function add_settings_error( $o, $c, $m ) { $GLOBALS['wp_dobles']['errores'][] = $c; }
function get_option( $n, $d = false ) { return array_key_exists( $n, $GLOBALS['wp_dobles']['opciones'] ) ? $GLOBALS['wp_dobles']['opciones'][ $n ] : $d; }
function update_option( $n, $v, $a = null ) { $GLOBALS['wp_dobles']['opciones'][ $n ] = $v; return true; }
function get_transient( $k ) { return isset( $GLOBALS['wp_dobles']['transients'][ $k ] ) ? $GLOBALS['wp_dobles']['transients'][ $k ] : false; }
function set_transient( $k, $v, $s ) { $GLOBALS['wp_dobles']['transients'][ $k ] = $v; return true; }
function wp_create_nonce( $a ) { return $GLOBALS['wp_dobles']['nonce_valido']; }
function wp_verify_nonce( $n, $a ) { return 'wp_rest' === $a && $n === $GLOBALS['wp_dobles']['nonce_valido'] ? 1 : false; }
function wp_enqueue_script( $h ) { $GLOBALS['wp_dobles']['scripts'][] = $h; }
function wp_enqueue_style( $h ) {}
function do_action( $n, ...$args ) { $GLOBALS['wp_dobles']['acciones'][] = array( $n, $args ); }
function shortcode_atts( $pred, $atts, $sc = '' ) {
	$salida = array();
	foreach ( $pred as $k => $v ) {
		$salida[ $k ] = array_key_exists( $k, $atts ) ? $atts[ $k ] : $v;
	}
	return $salida;
}
function settings_errors( $o ) {}
function settings_fields( $g ) { echo '<input type="hidden" name="_wpnonce" value="nonce-opciones" />'; }
function submit_button() { echo '<button type="submit">Guardar</button>'; }
function is_wp_error( $v ) { return $v instanceof WP_Error; }
function wp_remote_retrieve_response_code( $r ) { return $r['response']['code']; }
function wp_remote_retrieve_body( $r ) { return $r['body']; }
function wc_get_order( $id ) { return isset( $GLOBALS['wp_dobles']['ordenes'][ $id ] ) ? $GLOBALS['wp_dobles']['ordenes'][ $id ] : false; }

class WP_Error {
	public $code;
	public $message;
	public $data;
	public function __construct( $code = '', $message = '', $data = '' ) {
		$this->code    = $code;
		$this->message = $message;
		$this->data    = $data;
	}
	public function get_error_code() { return $this->code; }
	public function get_error_data() { return $this->data; }
}

class WP_REST_Response {
	public $data;
	public $status;
	public function __construct( $data = null, $status = 200 ) {
		$this->data   = $data;
		$this->status = $status;
	}
	public function get_status() { return $this->status; }
	public function get_data() { return $this->data; }
}

/** Como WP_REST_Request: encabezados en minúsculas y con «_» en lugar de «-». */
class WP_REST_Request implements ArrayAccess {
	private $params;
	private $headers = array();
	private $body;
	public function __construct( array $params = array(), array $headers = array(), $body = '' ) {
		$this->params = $params;
		foreach ( $headers as $k => $v ) {
			$this->headers[ str_replace( '-', '_', strtolower( $k ) ) ] = $v;
		}
		$this->body = $body;
	}
	public function get_param( $k ) { return isset( $this->params[ $k ] ) ? $this->params[ $k ] : null; }
	public function get_header( $k ) {
		$k = str_replace( '-', '_', strtolower( $k ) );
		return isset( $this->headers[ $k ] ) ? $this->headers[ $k ] : null;
	}
	public function get_body() { return $this->body; }
	#[\ReturnTypeWillChange]
	public function offsetExists( $k ) { return isset( $this->params[ $k ] ); }
	#[\ReturnTypeWillChange]
	public function offsetGet( $k ) { return $this->get_param( $k ); }
	#[\ReturnTypeWillChange]
	public function offsetSet( $k, $v ) { $this->params[ $k ] = $v; }
	#[\ReturnTypeWillChange]
	public function offsetUnset( $k ) { unset( $this->params[ $k ] ); }
}

/** Un pedido de WooCommerce mínimo (solo lo que usa el plugin). */
class Orden_Falsa {
	public $id;
	public $total;
	public $estado = 'pending';
	public $notas = array();
	public $meta = array();
	public $pagado_con = null;
	public $clave = 'wc_order_clave';
	public $moneda = 'MXN';
	public function __construct( $id, $total ) {
		$this->id    = $id;
		$this->total = $total;
	}
	public function get_id() { return $this->id; }
	public function get_total() { return $this->total; }
	public function get_order_number() { return (string) $this->id; }
	public function get_order_key() { return $this->clave; }
	public function get_currency() { return $this->moneda; }
	public function get_payment_method() { return 'paga_con_codi'; }
	public function key_is_valid( $k ) { return $k === $this->clave; }
	public function needs_payment() { return in_array( $this->estado, array( 'pending', 'failed' ), true ); }
	public function payment_complete( $tx ) { $this->pagado_con = $tx; $this->estado = 'processing'; }
	public function update_status( $e, $nota = '' ) { $this->estado = $e; $this->notas[] = $nota; }
	public function add_order_note( $n ) { $this->notas[] = $n; }
	public function update_meta_data( $k, $v ) { $this->meta[ $k ] = $v; }
	public function save() {}
}

require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-logica.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-limite.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-almacen.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-backend.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-ajustes.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-cobros.php';
require PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-formulario.php';

/** Almacén en memoria con la misma interfaz. */
final class Almacen_Memoria implements Paga_Con_Codi_Almacen {
	public $cobros = array();
	public $avisos = array();
	public function obtener( $id ) { return isset( $this->cobros[ $id ] ) ? $this->cobros[ $id ] : null; }
	public function guardar( array $c ) {
		$this->cobros[ $c['id'] ] = $c + array( 'clave_rastreo' => '', 'creado' => gmdate( 'Y-m-d H:i:s' ) );
		return true;
	}
	public function actualizar_estado( $id, $nuevo, array $desde, array $datos = array() ) {
		if ( ! isset( $this->cobros[ $id ] ) || ! in_array( $this->cobros[ $id ]['estado'], $desde, true ) ) {
			return false;
		}
		$this->cobros[ $id ]['estado'] = $nuevo;
		if ( ! empty( $datos['clave_rastreo'] ) ) {
			$this->cobros[ $id ]['clave_rastreo'] = $datos['clave_rastreo'];
		}
		return true;
	}
	public function marcar_aviso( $id ) {
		if ( isset( $this->avisos[ $id ] ) ) {
			return false;
		}
		$this->avisos[ $id ] = true;
		return true;
	}
	public function pendientes( $desde, $limite ) {
		return array_slice( array_values( array_filter( $this->cobros, function ( $c ) { return 'PENDIENTE' === $c['estado']; } ) ), 0, $limite );
	}
}

/** `$wpdb` falso: `prepare` como el de WordPress (comillas y escape) y registro de las consultas. */
final class WPDB_Falso {
	public $prefix = 'wp_';
	public $consultas = array();
	public $filas_afectadas = 1;
	public $fila = null;
	public $insertados = array();
	public function prepare( $sql, ...$args ) {
		if ( 1 === count( $args ) && is_array( $args[0] ) ) {
			$args = $args[0];
		}
		$i = 0;
		return preg_replace_callback(
			'/%[sd]/',
			function ( $m ) use ( &$i, $args ) {
				$v = $args[ $i++ ];
				return '%d' === $m[0] ? (string) (int) $v : "'" . addslashes( (string) $v ) . "'";
			},
			$sql
		);
	}
	public function query( $sql ) { $this->consultas[] = $sql; return $this->filas_afectadas; }
	public function get_row( $sql, $tipo ) { $this->consultas[] = $sql; return $this->fila; }
	public function get_results( $sql, $tipo ) { $this->consultas[] = $sql; return $this->fila ? array( $this->fila ) : array(); }
	public function insert( $t, $datos, $formatos ) { $this->insertados[] = array( $t, $datos, $formatos ); return 1; }
}

// ───────── mini corredor ─────────

$GLOBALS['pruebas'] = array();

/** Registra una prueba. */
function prueba( $nombre, callable $fn ) { $GLOBALS['pruebas'][ $nombre ] = $fn; }

/** Falla con mensaje. */
function verdad( $cond, $msg = '' ) {
	if ( ! $cond ) {
		throw new Exception( 'falló: ' . $msg );
	}
}

/** Igualdad estricta. */
function igual( $esperado, $real, $msg = '' ) {
	if ( $esperado !== $real ) {
		throw new Exception( 'esperaba ' . var_export( $esperado, true ) . ', llegó ' . var_export( $real, true ) . ( $msg ? " ($msg)" : '' ) );
	}
}
