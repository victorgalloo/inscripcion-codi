<?php
/**
 * Shortcode `[paga_con_codi monto="4850" concepto="Inscripción 2027"]`, el bloque «Paga con CoDi» y la misma
 * pantalla en el pago de un pedido de WooCommerce.
 *
 * Antes de mandar la solicitud la pantalla dice quién cobra, cuánto y por qué concepto, y la familia marca que
 * quiere recibirla (Reglas §7.3). Junto al celular va el aviso corto de privacidad con la liga al del colegio.
 * El monto y el concepto viajan al navegador solo dentro de un token firmado por el servidor.
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Pantalla de cobro.
 */
final class Paga_Con_Codi_Formulario {

	const SCRIPT = 'paga-con-codi';
	const QR     = 'paga-con-codi-qr';

	/**
	 * Engancha shortcode, bloque y archivos.
	 */
	public static function registrar() {
		add_shortcode( 'paga_con_codi', array( __CLASS__, 'shortcode' ) );
		add_action( 'init', array( __CLASS__, 'bloque' ) );
		add_action( 'wp_enqueue_scripts', array( __CLASS__, 'archivos' ) );
	}

	/**
	 * Registra (sin cargar) el JS, el QR y el CSS.
	 */
	public static function archivos() {
		wp_register_script( self::QR, PAGA_CON_CODI_URL . 'assets/vendor/qrcode-generator/qrcode.js', array(), '2.0.4', true );
		wp_register_script( self::SCRIPT, PAGA_CON_CODI_URL . 'assets/js/paga-con-codi.js', array( self::QR ), PAGA_CON_CODI_VERSION, true );
		wp_register_style( self::SCRIPT, PAGA_CON_CODI_URL . 'assets/css/paga-con-codi.css', array(), PAGA_CON_CODI_VERSION );
	}

	/**
	 * El bloque (se dibuja en el servidor con el mismo código del shortcode).
	 */
	public static function bloque() {
		if ( ! function_exists( 'register_block_type' ) ) {
			return;
		}
		wp_register_script(
			'paga-con-codi-bloque',
			PAGA_CON_CODI_URL . 'assets/js/bloque.js',
			array( 'wp-blocks', 'wp-element', 'wp-block-editor', 'wp-components', 'wp-i18n' ),
			PAGA_CON_CODI_VERSION,
			true
		);
		if ( function_exists( 'wp_set_script_translations' ) ) {
			wp_set_script_translations( 'paga-con-codi-bloque', 'paga-con-codi', PAGA_CON_CODI_DIR . 'languages' );
		}
		register_block_type(
			'paga-con-codi/boton',
			array(
				'api_version'     => 3,
				'editor_script'   => 'paga-con-codi-bloque',
				'render_callback' => array( __CLASS__, 'render_bloque' ),
				'attributes'      => array(
					'monto'    => array( 'type' => 'string', 'default' => '' ),
					'concepto' => array( 'type' => 'string', 'default' => '' ),
				),
			)
		);
	}

	/**
	 * Render del bloque.
	 *
	 * @param array $atributos Atributos guardados en el contenido.
	 * @return string
	 */
	public static function render_bloque( $atributos ) {
		return self::shortcode( is_array( $atributos ) ? $atributos : array() );
	}

	/**
	 * Mensaje solo para quien administra el sitio (a las familias no se les muestra nada).
	 *
	 * @param string $mensaje Mensaje.
	 * @return string
	 */
	private static function aviso_admin( $mensaje ) {
		return current_user_can( 'manage_options' ) ? '<p class="paga-con-codi paga-con-codi--error">' . esc_html( $mensaje ) . '</p>' : '';
	}

	/**
	 * El shortcode.
	 *
	 * @param array|string $atts Atributos.
	 * @return string
	 */
	public static function shortcode( $atts ) {
		$a = shortcode_atts(
			array(
				'monto'    => '',
				'concepto' => '',
			),
			is_array( $atts ) ? $atts : array(),
			'paga_con_codi'
		);
		$monto    = trim( (string) $a['monto'] );
		$concepto = trim( sanitize_text_field( (string) $a['concepto'] ) );
		if ( null !== Paga_Con_Codi_Logica::error_monto( $monto ) ) {
			return self::aviso_admin( __( 'Paga con CoDi: el monto debe ser mayor a 0, hasta 1,000,000 y con máximo dos decimales (por ejemplo monto="4850").', 'paga-con-codi' ) );
		}
		if ( null !== Paga_Con_Codi_Logica::error_concepto( $concepto ) ) {
			return self::aviso_admin( __( 'Paga con CoDi: el concepto es obligatorio y admite máximo 40 caracteres.', 'paga-con-codi' ) );
		}
		$aj = Paga_Con_Codi_Ajustes::obtener();
		if ( ! Paga_Con_Codi_Logica::ajustes_completos( $aj ) ) {
			return self::aviso_admin( __( 'Paga con CoDi: faltan datos en Ajustes → Paga con CoDi.', 'paga-con-codi' ) );
		}
		$centavos = (int) Paga_Con_Codi_Logica::a_centavos( $monto );
		return self::html( $aj, $centavos, $concepto, array( 'boton' => Paga_Con_Codi_Logica::firmar_boton( Paga_Con_Codi_Cobros::llave_botones(), $centavos, $concepto ) ) );
	}

	/**
	 * La pantalla para un pedido de WooCommerce (página «pagar pedido»).
	 *
	 * @param WC_Order $orden Pedido.
	 * @param string   $gracias URL de «pedido recibido».
	 * @return string
	 */
	public static function html_pedido( $orden, $gracias ) {
		$aj       = Paga_Con_Codi_Ajustes::obtener();
		$centavos = Paga_Con_Codi_Logica::a_centavos( $orden->get_total() );
		if ( ! Paga_Con_Codi_Logica::ajustes_completos( $aj ) || null === $centavos ) {
			return '<p>' . esc_html__( 'El cobro con CoDi no está disponible por ahora.', 'paga-con-codi' ) . '</p>';
		}
		/* translators: %s: número de pedido */
		$concepto = Paga_Con_Codi_Logica::recortar( sprintf( __( 'Pedido %s', 'paga-con-codi' ), $orden->get_order_number() ) );
		return self::html(
			$aj,
			$centavos,
			$concepto,
			array(
				'pedido'  => (int) $orden->get_id(),
				'clave'   => (string) $orden->get_order_key(),
				'gracias' => esc_url_raw( $gracias ),
			)
		);
	}

	/**
	 * La pantalla: quién cobra, cuánto, concepto; celular con aviso de privacidad; casilla del «sí»; QR.
	 *
	 * @param array  $aj       Ajustes.
	 * @param int    $centavos Centavos.
	 * @param string $concepto Concepto.
	 * @param array  $origen   {boton} o {pedido, clave, gracias}.
	 * @return string
	 */
	public static function html( array $aj, $centavos, $concepto, array $origen ) {
		wp_enqueue_script( self::SCRIPT );
		wp_enqueue_style( self::SCRIPT );
		$quien = Paga_Con_Codi_Ajustes::beneficiario( $aj );
		$monto = Paga_Con_Codi_Logica::formatear_monto( $centavos );
		$cfg   = array_merge(
			$origen,
			array(
				'rest'      => esc_url_raw( rest_url( Paga_Con_Codi_Cobros::NS . '/' ) ),
				'nonce'     => wp_create_nonce( Paga_Con_Codi_Cobros::NONCE ),
				'intervalo' => 5000,
				'textos'    => array(
					'enviando' => __( 'Un momento…', 'paga-con-codi' ),
					/* translators: %s: celular enmascarado */
					'enviada'  => __( 'Listo. Abre la app de tu banco: te llegó la solicitud de cobro CoDi al celular %s. Acéptala ahí.', 'paga-con-codi' ),
					'escanea'  => __( 'Escanea este QR con la app de tu banco (CoDi) y confirma el pago.', 'paga-con-codi' ),
					'esperando' => __( 'Esperando la confirmación de tu banco…', 'paga-con-codi' ),
					'pagado'   => __( '¡Pago recibido! Gracias.', 'paga-con-codi' ),
					'vencido'  => __( 'La solicitud venció sin pago. Puedes intentarlo otra vez.', 'paga-con-codi' ),
					'revisar'  => __( 'Recibimos un pago que no coincide con este cobro. El colegio lo revisará y te contactará.', 'paga-con-codi' ),
					'celular'  => __( 'Escribe los 10 dígitos de tu celular.', 'paga-con-codi' ),
					'acepta'   => __( 'Marca la casilla para recibir la solicitud de cobro en tu banco.', 'paga-con-codi' ),
					'error'    => __( 'Algo falló. Inténtalo de nuevo en unos minutos.', 'paga-con-codi' ),
					'tituloQr' => __( 'QR de cobro CoDi', 'paga-con-codi' ),
				),
			)
		);
		$id         = 'pcc-' . substr( md5( wp_json_encode( $origen ) ), 0, 8 );
		$privacidad = Paga_Con_Codi_Ajustes::url_privacidad( $aj );

		ob_start();
		?>
<div class="paga-con-codi" data-paga-con-codi="<?php echo esc_attr( wp_json_encode( $cfg ) ); ?>">
	<p class="paga-con-codi__detalle">
		<span><?php esc_html_e( 'Cobra:', 'paga-con-codi' ); ?> <strong><?php echo esc_html( $quien ); ?></strong></span>
		<span><?php esc_html_e( 'Monto:', 'paga-con-codi' ); ?> <strong><?php echo esc_html( $monto ); ?></strong></span>
		<span><?php esc_html_e( 'Concepto:', 'paga-con-codi' ); ?> <strong><?php echo esc_html( $concepto ); ?></strong></span>
	</p>
	<form class="paga-con-codi__form" novalidate>
		<label for="<?php echo esc_attr( $id ); ?>-celular"><?php esc_html_e( 'Tu celular (10 dígitos)', 'paga-con-codi' ); ?></label>
		<input id="<?php echo esc_attr( $id ); ?>-celular" name="celular" type="tel" inputmode="numeric" autocomplete="tel-national" maxlength="16" />
		<p class="paga-con-codi__privacidad">
			<?php esc_html_e( 'Usamos tu celular solo para mandarte esta solicitud de cobro CoDi. Se guarda enmascarado (solo los dos últimos dígitos).', 'paga-con-codi' ); ?>
			<?php if ( '' !== $privacidad ) : ?>
				<a href="<?php echo esc_url( $privacidad ); ?>" target="_blank" rel="noopener"><?php esc_html_e( 'Aviso de privacidad', 'paga-con-codi' ); ?></a>
			<?php endif; ?>
		</p>
		<label class="paga-con-codi__acepta">
			<input name="acepta" type="checkbox" value="1" />
			<?php
			echo esc_html(
				sprintf(
					/* translators: 1: quién cobra, 2: monto, 3: concepto */
					__( 'Quiero recibir en la app de mi banco la solicitud de cobro CoDi de %1$s por %2$s, concepto «%3$s».', 'paga-con-codi' ),
					$quien,
					$monto,
					$concepto
				)
			);
			?>
		</label>
		<button type="submit" class="paga-con-codi__enviar"><?php esc_html_e( 'Enviar solicitud CoDi', 'paga-con-codi' ); ?></button>
		<button type="button" class="paga-con-codi__ver-qr"><?php esc_html_e( 'Prefiero ver el QR', 'paga-con-codi' ); ?></button>
	</form>
	<div class="paga-con-codi__qr" hidden></div>
	<p class="paga-con-codi__estado" role="status" aria-live="polite"></p>
	<p class="paga-con-codi__nota"><?php esc_html_e( 'Cobro con CoDi a través de pey. Paga con CoDi no es un producto oficial de pey ni de Banco de México.', 'paga-con-codi' ); ?></p>
</div>
		<?php
		return (string) ob_get_clean();
	}
}
