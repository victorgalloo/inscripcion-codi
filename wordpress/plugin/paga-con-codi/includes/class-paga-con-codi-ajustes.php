<?php
/**
 * Ajustes → Paga con CoDi: URL del backend, identificador del sitio, llave del sitio, secreto del aviso, nombre de
 * quien cobra y la liga al aviso de privacidad del colegio.
 *
 * Las dos llaves no se muestran de vuelta: el campo es de contraseña y dice «guardada»; si se deja vacío, se
 * conserva la que había. El formulario pasa por options.php (nonce de settings_fields y manage_options) y además
 * aquí se vuelve a revisar la capacidad y se sanea cada campo.
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Página de ajustes.
 */
final class Paga_Con_Codi_Ajustes {

	const OPCION = 'paga_con_codi_ajustes';
	const GRUPO  = 'paga_con_codi';
	const PAGINA = 'paga-con-codi';
	const LLAVES = array( 'llave_sitio', 'secreto_aviso' );

	/**
	 * Engancha la página.
	 */
	public static function registrar() {
		add_action( 'admin_menu', array( __CLASS__, 'menu' ) );
		add_action( 'admin_init', array( __CLASS__, 'registrar_opcion' ) );
	}

	/**
	 * Valores por omisión.
	 *
	 * @return array
	 */
	public static function predeterminados() {
		return array(
			'url_api'        => '',
			'sitio_id'       => '',
			'llave_sitio'    => '',
			'secreto_aviso'  => '',
			'beneficiario'   => '',
			'url_privacidad' => '',
		);
	}

	/**
	 * Ajustes guardados (con los valores por omisión).
	 *
	 * @return array
	 */
	public static function obtener() {
		$v = get_option( self::OPCION, array() );
		return array_merge( self::predeterminados(), is_array( $v ) ? array_intersect_key( $v, self::predeterminados() ) : array() );
	}

	/**
	 * Quién cobra, como lo verá la familia (el titular de la cuenta de pey del colegio).
	 *
	 * @param array $ajustes Ajustes.
	 * @return string
	 */
	public static function beneficiario( array $ajustes ) {
		return '' !== $ajustes['beneficiario'] ? $ajustes['beneficiario'] : (string) get_bloginfo( 'name' );
	}

	/**
	 * Liga al aviso de privacidad: la configurada o la página de privacidad del sitio.
	 *
	 * @param array $ajustes Ajustes.
	 * @return string
	 */
	public static function url_privacidad( array $ajustes ) {
		return '' !== $ajustes['url_privacidad'] ? $ajustes['url_privacidad'] : (string) get_privacy_policy_url();
	}

	/**
	 * Menú.
	 */
	public static function menu() {
		add_options_page(
			__( 'Paga con CoDi', 'paga-con-codi' ),
			__( 'Paga con CoDi', 'paga-con-codi' ),
			'manage_options',
			self::PAGINA,
			array( __CLASS__, 'pagina' )
		);
	}

	/**
	 * Registra la opción con su saneado.
	 */
	public static function registrar_opcion() {
		register_setting(
			self::GRUPO,
			self::OPCION,
			array(
				'type'              => 'array',
				'sanitize_callback' => array( __CLASS__, 'sanear' ),
				'default'           => array(),
				'show_in_rest'      => false,
			)
		);
	}

	/**
	 * Sanea lo que llega del formulario. Lo inválido no se guarda y se avisa.
	 *
	 * @param mixed $entrada Valores enviados.
	 * @return array
	 */
	public static function sanear( $entrada ) {
		$actual = self::obtener();
		if ( ! current_user_can( 'manage_options' ) || ! is_array( $entrada ) ) {
			return $actual;
		}
		$texto = function ( $clave ) use ( $entrada ) {
			return isset( $entrada[ $clave ] ) && is_scalar( $entrada[ $clave ] ) ? trim( sanitize_text_field( (string) $entrada[ $clave ] ) ) : '';
		};
		$error = function ( $codigo, $mensaje ) {
			add_settings_error( self::OPCION, $codigo, $mensaje );
		};
		$nuevo = $actual;

		$url = $texto( 'url_api' );
		if ( '' === $url ) {
			$nuevo['url_api'] = '';
		} elseif ( null !== Paga_Con_Codi_Logica::url_api_valida( $url ) ) {
			$nuevo['url_api'] = esc_url_raw( Paga_Con_Codi_Logica::url_api_valida( $url ), array( 'https' ) );
		} else {
			$error( 'url_api', __( 'La URL del backend debe empezar con https:// y no llevar usuario, consulta ni fragmento.', 'paga-con-codi' ) );
		}

		$sitio = strtolower( $texto( 'sitio_id' ) );
		if ( '' === $sitio || preg_match( Paga_Con_Codi_Logica::SITIO, $sitio ) ) {
			$nuevo['sitio_id'] = $sitio;
		} else {
			$error( 'sitio_id', __( 'El identificador del sitio va en minúsculas, números y guiones (3 a 40).', 'paga-con-codi' ) );
		}

		$llave = $texto( 'llave_sitio' );
		if ( '' !== $llave ) {
			if ( preg_match( '/^[A-Za-z0-9_\-]{20,200}$/', $llave ) ) {
				$nuevo['llave_sitio'] = $llave;
			} else {
				$error( 'llave_sitio', __( 'La llave del sitio no tiene el formato esperado; se conservó la anterior.', 'paga-con-codi' ) );
			}
		}

		$secreto = $texto( 'secreto_aviso' );
		if ( '' !== $secreto ) {
			$base64 = 0 === strpos( $secreto, 'whsec_' ) ? substr( $secreto, 6 ) : '';
			$bytes  = '' === $base64 ? false : base64_decode( $base64, true ); // phpcs:ignore WordPress.PHP.DiscouragedPHPFunctions.obfuscation_base64_decode
			if ( false !== $bytes && strlen( $bytes ) >= 16 ) {
				$nuevo['secreto_aviso'] = $secreto;
			} else {
				$error( 'secreto_aviso', __( 'El secreto del aviso debe verse como whsec_…; se conservó el anterior.', 'paga-con-codi' ) );
			}
		}

		$nuevo['beneficiario'] = Paga_Con_Codi_Logica::recortar( $texto( 'beneficiario' ), 100 );

		$privacidad = $texto( 'url_privacidad' );
		$nuevo['url_privacidad'] = '' === $privacidad ? '' : esc_url_raw( $privacidad, array( 'https', 'http' ) );

		return $nuevo;
	}

	/**
	 * La página.
	 */
	public static function pagina() {
		if ( ! current_user_can( 'manage_options' ) ) {
			return;
		}
		$a      = self::obtener();
		$nombre = self::OPCION;
		$campo  = function ( $clave, $etiqueta, $ayuda, $tipo = 'text' ) use ( $a, $nombre ) {
			$es_llave = in_array( $clave, self::LLAVES, true );
			echo '<tr><th scope="row"><label for="pcc-' . esc_attr( $clave ) . '">' . esc_html( $etiqueta ) . '</label></th><td>';
			printf(
				'<input class="regular-text" type="%1$s" id="pcc-%2$s" name="%3$s[%2$s]" value="%4$s" autocomplete="%5$s" %6$s/>',
				esc_attr( $es_llave ? 'password' : $tipo ),
				esc_attr( $clave ),
				esc_attr( $nombre ),
				esc_attr( $es_llave ? '' : $a[ $clave ] ),
				esc_attr( $es_llave ? 'new-password' : 'off' ),
				$es_llave && '' !== $a[ $clave ] ? 'placeholder="' . esc_attr__( 'guardada', 'paga-con-codi' ) . '"' : ''
			);
			if ( $es_llave ) {
				echo ' <strong>' . esc_html( '' !== $a[ $clave ] ? __( 'guardada', 'paga-con-codi' ) : __( 'sin guardar', 'paga-con-codi' ) ) . '</strong>';
			}
			echo '<p class="description">' . esc_html( $ayuda ) . '</p></td></tr>';
		};
		echo '<div class="wrap"><h1>' . esc_html__( 'Paga con CoDi', 'paga-con-codi' ) . '</h1>';
		echo '<p>' . esc_html__( 'Cobra con CoDi a través de pey, con la cuenta de pey de tu colegio y tu propio backend en AWS. Paga con CoDi no es un producto oficial de pey ni de Banco de México.', 'paga-con-codi' ) . '</p>';
		settings_errors( self::OPCION );
		echo '<form method="post" action="options.php">';
		settings_fields( self::GRUPO );
		echo '<table class="form-table" role="presentation">';
		$campo( 'url_api', __( 'URL del backend', 'paga-con-codi' ), __( 'La salida UrlApi del stack PagaConCodi (https://…execute-api…amazonaws.com).', 'paga-con-codi' ), 'url' );
		$campo( 'sitio_id', __( 'Identificador del sitio', 'paga-con-codi' ), __( 'El mismo con el que se dio de alta este sitio en el backend.', 'paga-con-codi' ) );
		$campo( 'llave_sitio', __( 'Llave del sitio', 'paga-con-codi' ), __( 'Se guarda y no se vuelve a mostrar. Déjala vacía para conservar la actual.', 'paga-con-codi' ) );
		$campo( 'secreto_aviso', __( 'Secreto del aviso', 'paga-con-codi' ), __( 'whsec_… con el que el backend firma el aviso de pago. Se guarda y no se vuelve a mostrar.', 'paga-con-codi' ) );
		$campo( 'beneficiario', __( 'Quién cobra', 'paga-con-codi' ), __( 'El titular de la cuenta de pey del colegio, como lo verá la familia en su banco. Vacío = el nombre del sitio.', 'paga-con-codi' ) );
		$campo( 'url_privacidad', __( 'Aviso de privacidad', 'paga-con-codi' ), __( 'Liga al aviso de privacidad del colegio. Vacío = la página de privacidad del sitio.', 'paga-con-codi' ), 'url' );
		echo '</table>';
		submit_button();
		echo '</form>';
		echo '<p>' . esc_html__( 'URL del aviso que debes dar de alta en el backend:', 'paga-con-codi' ) . ' <code>' . esc_html( rest_url( Paga_Con_Codi_Cobros::NS . '/aviso' ) ) . '</code></p>';
		echo '</div>';
	}
}
