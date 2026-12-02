<?php
/**
 * Pasarela de WooCommerce «Paga con CoDi». Solo se carga si WooCommerce está activo.
 *
 * Al elegirla, el pedido queda «pendiente de pago» y la familia pasa a la página de pago del pedido, con la misma
 * pantalla del shortcode (quién cobra, cuánto, concepto, su «sí», push o QR). El monto es el total del pedido,
 * leído en el servidor. Al confirmarse, `payment_complete` pasa el pedido a «procesando» (o «completado» si todo
 * es virtual o descargable) solo.
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * La pasarela.
 */
class Paga_Con_Codi_Pasarela extends WC_Payment_Gateway {

	/**
	 * Constructor.
	 */
	public function __construct() {
		$this->id                 = 'paga_con_codi';
		$this->method_title       = __( 'Paga con CoDi', 'paga-con-codi' );
		$this->method_description = __( 'La familia recibe la solicitud de cobro CoDi en la app de su banco o paga con QR. El dinero cae en la cuenta de pey del colegio. No es un producto oficial de pey ni de Banco de México.', 'paga-con-codi' );
		$this->has_fields         = false;
		$this->supports           = array( 'products' );
		$this->init_form_fields();
		$this->init_settings();
		$this->title       = $this->get_option( 'title' );
		$this->description = $this->get_option( 'description' );
		add_action( 'woocommerce_update_options_payment_gateways_' . $this->id, array( $this, 'process_admin_options' ) );
		add_action( 'woocommerce_receipt_' . $this->id, array( $this, 'pagina_de_pago' ) );
	}

	/**
	 * Campos de la pasarela (los datos del backend van en Ajustes → Paga con CoDi).
	 */
	public function init_form_fields() {
		$this->form_fields = array(
			'enabled'     => array(
				'title'   => __( 'Activar', 'paga-con-codi' ),
				'type'    => 'checkbox',
				'label'   => __( 'Activar Paga con CoDi', 'paga-con-codi' ),
				'default' => 'no',
			),
			'title'       => array(
				'title'   => __( 'Título', 'paga-con-codi' ),
				'type'    => 'text',
				'default' => __( 'Paga con CoDi', 'paga-con-codi' ),
			),
			'description' => array(
				'title'   => __( 'Descripción', 'paga-con-codi' ),
				'type'    => 'textarea',
				'default' => __( 'Te llega la solicitud de cobro a la app de tu banco, o pagas con QR. Sin comisión.', 'paga-con-codi' ),
			),
		);
	}

	/**
	 * Disponible solo en pesos y con el plugin configurado.
	 *
	 * @return bool
	 */
	public function is_available() {
		return parent::is_available() && 'MXN' === get_woocommerce_currency()
			&& Paga_Con_Codi_Logica::ajustes_completos( Paga_Con_Codi_Ajustes::obtener() );
	}

	/**
	 * Manda a la página de pago del pedido.
	 *
	 * @param int $order_id Pedido.
	 * @return array
	 */
	public function process_payment( $order_id ) {
		$orden = wc_get_order( $order_id );
		if ( ! $orden ) {
			return array( 'result' => 'failure' );
		}
		$orden->update_status( 'pending', __( 'Paga con CoDi: esperando a que la familia pida el cobro.', 'paga-con-codi' ) );
		return array(
			'result'   => 'success',
			'redirect' => $orden->get_checkout_payment_url( true ),
		);
	}

	/**
	 * La pantalla de cobro en la página de pago del pedido.
	 *
	 * @param int $order_id Pedido.
	 */
	public function pagina_de_pago( $order_id ) {
		$orden = wc_get_order( $order_id );
		if ( ! $orden || ! $orden->needs_payment() ) {
			return;
		}
		echo Paga_Con_Codi_Formulario::html_pedido( $orden, $this->get_return_url( $orden ) ); // phpcs:ignore WordPress.Security.EscapeOutput.OutputNotEscaped -- html() escapa cada valor.
	}
}
