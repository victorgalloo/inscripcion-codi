<?php
/**
 * Lógica pura del plugin: sin funciones de WordPress, para probarla con `php` solo.
 *
 * - Firma Standard Webhooks del aviso que manda el backend (la misma de wordpress/aws/cobros/firma.py).
 * - Montos en centavos, enmascarado del celular, validaciones y armado de las peticiones al backend.
 * - Botón firmado: el monto y el concepto del shortcode salen del servidor; el navegador solo devuelve el token.
 * - Procesar el aviso: firma, antigüedad, idempotencia por webhook-id y monto comparado contra el cobro guardado.
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Funciones puras (estáticas).
 */
final class Paga_Con_Codi_Logica {

	const TOLERANCIA_SEGUNDOS = 300;
	const MONTO_MAX_CENTAVOS  = 100000000; // 1,000,000 MXN, el tope del backend.
	const CONCEPTO_MAX        = 40;        // Caracteres que muestra la app bancaria.
	const ID_COBRO            = '/^[a-f0-9]{20}$/';
	const ID_AVISO            = '/^[A-Za-z0-9_.:\-]{1,128}$/';
	const SITIO               = '/^[a-z0-9](?:[a-z0-9\-]{1,38}[a-z0-9])?$/';
	const ESTADOS             = array( 'PENDIENTE', 'PAGADO', 'VENCIDO', 'REVISAR' );

	// ───────── firma Standard Webhooks ─────────

	/**
	 * Llave HMAC de un secreto «whsec_<base64>». Vacía si el secreto no es base64 válido.
	 *
	 * @param string $secreto Secreto del aviso.
	 * @return string
	 */
	private static function llave_hmac( $secreto ) {
		$secreto = (string) $secreto;
		$base64  = ( 0 === strpos( $secreto, 'whsec_' ) ) ? substr( $secreto, 6 ) : $secreto;
		$llave   = base64_decode( $base64, true ); // phpcs:ignore WordPress.PHP.DiscouragedPHPFunctions.obfuscation_base64_decode -- formato del secreto de Standard Webhooks.
		return false === $llave ? '' : $llave;
	}

	/**
	 * Firma «v1,<base64(HMAC-SHA256(llave, id.timestamp.cuerpo))>».
	 *
	 * @param string $secreto   Secreto «whsec_…».
	 * @param string $id        webhook-id.
	 * @param int    $timestamp webhook-timestamp (unix, segundos).
	 * @param string $cuerpo    Cuerpo crudo.
	 * @return string
	 */
	public static function firmar( $secreto, $id, $timestamp, $cuerpo ) {
		$mac = hash_hmac( 'sha256', $id . '.' . $timestamp . '.' . $cuerpo, self::llave_hmac( $secreto ), true );
		return 'v1,' . base64_encode( $mac ); // phpcs:ignore WordPress.PHP.DiscouragedPHPFunctions.obfuscation_base64_encode
	}

	/**
	 * Verifica un aviso firmado. Encabezados sin importar mayúsculas ni «-»/«_».
	 *
	 * @param string $secreto    Secreto del aviso.
	 * @param array  $encabezados Encabezados.
	 * @param string $cuerpo     Cuerpo crudo.
	 * @param int    $ahora      Unix, segundos.
	 * @return array{ok:bool, id?:string, timestamp?:int, motivo?:string}
	 */
	public static function verificar_firma( $secreto, array $encabezados, $cuerpo, $ahora ) {
		if ( '' === self::llave_hmac( $secreto ) ) {
			return array( 'ok' => false, 'motivo' => 'Secreto del aviso no configurado' );
		}
		$enc = array();
		foreach ( $encabezados as $k => $v ) {
			$enc[ str_replace( '_', '-', strtolower( (string) $k ) ) ] = is_array( $v ) ? (string) reset( $v ) : (string) $v;
		}
		$id     = isset( $enc['webhook-id'] ) ? $enc['webhook-id'] : '';
		$ts     = isset( $enc['webhook-timestamp'] ) ? $enc['webhook-timestamp'] : '';
		$firmas = isset( $enc['webhook-signature'] ) ? $enc['webhook-signature'] : '';
		if ( '' === $id || '' === $ts || '' === $firmas ) {
			return array( 'ok' => false, 'motivo' => 'Faltan encabezados webhook-*' );
		}
		if ( ! preg_match( '/^[0-9]{1,12}$/', $ts ) ) {
			return array( 'ok' => false, 'motivo' => 'webhook-timestamp inválido' );
		}
		$timestamp = (int) $ts;
		if ( abs( (int) $ahora - $timestamp ) > self::TOLERANCIA_SEGUNDOS ) {
			return array( 'ok' => false, 'motivo' => 'webhook-timestamp fuera de tolerancia' );
		}
		$esperada = substr( self::firmar( $secreto, $id, $timestamp, (string) $cuerpo ), 3 );
		foreach ( explode( ' ', $firmas ) as $firma ) {
			$partes = explode( ',', $firma, 2 );
			if ( 2 === count( $partes ) && 'v1' === $partes[0] && '' !== $partes[1] && hash_equals( $esperada, $partes[1] ) ) {
				return array( 'ok' => true, 'id' => $id, 'timestamp' => $timestamp );
			}
		}
		return array( 'ok' => false, 'motivo' => 'Firma inválida' );
	}

	// ───────── montos, concepto y celular ─────────

	/**
	 * Monto (número o texto «4850.00») a centavos. Null si no es un monto.
	 *
	 * @param mixed $monto Monto en pesos.
	 * @return int|null
	 */
	public static function a_centavos( $monto ) {
		if ( is_bool( $monto ) || null === $monto || is_array( $monto ) || is_object( $monto ) ) {
			return null;
		}
		if ( is_string( $monto ) ) {
			$monto = trim( $monto );
			if ( ! preg_match( '/^[0-9]+(\.[0-9]+)?$/', $monto ) ) {
				return null;
			}
		}
		if ( ! is_numeric( $monto ) ) {
			return null;
		}
		$f = (float) $monto;
		if ( ! is_finite( $f ) || $f < 0 ) {
			return null;
		}
		return (int) round( $f * 100 );
	}

	/**
	 * Mismo monto en centavos. Sin monto nunca coincide: un pago sin monto no se concilia.
	 *
	 * @param mixed $a Monto.
	 * @param mixed $b Monto.
	 * @return bool
	 */
	public static function montos_coinciden( $a, $b ) {
		$ca = self::a_centavos( $a );
		$cb = self::a_centavos( $b );
		return null !== $ca && null !== $cb && $ca === $cb;
	}

	/**
	 * Valida un monto de cobro. Devuelve el código de error o null.
	 *
	 * @param mixed $monto Monto en pesos.
	 * @return string|null
	 */
	public static function error_monto( $monto ) {
		$c = self::a_centavos( $monto );
		if ( null === $c || $c <= 0 || $c > self::MONTO_MAX_CENTAVOS ) {
			return 'monto_rango';
		}
		if ( abs( (float) $monto * 100 - $c ) > 1e-6 ) {
			return 'monto_decimales';
		}
		return null;
	}

	/**
	 * El monto como número para el JSON del backend: entero si no tiene centavos.
	 *
	 * @param int $centavos Centavos.
	 * @return int|float
	 */
	public static function monto_json( $centavos ) {
		return 0 === $centavos % 100 ? intdiv( $centavos, 100 ) : $centavos / 100;
	}

	/**
	 * «$4,850.00 MXN».
	 *
	 * @param int $centavos Centavos.
	 * @return string
	 */
	public static function formatear_monto( $centavos ) {
		return '$' . number_format( $centavos / 100, 2, '.', ',' ) . ' MXN';
	}

	/**
	 * Largo en caracteres (UTF-8) sin depender de mbstring.
	 *
	 * @param string $texto Texto.
	 * @return int
	 */
	public static function largo( $texto ) {
		$n = preg_match_all( '/./us', (string) $texto );
		return false === $n ? strlen( (string) $texto ) : $n;
	}

	/**
	 * Valida el concepto. Devuelve el código de error o null.
	 *
	 * @param mixed $concepto Concepto.
	 * @return string|null
	 */
	public static function error_concepto( $concepto ) {
		if ( ! is_string( $concepto ) || '' === trim( $concepto ) ) {
			return 'concepto_vacio';
		}
		if ( ! preg_match( '//u', $concepto ) || preg_match( '/[\x00-\x1F\x7F]/', $concepto ) ) {
			return 'concepto_caracteres';
		}
		if ( self::largo( $concepto ) > self::CONCEPTO_MAX ) {
			return 'concepto_largo';
		}
		return null;
	}

	/**
	 * Recorta un texto a `$max` caracteres UTF-8.
	 *
	 * @param string $texto Texto.
	 * @param int    $max   Caracteres.
	 * @return string
	 */
	public static function recortar( $texto, $max = self::CONCEPTO_MAX ) {
		preg_match_all( '/./us', (string) $texto, $m );
		return trim( implode( '', array_slice( $m[0], 0, $max ) ) );
	}

	/**
	 * Diez dígitos del celular (acepta espacios, guiones y el +52 o 521). Null si no es un celular de México.
	 *
	 * @param mixed $celular Lo que escribió la familia.
	 * @return string|null
	 */
	public static function normalizar_celular( $celular ) {
		if ( ! is_string( $celular ) && ! is_int( $celular ) ) {
			return null;
		}
		$d = preg_replace( '/\D+/', '', (string) $celular );
		if ( 12 === strlen( $d ) && 0 === strpos( $d, '52' ) ) {
			$d = substr( $d, 2 );
		} elseif ( 13 === strlen( $d ) && 0 === strpos( $d, '521' ) ) {
			$d = substr( $d, 3 );
		}
		return preg_match( '/^[0-9]{10}$/', $d ) ? $d : null;
	}

	/**
	 * Solo los dos últimos dígitos, con el mismo formato del backend. El celular completo no se guarda ni se muestra.
	 *
	 * @param string $celular Celular.
	 * @return string
	 */
	public static function enmascarar_celular( $celular ) {
		$d = preg_replace( '/\D+/', '', (string) $celular );
		return "\u{2022}\u{2022} \u{2022}\u{2022}\u{2022}\u{2022} \u{2022}\u{2022}" . ( strlen( $d ) >= 2 ? substr( $d, -2 ) : '' );
	}

	/**
	 * El celular que viene del backend, solo si ya está enmascarado; si no, se enmascara aquí.
	 *
	 * @param mixed $celular Celular de la respuesta.
	 * @return string
	 */
	public static function celular_seguro( $celular ) {
		if ( ! is_string( $celular ) || '' === $celular ) {
			return '';
		}
		$digitos = preg_replace( '/\D+/', '', $celular );
		return strlen( $digitos ) <= 2 ? $celular : self::enmascarar_celular( $digitos );
	}

	// ───────── backend ─────────

	/**
	 * La URL del backend (`UrlApi` del stack), normalizada: solo https, sin usuario, consulta ni fragmento.
	 *
	 * @param mixed $url URL.
	 * @return string|null
	 */
	public static function url_api_valida( $url ) {
		if ( ! is_string( $url ) || '' === trim( $url ) ) {
			return null;
		}
		$url = trim( $url );
		$p   = parse_url( $url ); // phpcs:ignore WordPress.WP.AlternativeFunctions.parse_url_parse_url -- lógica pura, sin WordPress.
		if ( ! is_array( $p ) || ! isset( $p['scheme'], $p['host'] ) || 'https' !== strtolower( $p['scheme'] )
			|| isset( $p['user'] ) || isset( $p['pass'] ) || isset( $p['query'] ) || isset( $p['fragment'] )
			|| ! preg_match( '/^[A-Za-z0-9.\-]+$/', $p['host'] ) ) {
			return null;
		}
		return rtrim( $url, '/' );
	}

	/**
	 * ¿La URL va al backend configurado? (mismo esquema, host y puerto, y bajo su ruta).
	 *
	 * @param string $base URL del backend.
	 * @param string $url  URL a llamar.
	 * @return bool
	 */
	public static function va_al_backend( $base, $url ) {
		$base = self::url_api_valida( $base );
		if ( null === $base || ! is_string( $url ) || 0 !== strpos( $url, $base . '/' ) ) {
			return false;
		}
		$pb = parse_url( $base ); // phpcs:ignore WordPress.WP.AlternativeFunctions.parse_url_parse_url
		$pu = parse_url( $url ); // phpcs:ignore WordPress.WP.AlternativeFunctions.parse_url_parse_url
		return is_array( $pu ) && isset( $pu['host'] ) && strtolower( $pu['host'] ) === strtolower( $pb['host'] )
			&& ( isset( $pu['port'] ) ? $pu['port'] : 443 ) === ( isset( $pb['port'] ) ? $pb['port'] : 443 );
	}

	/**
	 * Encabezados de autenticación del sitio. La llave solo viaja del servidor de WordPress al backend.
	 *
	 * @param array $ajustes Ajustes del plugin.
	 * @return array
	 */
	private static function encabezados( array $ajustes ) {
		return array(
			'X-Sitio'       => (string) $ajustes['sitio_id'],
			'Authorization' => 'Bearer ' . (string) $ajustes['llave_sitio'],
			'Accept'        => 'application/json',
		);
	}

	/**
	 * Ajustes completos y válidos para hablar con el backend.
	 *
	 * @param array $ajustes Ajustes.
	 * @return bool
	 */
	public static function ajustes_completos( array $ajustes ) {
		return null !== self::url_api_valida( isset( $ajustes['url_api'] ) ? $ajustes['url_api'] : '' )
			&& isset( $ajustes['sitio_id'], $ajustes['llave_sitio'], $ajustes['secreto_aviso'] )
			&& preg_match( self::SITIO, (string) $ajustes['sitio_id'] )
			&& '' !== (string) $ajustes['llave_sitio'] && '' !== self::llave_hmac( $ajustes['secreto_aviso'] );
	}

	/**
	 * `POST /cobros` del backend. Con celular → push CoDi; sin celular → QR.
	 *
	 * @param array $ajustes Ajustes del plugin.
	 * @param array $datos   {pedido, centavos, concepto, celular?}.
	 * @return array{metodo:string, url:string, encabezados:array, cuerpo:string}
	 * @throws InvalidArgumentException Si algo no es válido.
	 */
	public static function peticion_cobro( array $ajustes, array $datos ) {
		if ( ! self::ajustes_completos( $ajustes ) ) {
			throw new InvalidArgumentException( 'ajustes_incompletos' );
		}
		$pedido = isset( $datos['pedido'] ) ? (string) $datos['pedido'] : '';
		if ( ! preg_match( '/^[A-Za-z0-9\-]{1,64}$/', $pedido ) ) {
			throw new InvalidArgumentException( 'pedido' );
		}
		$centavos = isset( $datos['centavos'] ) ? $datos['centavos'] : null;
		if ( ! is_int( $centavos ) || $centavos <= 0 || $centavos > self::MONTO_MAX_CENTAVOS ) {
			throw new InvalidArgumentException( 'monto_rango' );
		}
		$concepto = isset( $datos['concepto'] ) ? $datos['concepto'] : null;
		$error    = self::error_concepto( $concepto );
		if ( null !== $error ) {
			throw new InvalidArgumentException( $error );
		}
		$cuerpo = array(
			'pedido'   => $pedido,
			'monto'    => self::monto_json( $centavos ),
			'concepto' => $concepto,
		);
		if ( isset( $datos['celular'] ) && null !== $datos['celular'] ) {
			$celular = self::normalizar_celular( $datos['celular'] );
			if ( null === $celular ) {
				throw new InvalidArgumentException( 'celular' );
			}
			$cuerpo['celular'] = $celular;
		}
		return array(
			'metodo'      => 'POST',
			'url'         => self::url_api_valida( $ajustes['url_api'] ) . '/cobros',
			'encabezados' => self::encabezados( $ajustes ) + array( 'Content-Type' => 'application/json' ),
			'cuerpo'      => (string) json_encode( $cuerpo, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES ),
		);
	}

	/**
	 * `GET /cobros/{id}` del backend.
	 *
	 * @param array  $ajustes Ajustes.
	 * @param string $id      Id del cobro (20 hex).
	 * @return array{metodo:string, url:string, encabezados:array, cuerpo:null}
	 * @throws InvalidArgumentException Si algo no es válido.
	 */
	public static function peticion_estado( array $ajustes, $id ) {
		if ( ! self::ajustes_completos( $ajustes ) ) {
			throw new InvalidArgumentException( 'ajustes_incompletos' );
		}
		if ( ! is_string( $id ) || ! preg_match( self::ID_COBRO, $id ) ) {
			throw new InvalidArgumentException( 'id' );
		}
		return array(
			'metodo'      => 'GET',
			'url'         => self::url_api_valida( $ajustes['url_api'] ) . '/cobros/' . $id,
			'encabezados' => self::encabezados( $ajustes ),
			'cuerpo'      => null,
		);
	}

	/**
	 * Lee la respuesta del backend. El mensaje de error del backend no se reenvía al navegador.
	 *
	 * @param int    $status Código HTTP.
	 * @param string $cuerpo Cuerpo.
	 * @return array{ok:bool, status:int, datos?:array}
	 */
	public static function leer_respuesta( $status, $cuerpo ) {
		$j = json_decode( (string) $cuerpo, true );
		if ( $status < 200 || $status >= 300 || ! is_array( $j ) ) {
			return array( 'ok' => false, 'status' => (int) $status );
		}
		return array( 'ok' => true, 'status' => (int) $status, 'datos' => $j );
	}

	// ───────── botón firmado (shortcode y bloque) ─────────

	/**
	 * Base64 para URL, sin relleno.
	 *
	 * @param string $bytes Bytes.
	 * @return string
	 */
	private static function b64url( $bytes ) {
		return rtrim( strtr( base64_encode( $bytes ), '+/', '-_' ), '=' ); // phpcs:ignore WordPress.PHP.DiscouragedPHPFunctions.obfuscation_base64_encode
	}

	/**
	 * Token del botón: el monto y el concepto los pone el servidor y van firmados; el navegador no los puede cambiar.
	 *
	 * @param string $llave    Llave de los botones (opción del sitio, aleatoria).
	 * @param int    $centavos Centavos.
	 * @param string $concepto Concepto.
	 * @return string
	 */
	public static function firmar_boton( $llave, $centavos, $concepto ) {
		$datos = self::b64url( (string) json_encode( array( 'm' => (int) $centavos, 'c' => (string) $concepto ), JSON_UNESCAPED_UNICODE ) );
		return $datos . '.' . self::b64url( hash_hmac( 'sha256', 'boton.' . $datos, (string) $llave, true ) );
	}

	/**
	 * Lee un token de botón. Null si la firma no cuadra o los datos no son válidos.
	 *
	 * @param string $llave Llave de los botones.
	 * @param mixed  $token Token que devolvió el navegador.
	 * @return array{centavos:int, concepto:string}|null
	 */
	public static function leer_boton( $llave, $token ) {
		if ( '' === (string) $llave || ! is_string( $token ) || strlen( $token ) > 512
			|| ! preg_match( '/^([A-Za-z0-9_\-]+)\.([A-Za-z0-9_\-]+)$/', $token, $m ) ) {
			return null;
		}
		$esperada = self::b64url( hash_hmac( 'sha256', 'boton.' . $m[1], (string) $llave, true ) );
		if ( ! hash_equals( $esperada, $m[2] ) ) {
			return null;
		}
		$json = base64_decode( strtr( $m[1], '-_', '+/' ), true ); // phpcs:ignore WordPress.PHP.DiscouragedPHPFunctions.obfuscation_base64_decode
		$d    = false === $json ? null : json_decode( $json, true );
		if ( ! is_array( $d ) || ! isset( $d['m'], $d['c'] ) || ! is_int( $d['m'] ) || $d['m'] <= 0
			|| $d['m'] > self::MONTO_MAX_CENTAVOS || null !== self::error_concepto( $d['c'] ) ) {
			return null;
		}
		return array( 'centavos' => $d['m'], 'concepto' => $d['c'] );
	}

	// ───────── confirmación ─────────

	/**
	 * Qué hacer con el pedido de WooCommerce cuando el cobro quedó pagado: el monto se compara contra el total.
	 *
	 * @param int   $centavos_cobro Centavos del cobro guardado.
	 * @param mixed $total_pedido   Total actual del pedido.
	 * @return string «pagar» o «revisar».
	 */
	public static function decidir_pedido( $centavos_cobro, $total_pedido ) {
		$total = self::a_centavos( $total_pedido );
		return ( null !== $total && $total === (int) $centavos_cobro ) ? 'pagar' : 'revisar';
	}

	/**
	 * El estado nuevo de un cobro guardado según lo que respondió `GET /cobros/{id}`.
	 *
	 * @param array $local  Cobro guardado (centavos, pedido, estado).
	 * @param array $remoto Respuesta del backend.
	 * @return string
	 */
	public static function estado_consultado( array $local, array $remoto ) {
		$estado = isset( $remoto['estado'] ) ? (string) $remoto['estado'] : '';
		if ( 'PAGADO' === $estado ) {
			$monto_ok  = self::montos_coinciden( isset( $remoto['monto'] ) ? $remoto['monto'] : null, $local['centavos'] / 100 );
			$pedido_ok = isset( $remoto['pedido'] ) && (string) $remoto['pedido'] === (string) $local['pedido'];
			return ( $monto_ok && $pedido_ok ) ? 'PAGADO' : 'REVISAR';
		}
		if ( in_array( $estado, array( 'VENCIDO', 'REVISAR' ), true ) ) {
			return $estado;
		}
		return (string) $local['estado'];
	}

	/**
	 * Procesa el aviso firmado del backend: firma y antigüedad, idempotencia por webhook-id, monto contra el cobro.
	 *
	 * El aviso se marca visto solo cuando ya se sabe a qué cobro va (como en el backend): un aviso de un cobro
	 * que este sitio no conoce no gasta su webhook-id.
	 *
	 * @param string               $secreto     Secreto del aviso.
	 * @param array                $encabezados Encabezados.
	 * @param string               $cuerpo      Cuerpo crudo.
	 * @param int                  $ahora       Unix, segundos.
	 * @param Paga_Con_Codi_Almacen $almacen    Dónde viven los cobros y los avisos vistos.
	 * @return array{status:int, respuesta:array, accion:?string, cobro:?array, datos:array}
	 */
	public static function procesar_aviso( $secreto, array $encabezados, $cuerpo, $ahora, Paga_Con_Codi_Almacen $almacen ) {
		$fin = function ( $status, array $respuesta, $accion = null, $cobro = null, array $datos = array() ) {
			return array( 'status' => $status, 'respuesta' => $respuesta, 'accion' => $accion, 'cobro' => $cobro, 'datos' => $datos );
		};
		$v = self::verificar_firma( $secreto, $encabezados, $cuerpo, $ahora );
		if ( ! $v['ok'] ) {
			return $fin( 401, array( 'error' => $v['motivo'] ) );
		}
		if ( ! preg_match( self::ID_AVISO, $v['id'] ) ) {
			return $fin( 400, array( 'error' => 'webhook-id inválido' ) );
		}
		$p = json_decode( (string) $cuerpo, true );
		if ( ! is_array( $p ) || ! isset( $p['type'] ) || 'cobro.pagado' !== $p['type'] || ! isset( $p['cobro'] ) || ! is_array( $p['cobro'] ) ) {
			return $fin( 200, array( 'ok' => true, 'ignorado' => 'Evento no soportado' ) );
		}
		$c  = $p['cobro'];
		$id = isset( $c['id'] ) ? (string) $c['id'] : '';
		if ( ! preg_match( self::ID_COBRO, $id ) ) {
			return $fin( 400, array( 'error' => 'Cobro inválido' ) );
		}
		$local = $almacen->obtener( $id );
		if ( null === $local ) {
			return $fin( 404, array( 'error' => 'Cobro desconocido' ) );
		}
		if ( ! $almacen->marcar_aviso( $v['id'] ) ) {
			return $fin( 200, array( 'ok' => true, 'repetido' => true ) );
		}
		$datos = array( 'clave_rastreo' => isset( $c['claveRastreo'] ) && is_string( $c['claveRastreo'] ) ? substr( $c['claveRastreo'], 0, 64 ) : '' );
		if ( 'PAGADO' !== self::estado_consultado( $local, $c ) || ( isset( $c['estado'] ) && 'PAGADO' !== $c['estado'] ) ) {
			$cambio = $almacen->actualizar_estado( $id, 'REVISAR', array( 'PENDIENTE', 'VENCIDO' ) );
			return $fin( 200, array( 'ok' => true, 'revisar' => 'El monto o el pedido no coinciden' ), $cambio ? 'revisar' : null, $local, $datos );
		}
		$cambio = $almacen->actualizar_estado( $id, 'PAGADO', array( 'PENDIENTE', 'VENCIDO' ), $datos );
		return $fin( 200, array( 'ok' => true ), $cambio ? 'pagado' : null, $local, $datos );
	}
}
