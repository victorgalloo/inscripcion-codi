<?php
/**
 * La pasarela en el checkout de bloques de WooCommerce. Solo muestra el título y la descripción: el cobro ocurre
 * después, en la página de pago del pedido (igual que en el checkout clásico).
 *
 * Se incluye solo cuando existe AbstractPaymentMethodType (ver paga-con-codi.php).
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

use Automattic\WooCommerce\Blocks\Payments\Integrations\AbstractPaymentMethodType;

/**
 * Integración con el checkout de bloques.
 */
final class Paga_Con_Codi_Bloques_WC extends AbstractPaymentMethodType {

	/**
	 * Id de la pasarela.
	 *
	 * @var string
	 */
	protected $name = 'paga_con_codi';

	/**
	 * Lee los ajustes de la pasarela.
	 */
	public function initialize() {
		$ajustes        = get_option( 'woocommerce_paga_con_codi_settings', array() );
		$this->settings = is_array( $ajustes ) ? $ajustes : array();
	}

	/**
	 * ¿Activa?
	 *
	 * @return bool
	 */
	public function is_active() {
		return 'yes' === $this->get_setting( 'enabled', 'no' );
	}

	/**
	 * El JS que la registra en el checkout.
	 *
	 * @return array
	 */
	public function get_payment_method_script_handles() {
		wp_register_script(
			'paga-con-codi-pasarela-bloques',
			PAGA_CON_CODI_URL . 'assets/js/pasarela-bloques.js',
			array( 'wc-blocks-registry', 'wc-settings', 'wp-element', 'wp-html-entities' ),
			PAGA_CON_CODI_VERSION,
			true
		);
		return array( 'paga-con-codi-pasarela-bloques' );
	}

	/**
	 * Lo que ve el JS.
	 *
	 * @return array
	 */
	public function get_payment_method_data() {
		return array(
			'title'       => $this->get_setting( 'title', __( 'Paga con CoDi', 'paga-con-codi' ) ),
			'description' => $this->get_setting( 'description', '' ),
			'supports'    => array( 'products' ),
		);
	}
}
