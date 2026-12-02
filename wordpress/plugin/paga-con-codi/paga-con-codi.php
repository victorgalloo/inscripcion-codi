<?php
/**
 * Plugin Name:       Paga con CoDi
 * Plugin URI:        https://github.com/victorgalloo/inscripcion-codi/tree/hackaton-aws/wordpress
 * Description:       Cobra inscripciones y colegiaturas con CoDi: la familia recibe la solicitud de cobro en la app de su banco o paga con QR, y el pago se confirma solo. Usa la cuenta de pey de tu colegio y tu propio backend en AWS. No es un producto oficial de pey ni de Banco de México.
 * Version:           0.1.0
 * Requires at least: 6.0
 * Requires PHP:      7.4
 * Author:            SuperLeads
 * License:           GPL-2.0-or-later
 * License URI:       https://www.gnu.org/licenses/gpl-2.0.html
 * Text Domain:       paga-con-codi
 * Domain Path:       /languages
 * WC requires at least: 7.0
 * WC tested up to:     11.3
 *
 * @package PagaConCodi
 */

/*
 * Paga con CoDi es software libre: puedes redistribuirlo o modificarlo bajo los términos de la Licencia Pública
 * General de GNU, versión 2 o (a tu elección) cualquier versión posterior. Se distribuye SIN NINGUNA GARANTÍA.
 * CoDi es marca de Banco de México.
 */

defined( 'ABSPATH' ) || exit;

define( 'PAGA_CON_CODI_VERSION', '0.1.0' );
define( 'PAGA_CON_CODI_ARCHIVO', __FILE__ );
define( 'PAGA_CON_CODI_DIR', plugin_dir_path( __FILE__ ) );
define( 'PAGA_CON_CODI_URL', plugin_dir_url( __FILE__ ) );

require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-logica.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-limite.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-almacen.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-backend.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-ajustes.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-cobros.php';
require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-formulario.php';

/**
 * Al activar: tablas, llave de los botones y cron.
 */
function paga_con_codi_activar() {
	Paga_Con_Codi_Almacen_WPDB::instalar();
	Paga_Con_Codi_Cobros::llave_botones();
	add_filter( 'cron_schedules', array( 'Paga_Con_Codi_Cobros', 'intervalos' ) ); // phpcs:ignore WordPress.WP.CronInterval.ChangeDetected
	if ( ! wp_next_scheduled( Paga_Con_Codi_Cobros::CRON ) ) {
		wp_schedule_event( time() + 300, 'paga_con_codi_5min', Paga_Con_Codi_Cobros::CRON );
	}
}
register_activation_hook( __FILE__, 'paga_con_codi_activar' );

/**
 * Al desactivar: se quita el cron (las opciones y tablas se borran al desinstalar).
 */
function paga_con_codi_desactivar() {
	wp_clear_scheduled_hook( Paga_Con_Codi_Cobros::CRON );
}
register_deactivation_hook( __FILE__, 'paga_con_codi_desactivar' );

/**
 * Arranque.
 */
function paga_con_codi_iniciar() {
	load_plugin_textdomain( 'paga-con-codi', false, dirname( plugin_basename( __FILE__ ) ) . '/languages' );
	if ( get_option( Paga_Con_Codi_Almacen_WPDB::OPCION_BD ) !== Paga_Con_Codi_Almacen_WPDB::VERSION_BD ) {
		Paga_Con_Codi_Almacen_WPDB::instalar(); // Actualizaciones: el gancho de activación no corre al actualizar.
	}
	Paga_Con_Codi_Ajustes::registrar();
	Paga_Con_Codi_Cobros::registrar();
	Paga_Con_Codi_Formulario::registrar();

	if ( class_exists( 'WC_Payment_Gateway' ) ) {
		require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-pasarela.php';
		add_filter(
			'woocommerce_payment_gateways',
			function ( $pasarelas ) {
				$pasarelas[] = 'Paga_Con_Codi_Pasarela';
				return $pasarelas;
			}
		);
	}
}
add_action( 'plugins_loaded', 'paga_con_codi_iniciar' );

// WooCommerce: compatible con HPOS (solo usa los métodos de WC_Order) y con el checkout de bloques.
add_action(
	'before_woocommerce_init',
	function () {
		if ( class_exists( '\Automattic\WooCommerce\Utilities\FeaturesUtil' ) ) {
			\Automattic\WooCommerce\Utilities\FeaturesUtil::declare_compatibility( 'custom_order_tables', __FILE__, true );
			\Automattic\WooCommerce\Utilities\FeaturesUtil::declare_compatibility( 'cart_checkout_blocks', __FILE__, true );
		}
	}
);

add_action(
	'woocommerce_blocks_loaded',
	function () {
		if ( ! class_exists( '\Automattic\WooCommerce\Blocks\Payments\Integrations\AbstractPaymentMethodType' ) ) {
			return;
		}
		require_once PAGA_CON_CODI_DIR . 'includes/class-paga-con-codi-bloques-wc.php';
		add_action(
			'woocommerce_blocks_payment_method_type_registration',
			function ( $registro ) {
				$registro->register( new Paga_Con_Codi_Bloques_WC() );
			}
		);
	}
);

/**
 * Liga a Ajustes desde la lista de plugins.
 *
 * @param array $ligas Ligas.
 * @return array
 */
function paga_con_codi_ligas( $ligas ) {
	array_unshift( $ligas, '<a href="' . esc_url( admin_url( 'options-general.php?page=' . Paga_Con_Codi_Ajustes::PAGINA ) ) . '">' . esc_html__( 'Ajustes', 'paga-con-codi' ) . '</a>' );
	return $ligas;
}
add_filter( 'plugin_action_links_' . plugin_basename( __FILE__ ), 'paga_con_codi_ligas' );
