<?php
/**
 * Rutas REST del plugin (`/wp-json/paga-con-codi/v1/…`) y la confirmación de los pagos.
 *
 *   POST cobros        La familia pide el cobro (push con su celular y su «sí», o QR). Con nonce. El monto y el
 *                      concepto salen del servidor: del botón firmado o del total del pedido de WooCommerce.
 *   GET  cobros/{id}   Respaldo mientras la familia mira la pantalla: consulta el backend. Con nonce. La llave
 *                      del sitio nunca llega al navegador.
 *   POST aviso         El aviso firmado del backend (Standard Webhooks): firma, antigüedad, idempotencia por
 *                      webhook-id y monto comparado contra el cobro y contra el pedido.
 *
 * Además, cada 5 minutos el cron revisa los cobros pendientes de los dos últimos días (por si la familia cerró la
 * página y el aviso no llegó).
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Rutas y confirmación.
 */
final class Paga_Con_Codi_Cobros {

	const NS           = 'paga-con-codi/v1';
	const NONCE        = 'wp_rest';
	const CRON         = 'paga_con_codi_revisar';
	const OPCION_LLAVE = 'paga_con_codi_llave_botones';
	const META_COBRO   = '_paga_con_codi_cobro';
	const MAX_CUERPO   = 65536;

	/**
	 * Almacén (las pruebas ponen uno en memoria).
	 *
	 * @var Paga_Con_Codi_Almacen|null
	 */
	public static $almacen = null;

	/**
	 * Función HTTP hacia el backend (las pruebas ponen una falsa).
	 *
	 * @var callable|null
	 */
	public static $http = null;

	/**
	 * Engancha rutas y cron.
	 */
	public static function registrar() {
		add_action( 'rest_api_init', array( __CLASS__, 'rutas' ) );
		add_filter( 'cron_schedules', array( __CLASS__, 'intervalos' ) ); // phpcs:ignore WordPress.WP.CronInterval.ChangeDetected
		add_action( self::CRON, array( __CLASS__, 'revisar_pendientes' ) );
	}

	/**
	 * Intervalo de 5 minutos para el cron.
	 *
	 * @param array $intervalos Intervalos.
	 * @return array
	 */
	public static function intervalos( $intervalos ) {
		$intervalos['paga_con_codi_5min'] = array(
			'interval' => 300,
			'display'  => __( 'Cada 5 minutos (Paga con CoDi)', 'paga-con-codi' ),
		);
		return $intervalos;
	}

	/**
	 * El almacén en uso.
	 *
	 * @return Paga_Con_Codi_Almacen
	 */
	public static function almacen() {
		if ( null === self::$almacen ) {
			self::$almacen = new Paga_Con_Codi_Almacen_WPDB();
		}
		return self::$almacen;
	}

	/**
	 * El cliente del backend con los ajustes actuales.
	 *
	 * @param array $ajustes Ajustes.
	 * @return Paga_Con_Codi_Backend
	 */
	private static function backend( array $ajustes ) {
		return new Paga_Con_Codi_Backend( $ajustes, self::$http );
	}

	/**
	 * Llave aleatoria del sitio para firmar los botones (se crea la primera vez).
	 *
	 * @return string
	 */
	public static function llave_botones() {
		$llave = get_option( self::OPCION_LLAVE, '' );
		if ( ! is_string( $llave ) || strlen( $llave ) < 32 ) {
			$llave = wp_generate_password( 64, true, true );
			update_option( self::OPCION_LLAVE, $llave, false );
		}
		return $llave;
	}

	/**
	 * Registra las rutas.
	 */
	public static function rutas() {
		register_rest_route(
			self::NS,
			'/cobros',
			array(
				'methods'             => 'POST',
				'callback'            => array( __CLASS__, 'crear' ),
				'permission_callback' => array( __CLASS__, 'nonce_valido' ),
			)
		);
		register_rest_route(
			self::NS,
			'/cobros/(?P<id>[a-f0-9]{20})',
			array(
				'methods'             => 'GET',
				'callback'            => array( __CLASS__, 'consultar' ),
				'permission_callback' => array( __CLASS__, 'nonce_valido' ),
			)
		);
		register_rest_route(
			self::NS,
			'/aviso',
			array(
				'methods'             => 'POST',
				'callback'            => array( __CLASS__, 'aviso' ),
				'permission_callback' => '__return_true', // Lo autoriza la firma, que se verifica en el callback.
			)
		);
	}

	/**
	 * El nonce de la página (X-WP-Nonce). WordPress no lo exige a visitantes sin sesión; aquí sí.
	 *
	 * @param WP_REST_Request $r Petición.
	 * @return true|WP_Error
	 */
	public static function nonce_valido( $r ) {
		$nonce = (string) $r->get_header( 'x_wp_nonce' );
		if ( '' !== $nonce && wp_verify_nonce( $nonce, self::NONCE ) ) {
			return true;
		}
		return new WP_Error( 'paga_con_codi_nonce', __( 'La página caducó. Recárgala e inténtalo de nuevo.', 'paga-con-codi' ), array( 'status' => 403 ) );
	}

	/**
	 * Error para el navegador.
	 *
	 * @param string $codigo  Código.
	 * @param string $mensaje Mensaje (ya traducido).
	 * @param int    $status  HTTP.
	 * @return WP_Error
	 */
	private static function error( $codigo, $mensaje, $status ) {
		return new WP_Error( 'paga_con_codi_' . $codigo, $mensaje, array( 'status' => $status ) );
	}

	/**
	 * Límite por IP (20 cada 10 min: detrás de un proxy muchas familias comparten IP) y por celular (3 por hora), con transients (ventana que se renueva).
	 *
	 * @param string $clave  Clave.
	 * @param int    $max    Máximo.
	 * @param int    $ventana Segundos.
	 * @return bool
	 */
	private static function permitir( $clave, $max, $ventana ) {
		$limite = new Paga_Con_Codi_Limite(
			function ( $k ) {
				return get_transient( $k );
			},
			function ( $k, $n, $s ) {
				set_transient( $k, $n, $s );
			}
		);
		return $limite->permitir( 'pcc_' . md5( $clave ), $max, $ventana );
	}

	/**
	 * POST cobros.
	 *
	 * @param WP_REST_Request $r Petición.
	 * @return WP_REST_Response|WP_Error
	 */
	public static function crear( $r ) {
		$aj = Paga_Con_Codi_Ajustes::obtener();
		if ( ! Paga_Con_Codi_Logica::ajustes_completos( $aj ) ) {
			return self::error( 'sin_configurar', __( 'El cobro con CoDi no está disponible por ahora.', 'paga-con-codi' ), 503 );
		}
		$medio   = 'qr' === $r->get_param( 'medio' ) ? 'qr' : 'push';
		$celular = null;
		if ( 'push' === $medio ) {
			$celular = Paga_Con_Codi_Logica::normalizar_celular( $r->get_param( 'celular' ) );
			if ( null === $celular ) {
				return self::error( 'celular', __( 'Escribe los 10 dígitos de tu celular.', 'paga-con-codi' ), 400 );
			}
			// Reglas §7.3: ninguna solicitud sin que la familia la pida.
			if ( true !== rest_sanitize_boolean( $r->get_param( 'acepta' ) ) ) {
				return self::error( 'acepta', __( 'Marca la casilla para recibir la solicitud de cobro en tu banco.', 'paga-con-codi' ), 400 );
			}
		}
		$ip = isset( $_SERVER['REMOTE_ADDR'] ) ? sanitize_text_field( wp_unslash( $_SERVER['REMOTE_ADDR'] ) ) : '';
		if ( ! self::permitir( 'ip|' . $ip, 20, 600 ) || ( null !== $celular && ! self::permitir( 'cel|' . $celular, 3, 3600 ) ) ) {
			return self::error( 'limite', __( 'Hiciste varias solicitudes seguidas. Espera unos minutos.', 'paga-con-codi' ), 429 );
		}

		$pedido = self::origen( $r );
		if ( is_wp_error( $pedido ) ) {
			return $pedido;
		}

		$res = self::backend( $aj )->crear_cobro(
			array(
				'pedido'   => $pedido['pedido'],
				'centavos' => $pedido['centavos'],
				'concepto' => $pedido['concepto'],
				'celular'  => $celular,
			)
		);
		$c = isset( $res['datos'] ) ? $res['datos'] : array();
		if ( ! $res['ok'] || ! isset( $c['id'] ) || ! is_string( $c['id'] ) || ! preg_match( Paga_Con_Codi_Logica::ID_COBRO, $c['id'] )
			|| ! Paga_Con_Codi_Logica::montos_coinciden( isset( $c['monto'] ) ? $c['monto'] : null, $pedido['centavos'] / 100 ) ) {
			return self::error( 'backend', __( 'No pudimos crear el cobro. Inténtalo de nuevo en unos minutos.', 'paga-con-codi' ), 502 );
		}
		$mascara = null !== $celular ? Paga_Con_Codi_Logica::enmascarar_celular( $celular ) : '';
		self::almacen()->guardar(
			array(
				'id'        => $c['id'],
				'pedido'    => $pedido['pedido'],
				'pedido_wc' => $pedido['pedido_wc'],
				'centavos'  => $pedido['centavos'],
				'concepto'  => $pedido['concepto'],
				'medio'     => $medio,
				'estado'    => 'PENDIENTE',
				'celular'   => $mascara,
			)
		);
		if ( $pedido['pedido_wc'] && function_exists( 'wc_get_order' ) ) {
			$orden = wc_get_order( $pedido['pedido_wc'] );
			if ( $orden ) {
				$orden->update_meta_data( self::META_COBRO, $c['id'] );
				$orden->add_order_note(
					'push' === $medio
						? sprintf(
							/* translators: %s: celular enmascarado */
							__( 'Paga con CoDi: solicitud de cobro enviada a %s.', 'paga-con-codi' ),
							$mascara
						)
						: __( 'Paga con CoDi: se mostró el QR de cobro.', 'paga-con-codi' )
				);
				$orden->save();
			}
		}
		$salida = array(
			'id'      => $c['id'],
			'medio'   => $medio,
			'estado'  => 'PENDIENTE',
			'celular' => $mascara,
		);
		if ( 'qr' === $medio && isset( $c['qrString'] ) && is_string( $c['qrString'] ) ) {
			$salida['qrString'] = $c['qrString'];
		}
		if ( isset( $c['expiraEn'] ) && is_int( $c['expiraEn'] ) ) {
			$salida['expiraEn'] = $c['expiraEn'];
		}
		return new WP_REST_Response( $salida, 201 );
	}

	/**
	 * De dónde sale el monto: el botón firmado (shortcode o bloque) o el pedido de WooCommerce. Nunca del navegador.
	 *
	 * @param WP_REST_Request $r Petición.
	 * @return array{pedido:string, pedido_wc:int, centavos:int, concepto:string}|WP_Error
	 */
	private static function origen( $r ) {
		$id_pedido = absint( $r->get_param( 'pedido_wc' ) );
		if ( $id_pedido ) {
			$orden = function_exists( 'wc_get_order' ) ? wc_get_order( $id_pedido ) : null;
			$clave = sanitize_text_field( (string) $r->get_param( 'clave' ) );
			if ( ! $orden || '' === $clave || ! $orden->key_is_valid( $clave ) || 'paga_con_codi' !== $orden->get_payment_method()
				|| ! $orden->needs_payment() || 'MXN' !== $orden->get_currency() ) {
				return self::error( 'pedido', __( 'Este pedido ya no se puede pagar con CoDi.', 'paga-con-codi' ), 400 );
			}
			$centavos = Paga_Con_Codi_Logica::a_centavos( $orden->get_total() );
			if ( null === $centavos || null !== Paga_Con_Codi_Logica::error_monto( $centavos / 100 ) ) {
				return self::error( 'pedido', __( 'Este pedido ya no se puede pagar con CoDi.', 'paga-con-codi' ), 400 );
			}
			return array(
				'pedido'    => 'wc-' . $orden->get_id(),
				'pedido_wc' => (int) $orden->get_id(),
				'centavos'  => $centavos,
				/* translators: %s: número de pedido */
				'concepto'  => Paga_Con_Codi_Logica::recortar( sprintf( __( 'Pedido %s', 'paga-con-codi' ), $orden->get_order_number() ) ),
			);
		}
		$boton = Paga_Con_Codi_Logica::leer_boton( self::llave_botones(), $r->get_param( 'boton' ) );
		if ( null === $boton ) {
			return self::error( 'boton', __( 'La página caducó. Recárgala e inténtalo de nuevo.', 'paga-con-codi' ), 400 );
		}
		return array(
			'pedido'    => 'pcc-' . wp_rand( 1000000, 9999999 ),
			'pedido_wc' => 0,
			'centavos'  => $boton['centavos'],
			'concepto'  => $boton['concepto'],
		);
	}

	/**
	 * GET cobros/{id}.
	 *
	 * @param WP_REST_Request $r Petición.
	 * @return WP_REST_Response|WP_Error
	 */
	public static function consultar( $r ) {
		$id    = (string) $r['id'];
		$local = self::almacen()->obtener( $id );
		if ( null === $local ) {
			return self::error( 'no_existe', __( 'No encontramos ese cobro.', 'paga-con-codi' ), 404 );
		}
		// Al backend, a lo más una vez cada 4 segundos por cobro.
		if ( 'PENDIENTE' === $local['estado'] && false === get_transient( 'pcc_consulta_' . $id ) ) {
			set_transient( 'pcc_consulta_' . $id, 1, 4 );
			$local = self::revisar( $local );
		}
		return new WP_REST_Response( array( 'id' => $id, 'estado' => $local['estado'] ), 200 );
	}

	/**
	 * Pregunta al backend por un cobro guardado y aplica el cambio. Devuelve el cobro con su estado nuevo.
	 *
	 * @param array $local Cobro guardado.
	 * @return array
	 */
	public static function revisar( array $local ) {
		$res = self::backend( Paga_Con_Codi_Ajustes::obtener() )->estado( $local['id'] );
		if ( ! $res['ok'] ) {
			return $local;
		}
		$nuevo = Paga_Con_Codi_Logica::estado_consultado( $local, $res['datos'] );
		if ( $nuevo === $local['estado'] ) {
			return $local;
		}
		$datos = array(
			'clave_rastreo' => isset( $res['datos']['claveRastreo'] ) && is_string( $res['datos']['claveRastreo'] ) ? substr( $res['datos']['claveRastreo'], 0, 64 ) : '',
		);
		$desde = 'VENCIDO' === $nuevo ? array( 'PENDIENTE' ) : array( 'PENDIENTE', 'VENCIDO' );
		if ( self::almacen()->actualizar_estado( $local['id'], $nuevo, $desde, $datos ) ) {
			self::aplicar_pedido( $local, 'PAGADO' === $nuevo ? 'pagado' : strtolower( $nuevo ), $datos );
		}
		return array_merge( $local, array( 'estado' => $nuevo ) );
	}

	/**
	 * POST aviso.
	 *
	 * @param WP_REST_Request $r Petición.
	 * @return WP_REST_Response
	 */
	public static function aviso( $r ) {
		$cuerpo = (string) $r->get_body();
		if ( strlen( $cuerpo ) > self::MAX_CUERPO ) {
			return new WP_REST_Response( array( 'error' => 'Cuerpo demasiado grande' ), 413 );
		}
		$enc = array(
			'webhook-id'        => (string) $r->get_header( 'webhook_id' ),
			'webhook-timestamp' => (string) $r->get_header( 'webhook_timestamp' ),
			'webhook-signature' => (string) $r->get_header( 'webhook_signature' ),
		);
		$aj  = Paga_Con_Codi_Ajustes::obtener();
		$res = Paga_Con_Codi_Logica::procesar_aviso( $aj['secreto_aviso'], $enc, $cuerpo, time(), self::almacen() );
		if ( null !== $res['accion'] ) {
			self::aplicar_pedido( $res['cobro'], $res['accion'], $res['datos'] );
		}
		return new WP_REST_Response( $res['respuesta'], $res['status'] );
	}

	/**
	 * Lleva el cambio al pedido de WooCommerce (si el cobro es de un pedido) y avisa a quien escuche.
	 *
	 * @param array  $cobro  Cobro guardado.
	 * @param string $accion «pagado», «revisar» o «vencido».
	 * @param array  $datos  {clave_rastreo}.
	 */
	public static function aplicar_pedido( array $cobro, $accion, array $datos ) {
		/**
		 * Un cobro de Paga con CoDi cambió de estado (también los del shortcode, que no tienen pedido).
		 *
		 * @param string $accion «pagado», «revisar» o «vencido».
		 * @param array  $cobro  Cobro guardado (celular enmascarado).
		 */
		do_action( 'paga_con_codi_cobro', $accion, $cobro );
		if ( empty( $cobro['pedido_wc'] ) || ! function_exists( 'wc_get_order' ) ) {
			return;
		}
		$orden = wc_get_order( (int) $cobro['pedido_wc'] );
		if ( ! $orden ) {
			return;
		}
		if ( 'pagado' === $accion ) {
			if ( 'pagar' === Paga_Con_Codi_Logica::decidir_pedido( $cobro['centavos'], $orden->get_total() ) && $orden->needs_payment() ) {
				// payment_complete pasa el pedido a «procesando», o a «completado» si todo es virtual o descargable.
				$orden->payment_complete( '' !== $datos['clave_rastreo'] ? $datos['clave_rastreo'] : $cobro['id'] );
				$orden->add_order_note( __( 'Paga con CoDi: pago confirmado.', 'paga-con-codi' ) );
			} else {
				$orden->update_status( 'on-hold', __( 'Paga con CoDi: el cobro se pagó, pero el monto no coincide con el total del pedido o el pedido ya no esperaba pago. Revísalo.', 'paga-con-codi' ) );
			}
		} elseif ( 'revisar' === $accion ) {
			$orden->update_status( 'on-hold', __( 'Paga con CoDi: el pago reportado no coincide con el cobro (monto o pedido). Revísalo antes de entregar.', 'paga-con-codi' ) );
		} elseif ( 'vencido' === $accion ) {
			$orden->add_order_note( __( 'Paga con CoDi: la solicitud de cobro venció sin pago.', 'paga-con-codi' ) );
		}
	}

	/**
	 * Cron: revisa los cobros pendientes de los dos últimos días.
	 */
	public static function revisar_pendientes() {
		if ( ! Paga_Con_Codi_Logica::ajustes_completos( Paga_Con_Codi_Ajustes::obtener() ) ) {
			return;
		}
		foreach ( self::almacen()->pendientes( time() - 2 * DAY_IN_SECONDS, 20 ) as $cobro ) {
			self::revisar( $cobro );
		}
	}
}
