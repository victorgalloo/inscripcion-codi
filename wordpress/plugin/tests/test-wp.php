<?php
/**
 * Lo que toca a WordPress: ajustes, shortcode, consultas preparadas, cliente del backend y revisión del código
 * fuente (sin eval, sin llamadas a otros dominios, guardas ABSPATH, dominio de texto, nada de Inscrito).
 *
 * @package PagaConCodi
 */

function archivos_plugin( $extension ) {
	$salida = array();
	$it     = new RecursiveIteratorIterator( new RecursiveDirectoryIterator( PAGA_CON_CODI_DIR, FilesystemIterator::SKIP_DOTS ) );
	foreach ( $it as $f ) {
		if ( substr( $f->getFilename(), -strlen( $extension ) ) === $extension ) {
			$salida[] = $f->getPathname();
		}
	}
	sort( $salida );
	return $salida;
}

prueba(
	'ajustes_conservan_las_llaves_si_vienen_vacias_y_no_las_muestran',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		$nuevo = Paga_Con_Codi_Ajustes::sanear(
			array( 'url_api' => 'https://otra.execute-api.us-east-1.amazonaws.com/', 'sitio_id' => 'Colegio-Demo', 'llave_sitio' => '', 'secreto_aviso' => '', 'beneficiario' => '<b>Colegio</b> Ejemplo' )
		);
		igual( 'https://otra.execute-api.us-east-1.amazonaws.com', $nuevo['url_api'] );
		igual( 'colegio-demo', $nuevo['sitio_id'] );
		igual( 'llave-del-sitio-de-prueba-ficticia', $nuevo['llave_sitio'] );
		igual( ajustes_prueba()['secreto_aviso'], $nuevo['secreto_aviso'] );
		igual( 'Colegio Ejemplo', $nuevo['beneficiario'] );
		ob_start();
		Paga_Con_Codi_Ajustes::pagina();
		$html = ob_get_clean();
		verdad( false === strpos( $html, 'llave-del-sitio-de-prueba-ficticia' ), 'la llave no se imprime' );
		verdad( false === strpos( $html, substr( ajustes_prueba()['secreto_aviso'], 6 ) ), 'el secreto no se imprime' );
		igual( 2, substr_count( $html, 'type="password"' ) );
		verdad( false !== strpos( $html, 'guardada' ) );
		verdad( false !== strpos( $html, 'name="_wpnonce"' ), 'el formulario lleva nonce' );
		verdad( false !== strpos( $html, 'no es un producto oficial de pey ni de Banco de México' ) );
	}
);

prueba(
	'ajustes_sin_permiso_o_con_datos_malos_no_cambian',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		$GLOBALS['wp_dobles']['capacidad'] = false;
		igual( ajustes_prueba(), Paga_Con_Codi_Ajustes::sanear( array( 'url_api' => 'https://malo.example' ) ) );
		ob_start();
		Paga_Con_Codi_Ajustes::pagina();
		igual( '', ob_get_clean() );
		$GLOBALS['wp_dobles']['capacidad'] = true;
		$nuevo = Paga_Con_Codi_Ajustes::sanear(
			array( 'url_api' => 'http://inseguro.example', 'sitio_id' => 'sitio con espacios', 'llave_sitio' => 'corta', 'secreto_aviso' => 'no-es-whsec',
			       'beneficiario' => 'Colegio Ejemplo, S.C. (ficticio)', 'url_privacidad' => 'https://colegio.example/aviso' )
		);
		igual( ajustes_prueba(), $nuevo );
		igual( array( 'url_api', 'sitio_id', 'llave_sitio', 'secreto_aviso' ), $GLOBALS['wp_dobles']['errores'] );
	}
);

prueba(
	'shortcode_dice_quien_cuanto_y_concepto_pide_el_si_y_escapa',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba( array( 'beneficiario' => 'Colegio "Ejemplo" <S.C.>' ) ) );
		$html = Paga_Con_Codi_Formulario::shortcode( array( 'monto' => '4850', 'concepto' => 'Inscripción <script>x</script>2027' ) );
		verdad( false === strpos( $html, '<script>' ), 'sin script' );
		verdad( false !== strpos( $html, 'Colegio &quot;Ejemplo&quot; &lt;S.C.&gt;' ), 'quién cobra, escapado' );
		verdad( false !== strpos( $html, '$4,850.00 MXN' ), 'cuánto' );
		verdad( false !== strpos( $html, 'Inscripción x2027' ), 'concepto saneado' );
		verdad( false !== strpos( $html, 'name="acepta" type="checkbox"' ), 'casilla del sí' );
		verdad( false !== strpos( $html, 'href="https://colegio.example/aviso"' ), 'liga al aviso de privacidad' );
		verdad( false !== strpos( $html, 'no es un producto oficial de pey ni de Banco de México' ) );
		verdad( false === strpos( $html, 'llave-del-sitio' ) && false === strpos( $html, substr( ajustes_prueba()['secreto_aviso'], 6 ) ), 'sin llaves en la página' );
		preg_match( '/data-paga-con-codi="([^"]+)"/', $html, $m );
		$cfg = json_decode( html_entity_decode( $m[1], ENT_QUOTES ), true );
		igual( 'https://colegio.example/wp-json/paga-con-codi/v1/', $cfg['rest'] );
		igual( 'nonce-bueno', $cfg['nonce'] );
		igual( array( 'centavos' => 485000, 'concepto' => 'Inscripción x2027' ), Paga_Con_Codi_Logica::leer_boton( Paga_Con_Codi_Cobros::llave_botones(), $cfg['boton'] ) );
		verdad( ! isset( $cfg['monto'] ), 'el monto no viaja suelto' );
	}
);

prueba(
	'shortcode_mal_configurado_solo_avisa_a_quien_administra',
	function () {
		update_option( 'paga_con_codi_ajustes', ajustes_prueba() );
		verdad( false !== strpos( Paga_Con_Codi_Formulario::shortcode( array( 'monto' => '0', 'concepto' => 'x' ) ), 'monto' ) );
		$GLOBALS['wp_dobles']['capacidad'] = false;
		igual( '', Paga_Con_Codi_Formulario::shortcode( array( 'monto' => '0', 'concepto' => 'x' ) ) );
		update_option( 'paga_con_codi_ajustes', array() );
		igual( '', Paga_Con_Codi_Formulario::shortcode( array( 'monto' => '10', 'concepto' => 'x' ) ) );
	}
);

prueba(
	'almacen_wpdb_prepara_todas_las_consultas',
	function () {
		$db = new WPDB_Falso();
		$a  = new Paga_Con_Codi_Almacen_WPDB( $db );
		verdad( $a->marcar_aviso( "aviso_1' OR '1'='1" ) );
		verdad( false !== strpos( $db->consultas[0], "INSERT IGNORE INTO wp_paga_con_codi_avisos (aviso_id, recibido) VALUES ('aviso_1\\' OR \\'1\\'=\\'1'," ) );
		$db->filas_afectadas = 0;
		verdad( ! $a->marcar_aviso( 'aviso_1' ), 'repetido' );
		$db->filas_afectadas = 1;
		verdad( $a->actualizar_estado( '0123456789abcdef0123', 'PAGADO', array( 'PENDIENTE', 'VENCIDO' ), array( 'clave_rastreo' => 'R1' ) ) );
		verdad( false !== strpos( end( $db->consultas ), "SET estado = 'PAGADO'" ) );
		verdad( false !== strpos( end( $db->consultas ), "clave_rastreo = 'R1' WHERE id = '0123456789abcdef0123' AND estado IN ('PENDIENTE', 'VENCIDO')" ) );
		verdad( ! $a->actualizar_estado( 'x', 'BORRADO', array( 'PENDIENTE' ) ), 'estado desconocido' );
		$a->guardar( cobro_guardado( array( 'celular' => '5512345678' ) ) );
		igual( '•• •••• ••78', $db->insertados[0][1]['celular'] );
		$db->fila = array( 'id' => '0123456789abcdef0123', 'pedido' => 'wc-1', 'pedido_wc' => '1', 'centavos' => '100', 'concepto' => 'x', 'medio' => 'qr', 'estado' => 'PENDIENTE', 'celular' => '', 'clave_rastreo' => '', 'creado' => '2026-12-02 00:00:00' );
		igual( 100, $a->obtener( "0123' --" )['centavos'] );
		verdad( false !== strpos( end( $db->consultas ), "WHERE id = '0123\\' --'" ) );
		igual( 1, count( $a->pendientes( 0, 5 ) ) );
		verdad( false !== strpos( end( $db->consultas ), 'LIMIT 5' ) );
	}
);

prueba(
	'backend_con_error_de_red_o_respuesta_mala_no_truena',
	function () {
		$b = new Paga_Con_Codi_Backend( ajustes_prueba(), function () { return new WP_Error( 'http_request_failed', 'x' ); } );
		igual( false, $b->estado( '0123456789abcdef0123' )['ok'] );
		$b = new Paga_Con_Codi_Backend( ajustes_prueba(), function () { return array( 'response' => array( 'code' => 502 ), 'body' => '{"error":"pey rechazó"}' ); } );
		igual( array( 'ok' => false, 'status' => 502 ), $b->estado( '0123456789abcdef0123' ) );
		$llamado = false;
		$b = new Paga_Con_Codi_Backend( ajustes_prueba( array( 'url_api' => 'http://inseguro.example' ) ), function () use ( &$llamado ) { $llamado = true; } );
		igual( false, $b->estado( '0123456789abcdef0123' )['ok'] );
		verdad( ! $llamado, 'sin https no se llama' );
	}
);

prueba(
	'codigo_sin_eval_sin_otros_dominios_y_sin_inscrito',
	function () {
		$prohibido = '/\b(eval|assert|create_function|shell_exec|exec|system|passthru|proc_open|popen|curl_init|fsockopen|file_get_contents|wp_remote_get|wp_remote_post|wp_remote_request|wp_safe_remote_get|wp_safe_remote_post)\s*\(/i';
		foreach ( archivos_plugin( '.php' ) as $f ) {
			$codigo = file_get_contents( $f );
			verdad( ! preg_match( $prohibido, $codigo, $m ), basename( $f ) . ': ' . ( isset( $m[0] ) ? $m[0] : '' ) );
			verdad( false === stripos( $codigo, 'inscrito' ), basename( $f ) . ' menciona Inscrito' );
		}
		$llamadas = 0;
		foreach ( archivos_plugin( '.php' ) as $f ) {
			$llamadas += preg_match_all( "/'wp_safe_remote_request'/", file_get_contents( $f ) );
		}
		igual( 1, $llamadas, 'una sola salida HTTP: el cliente del backend' );
		foreach ( archivos_plugin( '.js' ) as $f ) {
			$codigo = file_get_contents( $f );
			verdad( ! preg_match( '/\beval\s*\(|new Function\s*\(/', $codigo ), basename( $f ) );
			verdad( false === stripos( $codigo, 'inscrito' ), basename( $f ) . ' menciona Inscrito' );
			verdad( ! preg_match( '#fetch\(\s*["\']https?://#', $codigo ), basename( $f ) . ' llama a otro dominio' );
		}
		foreach ( array( 'readme.txt' ) as $f ) {
			verdad( false === stripos( file_get_contents( PAGA_CON_CODI_DIR . $f ), 'inscrito' ) );
		}
	}
);

prueba(
	'cada_php_tiene_guarda_y_cada_texto_su_dominio',
	function () {
		$textos = 0;
		foreach ( archivos_plugin( '.php' ) as $f ) {
			$codigo = file_get_contents( $f );
			$guarda = 'uninstall.php' === basename( $f ) ? "defined( 'WP_UNINSTALL_PLUGIN' ) || exit;" : "defined( 'ABSPATH' ) || exit;";
			verdad( false !== strpos( $codigo, $guarda ), basename( $f ) . ' sin guarda' );
			$todas = preg_match_all( '/\b(?:__|esc_html__|esc_html_e|esc_attr__|_e|_x|_n)\(/', $codigo );
			$con   = preg_match_all( "/\\b(?:__|esc_html__|esc_html_e|esc_attr__)\\(\\s*'(?:[^'\\\\]|\\\\.)*'\\s*,\\s*'paga-con-codi'\\s*\\)/", $codigo );
			igual( $todas, $con, basename( $f ) . ': textos sin el dominio paga-con-codi' );
			$textos += $con;
		}
		verdad( $textos > 50, "solo $textos textos" );
		$cabecera = file_get_contents( PAGA_CON_CODI_DIR . 'paga-con-codi.php' );
		foreach ( array( 'Plugin Name:       Paga con CoDi', 'Requires PHP:      7.4', 'License:           GPL-2.0-or-later', 'Text Domain:       paga-con-codi' ) as $linea ) {
			verdad( false !== strpos( $cabecera, $linea ), $linea );
		}
	}
);

// Dobles del registro de bloques (solo para la prueba de abajo).
function wp_register_script( $h, $src = '', $deps = array(), $ver = false, $pie = false ) { $GLOBALS['wp_dobles']['registrados'][ $h ] = $deps; }
function wp_set_script_translations( $h, $dominio, $ruta = '' ) {}
function register_block_type( $nombre, $args = array() ) { $GLOBALS['wp_dobles']['bloques'][ $nombre ] = $args; }

prueba(
	'bloque_con_api_3_en_php_y_en_js',
	function () {
		// En WordPress 6.9+ un bloque con apiVersion 2 o menor avisa «deprecated» en la consola del editor (visto en el
		// banco de wordpress/pruebas-wp con WordPress 7.1.5). Debe ser 3 en el registro del servidor y en el del editor.
		Paga_Con_Codi_Formulario::bloque();
		$b = $GLOBALS['wp_dobles']['bloques']['paga-con-codi/boton'];
		igual( 3, $b['api_version'] );
		igual( 'paga-con-codi-bloque', $b['editor_script'] );
		verdad( in_array( 'wp-block-editor', $GLOBALS['wp_dobles']['registrados']['paga-con-codi-bloque'], true ) );
		$js = file_get_contents( PAGA_CON_CODI_DIR . 'assets/js/bloque.js' );
		verdad( 1 === preg_match_all( '/apiVersion:\s*(\d+)/', $js, $m ) && '3' === $m[1][0], 'apiVersion del JS: ' . implode( ',', $m[1] ) );
		verdad( false !== strpos( $js, 'useBlockProps(' ), 'API 3 necesita useBlockProps' );
	}
);

prueba(
	'cada_texto_con_marcadores_lleva_su_comentario_para_traductores',
	function () {
		// `wp i18n make-pot` (WP-CLI 3.0.1, en el banco de wordpress/pruebas-wp) avisaba: «The string "Paga con CoDi:
		// solicitud de cobro enviada a %s." contains placeholders but has no "translators:" comment». El comentario
		// estaba antes del «?» del ternario y make-pot no lo liga. Regla: la línea anterior trae «translators:» y la
		// línea del texto no empieza con «?» ni «:».
		foreach ( archivos_plugin( '.php' ) as $f ) {
			$lineas = file( $f );
			foreach ( $lineas as $i => $linea ) {
				if ( ! preg_match( "/__\\(\\s*'[^']*%(?:\\d\\\$)?[sd]/", $linea ) ) {
					continue;
				}
				$anterior = '';
				for ( $j = $i - 1; $j >= 0 && '' === $anterior; $j-- ) {
					$anterior = trim( $lineas[ $j ] );
				}
				verdad( false !== strpos( $anterior, 'translators:' ), basename( $f ) . ':' . ( $i + 1 ) . ' sin comentario para traductores' );
				verdad( ! preg_match( '/^\s*[?:]/', $linea ), basename( $f ) . ':' . ( $i + 1 ) . ' el texto va tras «?» o «:» (make-pot no liga el comentario)' );
			}
		}
	}
);
