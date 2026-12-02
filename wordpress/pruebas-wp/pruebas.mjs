// Comprobaciones de «Paga con CoDi» en un WordPress de verdad. Lo corre correr.sh (no se corre solo).
// Usa: wp-cli y MariaDB por `docker compose exec`, el backend local (control en PCC_CONTROL) y Chrome sin ventana
// con Playwright (perfil propio por contexto en .tmp/perfiles, timeout en cada paso). Capturas en capturas/.
import { spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire( import.meta.url );
const { chromium } = require( process.env.HOME + '/.local/lib/node_modules/@playwright/cli/node_modules/playwright' );

const AQUI = path.dirname( new URL( import.meta.url ).pathname );
const URL_WP = process.env.PCC_URL;
const CONTROL = process.env.PCC_CONTROL;
const TMP = process.env.PCC_TMP;
const ZIP = process.env.PCC_ZIP;
const CAPTURAS = path.join( AQUI, 'capturas' );
const DC = [ 'compose', '-p', 'pcc-prueba', '-f', path.join( AQUI, 'docker-compose.yml' ) ];
const CHROME = fs.existsSync( '/usr/bin/google-chrome' ) ? '/usr/bin/google-chrome' : undefined;
const T = 20000; // timeout por paso

// ───────── utilidades ─────────
function dc( args, { permitirFalla = false } = {} ) {
	const r = spawnSync( 'docker', [ ...DC, ...args ], { encoding: 'utf8', timeout: 300000, maxBuffer: 64 << 20 } );
	const salida = { out: ( r.stdout || '' ).trim(), err: ( r.stderr || '' ).trim(), status: r.status };
	if ( r.status !== 0 && ! permitirFalla ) {
		throw new Error( `docker ${ args.slice( 0, 6 ).join( ' ' ) } → ${ r.status }: ${ salida.err || salida.out }` );
	}
	return salida;
}
// wp-cli con 512M: WooCommerce 11 + wp-cli rozan el límite de 128M de la imagen (sin el plugin también).
const WP = [ 'exec', '-T', 'cli', 'php', '-d', 'memory_limit=512M', '/usr/local/bin/wp' ];
const wp = ( ...a ) => dc( [ ...WP, ...a ] ).out;
const wpR = ( ...a ) => dc( [ ...WP, ...a ], { permitirFalla: true } );
const php = ( codigo ) => wp( 'eval', codigo );
const sql = ( q ) => dc( [ 'exec', '-T', 'db', 'mariadb', '-uwp', '-pwp-prueba-local', 'wp', '-N', '-B', '-e', q ] ).out;
const dormir = ( ms ) => new Promise( ( r ) => setTimeout( r, ms ) );
const estadoCobro = ( id ) => sql( `SELECT estado FROM wp_paga_con_codi_cobros WHERE id='${ id.replace( /[^a-f0-9]/g, '' ) }'` );
const estadoPedido = ( id ) => php( `echo wc_get_order( ${ Number( id ) } )->get_status();` );
const reiniciarLimites = () => sql( "DELETE FROM wp_options WHERE option_name LIKE '\\_transient\\_%pcc\\_%' OR option_name LIKE '\\_transient\\_timeout\\_pcc\\_%'" );

function exigir( cond, msg ) {
	if ( ! cond ) {
		throw new Error( msg );
	}
}
async function esperarQue( fn, msg, ms = 20000 ) {
	const fin = Date.now() + ms;
	let ultimo;
	while ( Date.now() < fin ) {
		try {
			ultimo = await fn();
			if ( ultimo ) {
				return ultimo;
			}
		} catch ( e ) {
			ultimo = e.message;
		}
		await dormir( 500 );
	}
	throw new Error( `${ msg } (último: ${ ultimo })` );
}
async function control( ruta, datos ) {
	const r = await fetch( CONTROL + ruta, datos ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify( datos ) } : {} );
	return r.json();
}
function firmar( secreto, id, ts, cuerpo ) {
	const llave = Buffer.from( secreto.replace( /^whsec_/, '' ), 'base64' );
	return 'v1,' + crypto.createHmac( 'sha256', llave ).update( `${ id }.${ ts }.${ cuerpo }` ).digest( 'base64' );
}
async function aviso( enc, cuerpo ) {
	const r = await fetch( URL_WP + '/wp-json/paga-con-codi/v1/aviso', { method: 'POST', headers: { 'content-type': 'application/json', ...enc }, body: cuerpo } );
	return { status: r.status, json: await r.json().catch( () => null ) };
}

const resultados = new Map();
async function comprobar( num, nombre, fn ) {
	const inicio = Date.now();
	try {
		const ev = await fn();
		resultados.set( num, { nombre, estado: 'pasa', evidencia: ev || '' } );
	} catch ( e ) {
		resultados.set( num, { nombre, estado: 'FALLA', evidencia: String( e.message || e ).split( '\n=====' )[ 0 ].split( '\n' ).filter( ( l ) => ! /^\s+(-|\d+ ×)/.test( l ) || /waiting for locator/.test( l ) ).join( ' ' ).slice( 0, 900 ) } );
	}
	const r = resultados.get( num );
	console.log( `   [${ num }] ${ r.estado } (${ Math.round( ( Date.now() - inicio ) / 1000 ) } s)` );
}

// Todo lo que el sitio devuelve a cualquier navegador queda aquí, para buscar llaves al final.
const RESPUESTAS = [];
const ERRORES_JS = [];
async function navegador( nombre, opciones = {} ) {
	const ctx = await chromium.launchPersistentContext( path.join( TMP, 'perfiles', nombre ), {
		headless: true, executablePath: CHROME, timeout: 30000, viewport: { width: 1280, height: 900 }, ...opciones,
	} );
	ctx.setDefaultTimeout( T );
	ctx.setDefaultNavigationTimeout( 30000 );
	ctx.on( 'response', async ( r ) => {
		if ( ! r.url().startsWith( URL_WP ) || r.status() >= 300 && r.status() < 400 ) {
			return;
		}
		const tipo = r.headers()[ 'content-type' ] || '';
		if ( /html|json|javascript|text/.test( tipo ) ) {
			try {
				RESPUESTAS.push( { url: r.url(), cuerpo: await r.text() } );
			} catch {}
		}
	} );
	ctx.on( 'page', ( p ) => p.on( 'pageerror', ( e ) => ERRORES_JS.push( `${ nombre }: ${ e.message }` ) ) );
	return ctx;
}
const AVISOS_CONSOLA = [];
const RED_ESPERADA = [];
async function pagina( ctx ) {
	const p = await ctx.newPage();
	p.on( 'pageerror', ( e ) => ERRORES_JS.push( e.message ) );
	p.on( 'console', ( m ) => {
		// Los «Failed to load resource» 403/429 son los que el banco provoca a propósito (pasos 3 y 13): se cuentan aparte.
		if ( /^Failed to load resource: the server responded with a status of (403|429)/.test( m.text() ) ) {
			RED_ESPERADA.push( m.text().match( /status of (\d+)/ )[ 1 ] );
		} else if ( [ 'error', 'warning' ].includes( m.type() ) && /paga|codi/i.test( m.text() + JSON.stringify( m.location() ) + p.url() ) ) {
			AVISOS_CONSOLA.push( `${ m.type() }: ${ m.text().slice( 0, 160 ) } @ ${ ( m.location().url || '' ).replace( URL_WP, '' ) } [${ p.url().replace( URL_WP, '' ) }]` );
		}
	} );
	return p;
}
async function entrar( ctx, usuario, clave ) {
	const p = await pagina( ctx );
	await p.goto( URL_WP + '/wp-login.php' );
	await p.fill( '#user_login', usuario );
	await p.fill( '#user_pass', clave );
	await Promise.all( [ p.waitForURL( ( u ) => ! u.pathname.includes( 'wp-login.php' ) ), p.click( '#wp-submit' ) ] );
	return p;
}
const captura = ( p, nombre ) => p.screenshot( { path: path.join( CAPTURAS, nombre + '.png' ), fullPage: true } );

// Config de la pantalla (nonce y botón firmado) leída de la página, como la lee el JS.
async function configPagina( url, cookies = '' ) {
	const html = await ( await fetch( url, { headers: cookies ? { cookie: cookies } : {} } ) ).text();
	RESPUESTAS.push( { url, cuerpo: html } );
	const m = html.match( /data-paga-con-codi="([^"]+)"/ );
	exigir( m, 'la página no trae la pantalla de cobro' );
	return JSON.parse( m[ 1 ].replace( /&quot;/g, '"' ).replace( /&#039;/g, "'" ).replace( /&amp;/g, '&' ) );
}
async function rest( metodo, ruta, { nonce, cuerpo, cookies } = {} ) {
	const h = { accept: 'application/json' };
	if ( nonce ) {
		h[ 'x-wp-nonce' ] = nonce;
	}
	if ( cookies ) {
		h.cookie = cookies;
	}
	if ( cuerpo ) {
		h[ 'content-type' ] = 'application/json';
	}
	const r = await fetch( URL_WP + '/wp-json/paga-con-codi/v1/' + ruta, { method: metodo, headers: h, body: cuerpo ? JSON.stringify( cuerpo ) : undefined } );
	const texto = await r.text();
	RESPUESTAS.push( { url: ruta, cuerpo: texto } );
	let json = null;
	try {
		json = JSON.parse( texto );
	} catch {}
	return { status: r.status, json };
}
async function cobroQrRest( paginaUrl ) {
	const cfg = await configPagina( paginaUrl );
	const r = await rest( 'POST', 'cobros', { nonce: cfg.nonce, cuerpo: { medio: 'qr', boton: cfg.boton } } );
	exigir( r.status === 201, `crear cobro QR por REST: ${ r.status } ${ JSON.stringify( r.json ) }` );
	return r.json.id;
}
const cookiesDe = async ( ctx ) => ( await ctx.cookies( URL_WP ) ).map( ( c ) => `${ c.name }=${ c.value }` ).join( '; ' );

// En la pantalla de cobro (shortcode o pago del pedido): celular, «sí», enviar. Devuelve la respuesta del sitio.
async function pedirPush( p, celular ) {
	await p.fill( 'input[name=celular]', celular );
	await p.check( 'input[name=acepta]' );
	const [ r ] = await Promise.all( [
		p.waitForResponse( ( x ) => x.url().endsWith( '/paga-con-codi/v1/cobros' ) && x.request().method() === 'POST' ),
		p.click( '.paga-con-codi__enviar' ),
	] );
	return { status: r.status(), json: await r.json().catch( () => null ) };
}

// ───────── preparación ─────────
const CLAVE_ADMIN = crypto.randomBytes( 12 ).toString( 'hex' );
const CLAVE_FAMILIA = crypto.randomBytes( 12 ).toString( 'hex' );
const VERSIONES = {};
let ALTA;
const PAG = {};

async function preparar() {
	console.log( '== Preparando WordPress' );
	wp( 'core', 'install', `--url=${ URL_WP }`, '--title=Colegio Ejemplo (ficticio)', '--admin_user=admin',
		`--admin_password=${ CLAVE_ADMIN }`, '--admin_email=admin@colegio.example', '--skip-email' );
	wp( 'rewrite', 'structure', '/%postname%/' );
	wp( 'user', 'create', 'familia', 'familia@colegio.example', '--role=subscriber', `--user_pass=${ CLAVE_FAMILIA }` );
	wp( 'user', 'create', 'secretaria', 'secretaria@colegio.example', '--role=editor', `--user_pass=${ CLAVE_FAMILIA }` );
	// El banco: deja llegar al backend «backend» (IP privada de Docker) y confía en la CA de prueba.
	dc( [ 'exec', '-T', 'cli', 'mkdir', '-p', 'wp-content/mu-plugins' ] );
	dc( [ 'cp', path.join( AQUI, 'mu-plugin', 'pcc-banco.php' ), 'cli:/var/www/html/wp-content/mu-plugins/pcc-banco.php' ] );
	console.log( '== WooCommerce (de WordPress.org)' );
	wp( 'plugin', 'install', 'woocommerce', '--activate' );
	for ( const [ k, v ] of [ [ 'woocommerce_currency', 'MXN' ], [ 'woocommerce_coming_soon', 'no' ], [ 'woocommerce_default_country', 'MX:DF' ],
		[ 'woocommerce_allowed_countries', 'specific' ] ] ) {
		wp( 'option', 'update', k, v );
	}
	wp( 'option', 'update', 'woocommerce_specific_allowed_countries', '["MX"]', '--format=json' );
	PAG.producto = wp( 'wc', 'product', 'create', '--name=Inscripción de prueba', '--type=simple', '--regular_price=1.00', '--virtual=true', '--user=admin', '--porcelain' );
	PAG.checkoutBloques = wp( 'option', 'get', 'woocommerce_checkout_page_id' );
	PAG.checkoutClasico = wp( 'post', 'create', '--post_type=page', '--post_status=publish', '--post_title=Pago clásico', '--post_name=pago-clasico', '--post_content=[woocommerce_checkout]', '--porcelain' );
	PAG.shortcode = wp( 'post', 'create', '--post_type=page', '--post_status=publish', '--post_title=Pago de prueba', '--post_name=pago-de-prueba',
		'--post_content=[paga_con_codi monto="1" concepto="Inscripción de prueba"]', '--porcelain' );
	PAG.urlShortcode = URL_WP + '/pago-de-prueba/';
	ALTA = await control( '/_banco/alta' );
	VERSIONES.wordpress = wp( 'core', 'version' );
	VERSIONES.woocommerce = wp( 'plugin', 'list', '--name=woocommerce', '--field=version' );
	VERSIONES.php_apache = dc( [ 'exec', '-T', 'wordpress', 'php', '-r', 'echo PHP_VERSION;' ] ).out;
	VERSIONES.php_cli = dc( [ 'exec', '-T', 'cli', 'php', '-r', 'echo PHP_VERSION;' ] ).out;
	VERSIONES.mariadb = sql( 'SELECT VERSION()' );
	VERSIONES.apache = dc( [ 'exec', '-T', 'wordpress', 'apache2', '-v' ] ).out.split( '\n' )[ 0 ];
	VERSIONES.wpcli = wp( 'cli', 'version' );
	VERSIONES.chrome = CHROME ? spawnSync( CHROME, [ '--version' ], { encoding: 'utf8' } ).stdout.trim() : 'Chromium de Playwright';
	VERSIONES.licencia_woocommerce = dc( [ 'exec', '-T', 'cli', 'sh', '-c', 'head -c 600 wp-content/plugins/woocommerce/license.txt | tr -s "\n " " " | cut -c1-200' ] ).out;
	VERSIONES.tema = wp( 'theme', 'list', '--status=active', '--field=name' ) + ' ' + wp( 'theme', 'list', '--status=active', '--field=version' );
	// El log arranca limpio después de instalar WooCommerce: lo que quede es del recorrido con el plugin.
	VERSIONES.log_woocommerce_instalar = dc( [ 'exec', '-T', 'cli', 'sh', '-c', 'cat wp-content/debug.log 2>/dev/null | grep -c "^\\[" || true' ] ).out;
	dc( [ 'exec', '-T', 'cli', 'sh', '-c', 'cp wp-content/debug.log /tmp/debug-antes-del-plugin.log 2>/dev/null; : > wp-content/debug.log' ], { permitirFalla: true } );
}

// ───────── comprobaciones ─────────
let INSTALACION = null;
function instalarZip() {
	dc( [ 'cp', ZIP, 'cli:/tmp/paga-con-codi.zip' ] );
	INSTALACION = wpR( 'plugin', 'install', '/tmp/paga-con-codi.zip', '--activate' );
}

function esquema() {
	const columnas = ( t ) => sql( `SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='wp' AND TABLE_NAME='${ t }'` );
	const indices = ( t ) => sql( `SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA='wp' AND TABLE_NAME='${ t }' GROUP BY INDEX_NAME ORDER BY INDEX_NAME` ).replace( /\t/g, '(' ).replace( /\n/g, ') ' ) + ')';
	return {
		tablas: sql( "SHOW TABLES LIKE 'wp\\_paga\\_con\\_codi\\_%'" ).split( '\n' ).join( ',' ),
		cobros: columnas( 'wp_paga_con_codi_cobros' ),
		icobros: indices( 'wp_paga_con_codi_cobros' ),
		avisos: columnas( 'wp_paga_con_codi_avisos' ),
		iavisos: indices( 'wp_paga_con_codi_avisos' ),
	};
}

async function main() {
	fs.mkdirSync( path.join( TMP, 'perfiles' ), { recursive: true } );
	await preparar();
	console.log( '== Comprobaciones' );

	// 1 (la mitad: el log se revisa al final del recorrido)
	instalarZip();

	await comprobar( 2, 'Tablas en MariaDB (columnas, índices; activar dos veces no duplica)', async () => {
		const a = esquema();
		exigir( a.tablas === 'wp_paga_con_codi_avisos,wp_paga_con_codi_cobros', 'tablas: ' + a.tablas );
		exigir( a.cobros === 'id,pedido,pedido_wc,centavos,concepto,medio,estado,celular,clave_rastreo,creado,actualizado', 'columnas cobros: ' + a.cobros );
		exigir( a.icobros === 'estado_creado(estado,creado) pedido_wc(pedido_wc) PRIMARY(id)', 'índices cobros: ' + a.icobros );
		exigir( a.avisos === 'aviso_id,recibido' && a.iavisos === 'PRIMARY(aviso_id)', 'avisos: ' + a.avisos + ' ' + a.iavisos );
		wp( 'plugin', 'deactivate', 'paga-con-codi' );
		wp( 'plugin', 'activate', 'paga-con-codi' );
		wp( 'option', 'update', 'paga_con_codi_bd', '0' ); // fuerza instalar() otra vez por el camino de «actualizar»
		wp( 'eval', 'echo 1;' );
		exigir( wp( 'option', 'get', 'paga_con_codi_bd' ) === '1', 'la versión de la base no se volvió a poner' );
		const b = esquema();
		exigir( JSON.stringify( a ) === JSON.stringify( b ), 'cambió el esquema: ' + JSON.stringify( b ) );
		const cotejo = sql( "SELECT TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_NAME='wp_paga_con_codi_cobros'" );
		return `cobros: ${ a.cobros}; índices ${ a.icobros }; avisos: ${ a.avisos }, ${ a.iavisos }; cotejo ${ cotejo }; igual tras desactivar+activar y tras forzar dbDelta`;
	} );

	const admin = await navegador( 'admin' );
	const familia = await navegador( 'familia' );
	const anon = await navegador( 'anonimo' );
	const pa = await entrar( admin, 'admin', CLAVE_ADMIN );
	const pf = await entrar( familia, 'familia', CLAVE_FAMILIA );
	const editora = await navegador( 'editora' );
	const pe = await entrar( editora, 'secretaria', CLAVE_FAMILIA );

	await comprobar( 3, 'Ajustes por la pantalla real (options.php, nonce), «guardada», sin llaves en el HTML; sin manage_options → 403', async () => {
		await pa.goto( URL_WP + '/wp-admin/options-general.php?page=paga-con-codi' );
		exigir( await pa.locator( 'form[action="options.php"] input[name="_wpnonce"]' ).count() === 1, 'el formulario no trae _wpnonce' );
		await pa.fill( '#pcc-url_api', 'https://backend' );
		await pa.fill( '#pcc-sitio_id', ALTA.sitio );
		await pa.fill( '#pcc-llave_sitio', ALTA.llave );
		await pa.fill( '#pcc-secreto_aviso', ALTA.avisoSecreto );
		await pa.fill( '#pcc-beneficiario', 'Colegio Ejemplo (ficticio)' );
		await pa.fill( '#pcc-url_privacidad', URL_WP + '/privacy-policy/' );
		await Promise.all( [ pa.waitForURL( /settings-updated=true/ ), pa.click( '#submit' ) ] );
		let html = await pa.content();
		exigir( /Settings saved|Ajustes guardados/.test( html ), 'no dice que se guardó' );
		exigir( ( html.match( /<strong>guardada<\/strong>/g ) || [] ).length === 2, 'no dice «guardada» en las dos llaves' );
		const o = JSON.parse( wp( 'option', 'get', 'paga_con_codi_ajustes', '--format=json' ) );
		exigir( o.llave_sitio === ALTA.llave && o.secreto_aviso === ALTA.avisoSecreto && o.url_api === 'https://backend' && o.sitio_id === ALTA.sitio, 'no quedaron guardadas: ' + Object.keys( o ) );
		await captura( pa, '03-ajustes-guardados' );
		// Guardar otra vez con las llaves vacías: se conservan.
		await pa.fill( '#pcc-beneficiario', 'Colegio Ejemplo (ficticio)' );
		await Promise.all( [ pa.waitForURL( /settings-updated=true/ ), pa.click( '#submit' ) ] );
		html = await pa.content();
		const o2 = JSON.parse( wp( 'option', 'get', 'paga_con_codi_ajustes', '--format=json' ) );
		exigir( o2.llave_sitio === ALTA.llave && o2.secreto_aviso === ALTA.avisoSecreto, 'guardar con llaves vacías las borró' );
		for ( const s of [ ALTA.llave, ALTA.avisoSecreto, ALTA.avisoSecreto.slice( 6 ) ] ) {
			exigir( ! html.includes( s ), 'una llave sale en el HTML de Ajustes' );
		}
		// Usuarios sin manage_options: una editora (entra a wp-admin) y una familia suscriptora.
		const sinPermiso = {};
		for ( const [ quien, ctx, pg ] of [ [ 'editora', editora, pe ], [ 'suscriptora', familia, pf ] ] ) {
			const r1 = await pg.goto( URL_WP + '/wp-admin/options-general.php?page=paga-con-codi' );
			await pg.goto( URL_WP + '/wp-admin/' );
			const nonceAjeno = await pg.evaluate( () => ( document.querySelector( '#_wpnonce' ) || {} ).value || 'x' );
			const r2 = await ctx.request.post( URL_WP + '/wp-admin/options.php', { form: { option_page: 'paga_con_codi', action: 'update', _wpnonce: nonceAjeno, 'paga_con_codi_ajustes[url_api]': 'https://malo.example' }, maxRedirects: 0 } );
			sinPermiso[ quien ] = `página ${ r1.status() }, POST options.php ${ r2.status() }${ r2.headers().location ? ' → ' + r2.headers().location.replace( URL_WP, '' ) : '' }`;
		}
		const o3 = JSON.parse( wp( 'option', 'get', 'paga_con_codi_ajustes', '--format=json' ) );
		exigir( /^página 403, POST options.php 403$/.test( sinPermiso.editora ), 'editora: ' + sinPermiso.editora );
		exigir( /^página 403, POST options.php (403|302 → \/my-account\/)$/.test( sinPermiso.suscriptora ), 'suscriptora: ' + sinPermiso.suscriptora );
		exigir( o3.url_api === 'https://backend', 'alguien sin permiso cambió la URL' );
		return `guardado por options.php (settings-updated=true, «Settings saved»), 2×«guardada», llaves en la opción y fuera del HTML; vacías se conservan; editora: ${ sinPermiso.editora }; suscriptora: ${ sinPermiso.suscriptora } (WooCommerce saca de wp-admin a quien no edita); opción sin cambio · capturas/03-ajustes-guardados.png`;
	} );

	let cobroPush = null;
	let pPush = null;
	await comprobar( 4, 'Shortcode: quién cobra, cuánto y concepto; sin el «sí» no sale nada; con él sale el push y espera; QR dibujado', async () => {
		reiniciarLimites();
		const posts = [];
		pPush = await pagina( anon );
		pPush.on( 'request', ( r ) => r.url().includes( '/paga-con-codi/v1/cobros' ) && r.method() === 'POST' && posts.push( r.url() ) );
		await pPush.goto( PAG.urlShortcode );
		const det = await pPush.locator( '.paga-con-codi__detalle' ).innerText();
		exigir( det.includes( 'Colegio Ejemplo (ficticio)' ) && det.includes( '$1.00 MXN' ) && det.includes( 'Inscripción de prueba' ), 'detalle: ' + det );
		const pey0 = Object.keys( await control( '/_banco/pey' ) ).length;
		await pPush.fill( 'input[name=celular]', '5555000004' );
		await pPush.click( '.paga-con-codi__enviar' );
		await dormir( 1500 );
		const msg = await pPush.locator( '.paga-con-codi__estado' ).innerText();
		exigir( msg.includes( 'Marca la casilla' ), 'sin casilla dijo: ' + msg );
		exigir( posts.length === 0 && Object.keys( await control( '/_banco/pey' ) ).length === pey0, 'sin el «sí» salió una solicitud' );
		await captura( pPush, '04-sin-casilla' );
		const r = await pedirPush( pPush, '5555000004' );
		exigir( r.status === 201 && r.json.medio === 'push', 'push: ' + JSON.stringify( r ) );
		cobroPush = r.json.id;
		const pey = Object.values( await control( '/_banco/pey' ) ).filter( ( c ) => c.celular === '5555000004' );
		exigir( pey.length === 1 && pey[ 0 ].monto === 1 && pey[ 0 ].concepto === 'Inscripción de prueba', 'pey falso: ' + JSON.stringify( pey ) );
		const consulta = await pPush.waitForRequest( ( x ) => x.url().includes( '/cobros/' + cobroPush ), { timeout: 12000 } );
		const espera = await pPush.locator( '.paga-con-codi__estado' ).innerText();
		exigir( espera.includes( 'Abre la app de tu banco' ) && espera.includes( '04' ), 'pantalla: ' + espera );
		exigir( await pPush.locator( '.paga-con-codi__form' ).isHidden(), 'el formulario sigue visible' );
		await captura( pPush, '04-push-esperando' );
		// QR
		const pq = await pagina( anon );
		await pq.goto( PAG.urlShortcode );
		await pq.click( '.paga-con-codi__ver-qr' );
		await pq.locator( '.paga-con-codi__qr svg' ).waitFor( { state: 'visible' } );
		const celdas = await pq.locator( '.paga-con-codi__qr svg path, .paga-con-codi__qr svg rect' ).count();
		const caja = await pq.locator( '.paga-con-codi__qr svg' ).boundingBox();
		exigir( caja.width > 100, 'QR muy chico: ' + JSON.stringify( caja ) );
		await captura( pq, '04-qr' );
		await pq.close();
		// El shortcode también sin WooCommerce activo.
		wp( 'plugin', 'deactivate', 'woocommerce' );
		let sinWc;
		try {
			reiniciarLimites();
			sinWc = await cobroQrRest( PAG.urlShortcode );
		} finally {
			wp( 'plugin', 'activate', 'woocommerce' );
		}
		return `sin WooCommerce: cobro QR ${ sinWc } creado (201); detalle «${ det.replace( /\n/g, ' · ' ) }»; sin casilla: «${ msg }», 0 POST, pey falso sin cambio; con casilla: 201, pey falso recibió push a 5555000004 por 1 MXN; la pantalla dice «${ espera.slice( 0, 60 ) }…» y consulta ${ consulta.url().split( '/v1/' )[ 1 ] }; QR SVG ${ Math.round( caja.width ) }px (${ celdas } trazos) · capturas/04-*.png`;
	} );

	await comprobar( 5, 'Cambiar el monto en el navegador (DOM o petición) no cambia lo que se cobra', async () => {
		reiniciarLimites();
		const p = await pagina( anon );
		await p.goto( PAG.urlShortcode );
		// a) DOM: cambia el monto que se ve y el atributo de la pantalla después de cargar.
		await p.evaluate( () => {
			document.querySelectorAll( '.paga-con-codi__detalle strong' )[ 1 ].textContent = '$0.01 MXN';
		} );
		// b) Petición: se agregan monto/centavos/concepto al cuerpo.
		await p.route( '**/paga-con-codi/v1/cobros', async ( ruta ) => {
			const d = JSON.parse( ruta.request().postData() );
			await ruta.continue( { postData: JSON.stringify( { ...d, monto: 0.01, centavos: 1, concepto: 'Otro concepto', pedido_wc: 0 } ) } );
		} );
		const [ r1 ] = await Promise.all( [ p.waitForResponse( ( x ) => x.url().endsWith( '/v1/cobros' ) ), p.click( '.paga-con-codi__ver-qr' ) ] );
		const j1 = await r1.json();
		exigir( r1.status() === 201, 'cuerpo alterado: ' + r1.status() );
		const pey1 = ( await control( '/_banco/pey' ) );
		const c1 = Object.values( pey1 ).at( -1 );
		exigir( c1.monto === 1 && c1.concepto === 'Inscripción de prueba', 'se cobró otra cosa: ' + JSON.stringify( c1 ) );
		exigir( sql( `SELECT centavos FROM wp_paga_con_codi_cobros WHERE id='${ j1.id }'` ) === '100', 'el sitio guardó otro monto' );
		// c) Token del botón con otro monto (misma firma).
		const cfg = await configPagina( PAG.urlShortcode );
		const [ datos, sello ] = cfg.boton.split( '.' );
		const d = JSON.parse( Buffer.from( datos, 'base64url' ).toString() );
		const falso = Buffer.from( JSON.stringify( { ...d, m: 1 } ) ).toString( 'base64url' ) + '.' + sello;
		const n0 = Object.keys( pey1 ).length;
		const r2 = await rest( 'POST', 'cobros', { nonce: cfg.nonce, cuerpo: { medio: 'qr', boton: falso } } );
		exigir( r2.status === 400 && Object.keys( await control( '/_banco/pey' ) ).length === n0, `token alterado: ${ r2.status } ${ JSON.stringify( r2.json ) }` );
		await p.close();
		return `DOM con «$0.01» + cuerpo con monto 0.01/centavos 1/otro concepto → 201 y pey falso cobró 1 MXN «${ c1.concepto }» (sitio: 100 centavos); token con m=1 y la firma original → ${ r2.status } «${ r2.json.message }», nada a pey`;
	} );

	await comprobar( 6, '«Pagar» en pey falso → backend → /aviso por Apache → la pantalla cambia sola; repetido no hace nada; firma mala, viejo u otro monto no marcan pagado', async () => {
		exigir( cobroPush, 'no hay cobro push del paso 4' );
		const pago = await control( '/_banco/pagar', { cobro: cobroPush } );
		exigir( pago.webhook.status === 200 && pago.webhook.respuesta.ok, 'webhook al backend: ' + JSON.stringify( pago ) );
		const avisos = ( await control( '/_banco/avisos' ) ).filter( ( a ) => a.cobro === cobroPush );
		exigir( avisos.length === 1 && avisos[ 0 ].status === 200 && avisos[ 0 ].url.startsWith( 'http://wordpress/' ), 'aviso al sitio: ' + JSON.stringify( avisos ) );
		await pPush.locator( '.paga-con-codi__estado', { hasText: 'Pago recibido' } ).waitFor( { timeout: 15000 } );
		await captura( pPush, '06-pagado' );
		exigir( estadoCobro( cobroPush ) === 'PAGADO', 'BD: ' + estadoCobro( cobroPush ) );
		const rastreo = sql( `SELECT clave_rastreo FROM wp_paga_con_codi_cobros WHERE id='${ cobroPush }'` );
		// Repetir el MISMO aviso (mismos encabezados y cuerpo) y el mismo webhook de pey.
		const rep = await aviso( avisos[ 0 ].encabezados, avisos[ 0 ].cuerpo );
		exigir( rep.status === 200 && rep.json.repetido === true, 'aviso repetido: ' + JSON.stringify( rep ) );
		const rep2 = await control( '/_banco/repetir', { cobro: cobroPush } );
		exigir( rep2.webhook.respuesta.repetido === true, 'webhook repetido: ' + JSON.stringify( rep2 ) );
		exigir( ( await control( '/_banco/avisos' ) ).filter( ( a ) => a.cobro === cobroPush ).length === 1, 'el backend volvió a avisar' );
		// Avisos malos sobre un cobro pendiente.
		reiniciarLimites();
		const id = await cobroQrRest( PAG.urlShortcode );
		const pedido = sql( `SELECT pedido FROM wp_paga_con_codi_cobros WHERE id='${ id }'` );
		const cuerpo = ( monto ) => JSON.stringify( { type: 'cobro.pagado', cobro: { id, pedido, monto, estado: 'PAGADO', concepto: 'Inscripción de prueba' } } );
		const ahora = Math.floor( Date.now() / 1000 );
		const malo = await aviso( { 'webhook-id': 'aviso_m1', 'webhook-timestamp': String( ahora ), 'webhook-signature': firmar( 'whsec_' + Buffer.from( 'otro-secreto-de-prueba-123' ).toString( 'base64' ), 'aviso_m1', ahora, cuerpo( 1 ) ) }, cuerpo( 1 ) );
		const e1 = estadoCobro( id );
		const viejo = await aviso( { 'webhook-id': 'aviso_m2', 'webhook-timestamp': String( ahora - 600 ), 'webhook-signature': firmar( ALTA.avisoSecreto, 'aviso_m2', ahora - 600, cuerpo( 1 ) ) }, cuerpo( 1 ) );
		const e2 = estadoCobro( id );
		const sinFirma = await aviso( {}, cuerpo( 1 ) );
		const otro = await aviso( { 'webhook-id': 'aviso_m3', 'webhook-timestamp': String( ahora ), 'webhook-signature': firmar( ALTA.avisoSecreto, 'aviso_m3', ahora, cuerpo( 2 ) ) }, cuerpo( 2 ) );
		const e3 = estadoCobro( id );
		exigir( malo.status === 401 && e1 === 'PENDIENTE', `firma mala: ${ malo.status } → ${ e1 }` );
		exigir( viejo.status === 401 && e2 === 'PENDIENTE', `viejo: ${ viejo.status } → ${ e2 }` );
		exigir( sinFirma.status === 401, 'sin encabezados: ' + sinFirma.status );
		exigir( otro.status === 200 && e3 === 'REVISAR', `otro monto: ${ otro.status } ${ JSON.stringify( otro.json ) } → ${ e3 }` );
		// Con enlaces simples (lo que trae un WordPress recién instalado): la pantalla usa ?rest_route= y, si el aviso
		// no llega, la consulta de respaldo del navegador concilia sola.
		wp( 'rewrite', 'structure', '' );
		let simples;
		try {
			reiniciarLimites();
			const ps = await pagina( anon );
			const urls = [];
			ps.on( 'request', ( x ) => x.url().includes( 'paga-con-codi/v1' ) && urls.push( x.url() ) );
			await ps.goto( `${ URL_WP }/?page_id=${ PAG.shortcode }` );
			const [ rq ] = await Promise.all( [ ps.waitForResponse( ( x ) => /paga-con-codi\/v1\/cobros$/.test( decodeURIComponent( x.url() ) ) ), ps.click( '.paga-con-codi__ver-qr' ) ] );
			exigir( rq.status() === 201, 'QR con enlaces simples: ' + rq.status() );
			const idS = ( await rq.json() ).id;
			const pg = await control( '/_banco/pagar', { cobro: idS } );
			const av = ( await control( '/_banco/avisos' ) ).filter( ( a ) => a.cobro === idS )[ 0 ];
			await ps.locator( '.paga-con-codi__estado', { hasText: 'Pago recibido' } ).waitFor( { timeout: 20000 } );
			exigir( estadoCobro( idS ) === 'PAGADO', 'enlaces simples: ' + estadoCobro( idS ) );
			simples = `enlaces simples: la pantalla pidió ${ decodeURIComponent( urls[ 0 ].replace( URL_WP, '' ) ) }; aviso del backend a /wp-json/… → ${ av.status }; la pantalla llegó a «¡Pago recibido!» y la BD a PAGADO`;
			await ps.close();
		} finally {
			wp( 'rewrite', 'structure', '/%postname%/' );
		}
		return `${ simples }; backend→http://wordpress/wp-json/…/aviso (Apache) 200; pantalla «¡Pago recibido!» sola; BD PAGADO, rastreo ${ rastreo }; mismo aviso otra vez → 200 {repetido:true}; mismo webhook de pey → backend {repetido:true} sin otro aviso; firma mala 401 «${ malo.json.error }», 10 min de viejo 401 «${ viejo.json.error }», sin encabezados 401, monto 2 → 200 y queda REVISAR · capturas/06-pagado.png`;
	} );

	await comprobar( 7, 'REST sin nonce o con nonce de otro usuario → 403; la llave del sitio no sale en HTML, JS ni REST (se termina de revisar al final)', async () => {
		reiniciarLimites();
		const cfgAnon = await configPagina( PAG.urlShortcode );
		const ckF = await cookiesDe( familia );
		const cfgFam = await configPagina( PAG.urlShortcode, ckF );
		exigir( cfgFam.nonce !== cfgAnon.nonce, 'el nonce de la familia y el anónimo son iguales' );
		const casos = {
			'POST sin nonce': await rest( 'POST', 'cobros', { cuerpo: { medio: 'qr', boton: cfgAnon.boton } } ),
			'GET sin nonce': await rest( 'GET', 'cobros/' + cobroPush ),
			'POST nonce de «familia» sin su sesión': await rest( 'POST', 'cobros', { nonce: cfgFam.nonce, cuerpo: { medio: 'qr', boton: cfgAnon.boton } } ),
			'GET nonce de «familia» sin su sesión': await rest( 'GET', 'cobros/' + cobroPush, { nonce: cfgFam.nonce } ),
			'POST sesión de «familia» con nonce anónimo': await rest( 'POST', 'cobros', { nonce: cfgAnon.nonce, cookies: ckF, cuerpo: { medio: 'qr', boton: cfgAnon.boton } } ),
			'POST nonce inventado': await rest( 'POST', 'cobros', { nonce: 'abcdef1234', cuerpo: { medio: 'qr', boton: cfgAnon.boton } } ),
		};
		const malos = Object.entries( casos ).filter( ( [ , r ] ) => r.status !== 403 );
		exigir( ! malos.length, 'no dieron 403: ' + malos.map( ( [ k, r ] ) => `${ k } → ${ r.status }` ).join( '; ' ) );
		const bien = await rest( 'POST', 'cobros', { nonce: cfgFam.nonce, cookies: ckF, cuerpo: { medio: 'qr', boton: cfgFam.boton } } );
		exigir( bien.status === 201, 'familia con su nonce y su sesión: ' + bien.status );
		return Object.entries( casos ).map( ( [ k, r ] ) => `${ k } → ${ r.status } ${ r.json && r.json.code }` ).join( '; ' ) + `; control: familia con su nonce y su sesión → 201`;
	} );

	// ───── WooCommerce ─────
	const tienda = await navegador( 'tienda' );
	wp( 'wc', 'payment_gateway', 'update', 'paga_con_codi', '--enabled=true', '--user=admin' );

	async function llenarClasico( p, celular ) {
		await p.fill( '#billing_first_name', 'Familia' );
		await p.fill( '#billing_last_name', 'De Prueba' );
		await p.fill( '#billing_address_1', 'Calle Ficticia 1' );
		await p.fill( '#billing_city', 'León' );
		await p.evaluate( () => window.jQuery( '#billing_state' ).val( 'GT' ).trigger( 'change' ) );
		await p.fill( '#billing_postcode', '37000' );
		await p.fill( '#billing_phone', celular );
		await p.fill( '#billing_email', 'familia.prueba@colegio.example' );
	}
	async function pedidoClasico( celular ) {
		await tienda.clearCookies(); // carrito vacío: un pedido de un solo producto de $1.00
		const p = await pagina( tienda );
		await p.goto( URL_WP + '/?add-to-cart=' + PAG.producto );
		await p.goto( URL_WP + '/pago-clasico/' );
		await p.locator( '#payment_method_paga_con_codi' ).waitFor( { state: 'attached' } );
		await llenarClasico( p, celular );
		await p.locator( '#payment_method_paga_con_codi' ).check( { force: true } );
		await Promise.all( [ p.waitForURL( /order-pay/, { timeout: 30000 } ), p.click( '#place_order' ) ] );
		await p.locator( '.paga-con-codi' ).waitFor();
		return { p, pedido: p.url().match( /order-pay\/(\d+)/ )[ 1 ] };
	}
	async function pedidoBloques( celular ) {
		await tienda.clearCookies(); // carrito vacío: un pedido de un solo producto de $1.00
		const p = await pagina( tienda );
		await p.goto( URL_WP + '/?add-to-cart=' + PAG.producto );
		await p.goto( URL_WP + '/checkout/' );
		await p.locator( '#radio-control-wc-payment-method-options-paga_con_codi' ).waitFor( { state: 'attached' } );
		await p.fill( '#email', 'familia.prueba@colegio.example' );
		// La segunda vez WooCommerce ya trae la dirección de la sesión y la muestra como tarjeta: se deja así.
		if ( await p.locator( '#billing-first_name' ).isVisible() ) {
			await p.fill( '#billing-first_name', 'Familia' );
			await p.fill( '#billing-last_name', 'De Prueba' );
			await p.fill( '#billing-address_1', 'Calle Ficticia 1' );
			await p.fill( '#billing-city', 'León' );
			await p.selectOption( '#billing-state', 'GT' );
			await p.fill( '#billing-postcode', '37000' );
			await p.fill( '#billing-phone', celular );
		}
		await p.locator( '#radio-control-wc-payment-method-options-paga_con_codi' ).check( { force: true } );
		await dormir( 800 );
		await Promise.all( [ p.waitForURL( /order-pay/, { timeout: 30000 } ), p.click( '.wc-block-components-checkout-place-order-button' ) ] );
		await p.locator( '.paga-con-codi' ).waitFor();
		return { p, pedido: p.url().match( /order-pay\/(\d+)/ )[ 1 ] };
	}
	// Recorrido de punta a punta (lo usan 8, 9 y 10).
	async function recorridoWC( tipo, prefijo, celulares ) {
		reiniciarLimites();
		const hacer = tipo === 'bloques' ? pedidoBloques : pedidoClasico;
		const ev = [];
		// a) pedido de $1.00 → pendiente; push; «pagar» → pasa solo.
		const a = await hacer( celulares[ 0 ] );
		const e0 = estadoPedido( a.pedido );
		exigir( e0 === 'pending', 'pedido nuevo: ' + e0 );
		const total = php( `echo wc_get_order( ${ a.pedido } )->get_total();` );
		exigir( total === '1.00', 'total: ' + total );
		await captura( a.p, `${ prefijo }-pagar-pedido` );
		const r = await pedirPush( a.p, celulares[ 0 ] );
		exigir( r.status === 201, 'push del pedido: ' + JSON.stringify( r ) );
		const meta = php( `echo wc_get_order( ${ a.pedido } )->get_meta( '_paga_con_codi_cobro' );` );
		exigir( meta === r.json.id, 'meta del pedido: ' + meta );
		const pay = await control( '/_banco/pagar', { cobro: r.json.id } );
		exigir( pay.webhook.status === 200, 'pagar: ' + JSON.stringify( pay ) );
		await a.p.waitForURL( /order-received/, { timeout: 20000 } );
		const e1 = estadoPedido( a.pedido );
		exigir( [ 'processing', 'completed' ].includes( e1 ), 'tras pagar: ' + e1 );
		const tx = php( `echo wc_get_order( ${ a.pedido } )->get_transaction_id();` );
		await captura( a.p, `${ prefijo }-pedido-recibido` );
		ev.push( `#${ a.pedido } $${ total } pending → push 201 → pagado → ${ e1 } (transacción ${ tx }), la pantalla llevó a «pedido recibido»` );
		await a.p.close();
		// b) total cambiado después de pedir el cobro → en espera.
		const b = await hacer( celulares[ 1 ] );
		const rb = await pedirPush( b.p, celulares[ 1 ] );
		exigir( rb.status === 201, 'push b: ' + rb.status );
		php( `$o = wc_get_order( ${ b.pedido } ); $o->set_total( '2.00' ); $o->save();` );
		await control( '/_banco/pagar', { cobro: rb.json.id } );
		await esperarQue( () => estadoPedido( b.pedido ) === 'on-hold', 'el pedido con total cambiado no quedó en espera' );
		const nota = php( `foreach ( wc_get_order_notes( array( 'order_id' => ${ b.pedido } ) ) as $n ) { if ( false !== strpos( $n->content, 'no coincide' ) ) { echo $n->content; break; } }` );
		exigir( nota, 'el pedido en espera no trae la nota del plugin' );
		ev.push( `#${ b.pedido } total cambiado a 2.00 → on-hold («${ nota.slice( 0, 60 ) }…»)` );
		await b.p.close();
		return ev.join( '; ' );
	}

	await comprobar( 8, 'WooCommerce clásico: aparece en MXN, $1.00 pendiente, al pagar pasa solo, total cambiado → en espera; en USD no aparece', async () => {
		wp( 'option', 'update', 'woocommerce_checkout_page_id', PAG.checkoutClasico );
		exigir( wp( 'option', 'get', 'woocommerce_custom_orders_table_enabled' ) === 'yes', 'HPOS no está encendido' );
		const ev = await recorridoWC( 'clasico', '08', [ '5555000081', '5555000082' ] );
		wp( 'option', 'update', 'woocommerce_currency', 'USD' );
		const p = await pagina( tienda );
		await p.goto( URL_WP + '/?add-to-cart=' + PAG.producto );
		await p.goto( URL_WP + '/pago-clasico/' );
		await p.locator( '#place_order, .woocommerce-notice, .woocommerce-info' ).first().waitFor( { state: 'attached' } );
		const n = await p.locator( '#payment_method_paga_con_codi' ).count();
		await captura( p, '08-usd-sin-pasarela' );
		await p.close();
		wp( 'option', 'update', 'woocommerce_currency', 'MXN' );
		exigir( n === 0, 'en USD la pasarela aparece' );
		return ev + '; USD: la pasarela no aparece · capturas/08-*.png';
	} );

	await comprobar( 9, 'WooCommerce checkout de bloques: lo mismo que el 8 de punta a punta', async () => {
		wp( 'option', 'update', 'woocommerce_checkout_page_id', PAG.checkoutBloques );
		exigir( wp( 'post', 'get', PAG.checkoutBloques, '--field=post_content' ).includes( 'wp:woocommerce/checkout' ), 'la página no es de bloques' );
		const ev = await recorridoWC( 'bloques', '09', [ '5555000091', '5555000092' ] );
		wp( 'option', 'update', 'woocommerce_currency', 'USD' );
		const p = await pagina( tienda );
		await p.goto( URL_WP + '/?add-to-cart=' + PAG.producto );
		await p.goto( URL_WP + '/checkout/' );
		await p.locator( '.wc-block-checkout__payment-method, .wc-block-components-checkout-place-order-button' ).first().waitFor();
		await dormir( 1500 );
		const n = await p.locator( '#radio-control-wc-payment-method-options-paga_con_codi' ).count();
		const textoPago = await p.locator( '.wc-block-checkout__payment-method' ).innerText().catch( () => '' );
		await captura( p, '09-usd-sin-pasarela' );
		await p.close();
		wp( 'option', 'update', 'woocommerce_currency', 'MXN' );
		exigir( n === 0, 'en USD la pasarela aparece en el checkout de bloques' );
		return ev + `; USD: la pasarela no aparece («${ textoPago.replace( /\n/g, ' ' ).slice( 0, 80 ) }») · capturas/09-*.png`;
	} );

	await comprobar( 10, 'HPOS encendido: el 8 pasa, el plugin declara compatibilidad (y también con almacenamiento en posts)', async () => {
		const compat = JSON.parse( php( "echo wp_json_encode( array( 'hpos' => wc_get_container()->get( Automattic\\WooCommerce\\Internal\\Features\\FeaturesController::class )->get_compatible_plugins_for_feature( 'custom_order_tables', true ), 'bloques' => wc_get_container()->get( Automattic\\WooCommerce\\Internal\\Features\\FeaturesController::class )->get_compatible_plugins_for_feature( 'cart_checkout_blocks', true ) ) );" ) );
		exigir( compat.hpos.compatible.includes( 'paga-con-codi/paga-con-codi.php' ), 'HPOS: ' + JSON.stringify( compat.hpos ) );
		exigir( compat.bloques.compatible.includes( 'paga-con-codi/paga-con-codi.php' ), 'bloques: ' + JSON.stringify( compat.bloques ) );
		const enHpos = sql( "SELECT COUNT(*) FROM wp_wc_orders WHERE payment_method='paga_con_codi'" );
		exigir( Number( enHpos ) >= 4, 'pedidos de los pasos 8 y 9 en wp_wc_orders: ' + enHpos );
		// Además: con almacenamiento en posts (HPOS apagado) el recorrido clásico también pasa.
		wp( 'wc', 'hpos', 'sync' );
		const apagar = wpR( 'wc', 'hpos', 'disable' );
		exigir( wp( 'option', 'get', 'woocommerce_custom_orders_table_enabled' ) === 'no', 'no se pudo apagar HPOS: ' + apagar.out + apagar.err );
		wp( 'option', 'update', 'woocommerce_checkout_page_id', PAG.checkoutClasico );
		let ev;
		try {
			ev = await recorridoWC( 'clasico', '10', [ '5555000101', '5555000102' ] );
		} finally {
			wp( 'wc', 'hpos', 'sync' );
			wpR( 'wc', 'hpos', 'enable' );
			wp( 'option', 'update', 'woocommerce_checkout_page_id', PAG.checkoutBloques );
		}
		exigir( wp( 'option', 'get', 'woocommerce_custom_orders_table_enabled' ) === 'yes', 'no se volvió a encender HPOS' );
		return `HPOS encendido en 8 y 9 (${ enHpos } pedidos en wp_wc_orders); FeaturesController: compatible con custom_order_tables y cart_checkout_blocks; con HPOS apagado (posts): ${ ev }`;
	} );

	await comprobar( 11, 'El bloque aparece en el editor y la página guardada muestra el botón', async () => {
		const p = await pagina( admin );
		await p.goto( URL_WP + '/wp-admin/post-new.php?post_type=page' );
		await p.waitForFunction( () => window.wp && wp.blocks && wp.data && wp.data.select( 'core/editor' ) && wp.blocks.getBlockType( 'paga-con-codi/boton' ), null, { timeout: 30000 } );
		await p.waitForFunction( () => wp.data.select( 'core/editor' ).__unstableIsEditorReady && wp.data.select( 'core/editor' ).__unstableIsEditorReady(), null, { timeout: 30000 } );
		await dormir( 1500 );
		await p.keyboard.press( 'Escape' ); // el modal de «elige un patrón» de las páginas nuevas, si sale
		await p.evaluate( () => {
			wp.data.dispatch( 'core/preferences' ).set( 'core/edit-post', 'welcomeGuide', false );
			wp.data.dispatch( 'core/editor' ).editPost( { title: 'Bloque de prueba', status: 'publish' } );
			wp.data.dispatch( 'core/block-editor' ).insertBlocks( wp.blocks.createBlock( 'paga-con-codi/boton', { monto: '1', concepto: 'Colegiatura de prueba' } ) );
		} );
		await p.waitForFunction( () => wp.data.select( 'core/block-editor' ).getBlocks().some( ( b ) => b.name === 'paga-con-codi/boton' ), null, { timeout: 15000 } );
		await dormir( 1000 );
		const lienzo = p.frameLocator( 'iframe[name="editor-canvas"]' );
		const enIframe = await p.locator( 'iframe[name="editor-canvas"]' ).count();
		const raiz = enIframe ? lienzo : p;
		await raiz.locator( '.paga-con-codi-editor' ).waitFor().catch( async ( e ) => {
			await captura( p, '11-editor-falla' );
			throw e;
		} );
		const etiquetas = await raiz.locator( '.paga-con-codi-editor label' ).allInnerTexts();
		exigir( etiquetas.length === 2, 'campos del bloque: ' + etiquetas );
		await captura( p, '11-editor' );
		await p.evaluate( () => wp.data.dispatch( 'core/editor' ).savePost() );
		await p.waitForFunction( () => ! wp.data.select( 'core/editor' ).isSavingPost() && wp.data.select( 'core/editor' ).getCurrentPost().status === 'publish', null, { timeout: 30000 } );
		const enlace = await p.evaluate( () => wp.data.select( 'core/editor' ).getCurrentPost().link );
		const id = await p.evaluate( () => wp.data.select( 'core/editor' ).getCurrentPostId() );
		const contenido = wp( 'post', 'get', String( id ), '--field=post_content' );
		exigir( contenido.includes( '<!-- wp:paga-con-codi/boton' ), 'contenido guardado: ' + contenido );
		const v = await pagina( anon );
		await v.goto( enlace );
		await v.locator( '.paga-con-codi__enviar' ).waitFor( { state: 'visible' } );
		const det = await v.locator( '.paga-con-codi__detalle' ).innerText();
		exigir( det.includes( 'Colegiatura de prueba' ) && det.includes( '$1.00 MXN' ), 'detalle: ' + det );
		await captura( v, '11-pagina-con-bloque' );
		await v.close();
		await p.close();
		return `editor ${ enIframe ? '(iframe)' : '' }: campos «${ etiquetas.join( '», «' ) }»; guardado como ${ contenido.trim() }; la página muestra el botón y «${ det.replace( /\n/g, ' · ' ) }» · capturas/11-*.png`;
	} );

	await comprobar( 12, 'Cron agendado; `wp cron event run` consulta un cobro pendiente y lo concilia', async () => {
		const lista = wp( 'cron', 'event', 'list', '--fields=hook,recurrence', '--format=csv' ).split( '\n' ).find( ( l ) => l.startsWith( 'paga_con_codi_revisar' ) );
		exigir( lista && lista.includes( '5 minutes' ), 'cron: ' + lista );
		reiniciarLimites();
		const id = await cobroQrRest( PAG.urlShortcode );
		const pay = await control( '/_banco/pagar', { cobro: id, sinAviso: true } ); // el aviso al sitio «se pierde»
		exigir( pay.webhook.status === 200, 'pagar: ' + JSON.stringify( pay ) );
		exigir( estadoCobro( id ) === 'PENDIENTE', 'sin aviso ya cambió: ' + estadoCobro( id ) );
		const corrida = wp( 'cron', 'event', 'run', 'paga_con_codi_revisar' );
		const e = estadoCobro( id );
		exigir( e === 'PAGADO', 'tras el cron: ' + e );
		return `cron «${ lista }»; cobro ${ id } pagado en el backend con el aviso perdido: PENDIENTE → «${ corrida.split( '\n' )[ 0 ] }» → PAGADO`;
	} );

	await comprobar( 13, 'Límite: la cuarta solicitud por el mismo celular en una hora se rechaza con un mensaje claro', async () => {
		reiniciarLimites();
		const estados = [];
		for ( let i = 0; i < 3; i++ ) {
			const cfg = await configPagina( PAG.urlShortcode );
			const r = await rest( 'POST', 'cobros', { nonce: cfg.nonce, cuerpo: { medio: 'push', celular: '5555000013', acepta: true, boton: cfg.boton } } );
			estados.push( r.status );
		}
		exigir( estados.join() === '201,201,201', 'las tres primeras: ' + estados );
		const n0 = Object.keys( await control( '/_banco/pey' ) ).length;
		const p = await pagina( anon );
		await p.goto( PAG.urlShortcode );
		const r4 = await pedirPush( p, '5555000013' );
		await dormir( 500 );
		const msg = await p.locator( '.paga-con-codi__estado' ).innerText();
		await captura( p, '13-limite' );
		await p.close();
		exigir( r4.status === 429 && msg.includes( 'Espera unos minutos' ), `cuarta: ${ r4.status } «${ msg }»` );
		exigir( Object.keys( await control( '/_banco/pey' ) ).length === n0, 'la cuarta llegó a pey' );
		// Otro celular desde la misma IP sí puede.
		const cfg = await configPagina( PAG.urlShortcode );
		const otro = await rest( 'POST', 'cobros', { nonce: cfg.nonce, cuerpo: { medio: 'push', celular: '5555000014', acepta: true, boton: cfg.boton } } );
		exigir( otro.status === 201, 'otro celular: ' + otro.status );
		return `1-3 → ${ estados.join( ', ' ) }; 4ª → ${ r4.status } y la pantalla dice «${ msg }»; nada a pey; otro celular → 201 · capturas/13-limite.png`;
	} );

	await comprobar( 15, 'A 390 px: botón, casilla y QR completos y sin desborde', async () => {
		reiniciarLimites();
		const movil = await navegador( 'movil', { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 } );
		const p = await pagina( movil );
		await p.goto( PAG.urlShortcode );
		const medir = ( sel ) => p.evaluate( ( s ) => [ ...document.querySelectorAll( s ) ].map( ( e ) => {
			const r = e.getBoundingClientRect();
			return { s, izq: Math.round( r.left ), der: Math.round( r.right ), ancho: Math.round( r.width ), alto: Math.round( r.height ) };
		} ), sel );
		const piezas = [ ...await medir( '.paga-con-codi__enviar' ), ...await medir( '.paga-con-codi__ver-qr' ), ...await medir( '.paga-con-codi__acepta' ), ...await medir( '.paga-con-codi input[name=celular]' ) ];
		const desborde = await p.evaluate( () => document.documentElement.scrollWidth );
		await captura( p, '15-movil-formulario' );
		await p.click( '.paga-con-codi__ver-qr' );
		await p.locator( '.paga-con-codi__qr svg' ).waitFor( { state: 'visible' } );
		const qr = await medir( '.paga-con-codi__qr svg' );
		const desborde2 = await p.evaluate( () => document.documentElement.scrollWidth );
		await captura( p, '15-movil-qr' );
		await movil.close();
		const malas = [ ...piezas, ...qr ].filter( ( x ) => x.izq < 0 || x.der > 390 || x.ancho < 1 || x.alto < 1 );
		exigir( piezas.length === 4 && qr.length === 1 && ! malas.length && desborde <= 390 && desborde2 <= 390, `piezas ${ JSON.stringify( [ ...piezas, ...qr ] ) }, scrollWidth ${ desborde }/${ desborde2 }` );
		return [ ...piezas, ...qr ].map( ( x ) => `${ x.s.replace( '.paga-con-codi', '' ) } ${ x.izq }–${ x.der }px` ).join( '; ' ) + `; scrollWidth ${ desborde } y ${ desborde2 } · capturas/15-movil-*.png`;
	} );

	// 7 (segunda mitad): la llave y el secreto en todo lo que vio cualquier navegador, en los JS y en REST.
	const js = [];
	for ( const a of [ 'assets/js/paga-con-codi.js', 'assets/js/bloque.js', 'assets/js/pasarela-bloques.js', 'assets/vendor/qrcode-generator/qrcode.js' ] ) {
		js.push( { url: a, cuerpo: await ( await fetch( URL_WP + '/wp-content/plugins/paga-con-codi/' + a ) ).text() } );
	}
	const nonceAdmin = await pa.evaluate( ( u ) => fetch( u + '/wp-admin/admin-ajax.php?action=rest-nonce' ).then( ( r ) => r.text() ), URL_WP );
	for ( const ruta of [ '/wp-json/wp/v2/settings', '/wp-json/', '/wp-json/wc/store/v1/cart' ] ) {
		const t = await pa.evaluate( ( [ u, n ] ) => fetch( u, { headers: { 'X-WP-Nonce': n } } ).then( ( r ) => r.text() ), [ URL_WP + ruta, nonceAdmin ] );
		js.push( { url: ruta, cuerpo: t } );
	}
	const todo = [ ...RESPUESTAS, ...js ];
	const fugas = todo.filter( ( r ) => [ ALTA.llave, ALTA.avisoSecreto, ALTA.avisoSecreto.slice( 6 ) ].some( ( s ) => r.cuerpo.includes( s ) ) ).map( ( r ) => r.url );
	const r7 = resultados.get( 7 );
	if ( fugas.length ) {
		resultados.set( 7, { ...r7, estado: 'FALLA', evidencia: r7.evidencia + ' · FUGA de la llave en: ' + [ ...new Set( fugas ) ].join( ', ' ) } );
	} else {
		r7.evidencia += ` · llave y secreto buscados en ${ todo.length } respuestas (HTML, JSON y JS del sitio, Ajustes, /wp/v2/settings y /wp-json/ como admin): 0`;
	}

	await comprobar( 14, 'Desactivar no borra datos; borrar el plugin (uninstall.php) quita tablas, opciones y cron', async () => {
		const opciones = "SELECT GROUP_CONCAT(option_name ORDER BY option_name) FROM wp_options WHERE option_name IN ('paga_con_codi_ajustes','paga_con_codi_llave_botones','paga_con_codi_bd','woocommerce_paga_con_codi_settings')";
		const transients = "SELECT COUNT(*) FROM wp_options WHERE option_name LIKE '\\_transient\\_%pcc\\_%'";
		const cobros0 = sql( 'SELECT COUNT(*) FROM wp_paga_con_codi_cobros' );
		const t0 = sql( transients );
		wp( 'plugin', 'deactivate', 'paga-con-codi' );
		const tablas1 = sql( "SHOW TABLES LIKE 'wp\\_paga\\_con\\_codi\\_%'" ).split( '\n' ).length;
		const cobros1 = sql( 'SELECT COUNT(*) FROM wp_paga_con_codi_cobros' );
		const op1 = sql( opciones );
		const cron1 = wp( 'cron', 'event', 'list', '--fields=hook', '--format=csv' ).includes( 'paga_con_codi_revisar' );
		exigir( tablas1 === 2 && cobros1 === cobros0 && op1.split( ',' ).length === 4, `al desactivar: ${ tablas1 } tablas, ${ cobros1 }/${ cobros0 } cobros, opciones ${ op1 }` );
		const des = wpR( 'plugin', 'uninstall', 'paga-con-codi' );
		exigir( des.status === 0, 'uninstall: ' + des.err );
		const tablas2 = sql( "SHOW TABLES LIKE 'wp\\_paga\\_con\\_codi\\_%'" );
		const op2 = sql( opciones );
		const t2 = sql( transients );
		const cron2 = wp( 'cron', 'event', 'list', '--fields=hook', '--format=csv' ).includes( 'paga_con_codi_revisar' );
		const archivos = dc( [ 'exec', '-T', 'cli', 'sh', '-c', 'test -d wp-content/plugins/paga-con-codi && echo si || echo no' ] ).out;
		const pedidos = sql( "SELECT COUNT(*) FROM wp_wc_orders WHERE payment_method='paga_con_codi'" );
		exigir( tablas2 === '' && ( op2 === '' || op2 === 'NULL' ) && t2 === '0' && ! cron2 && archivos === 'no', `tras borrar: tablas «${ tablas2 }», opciones «${ op2 }», transients ${ t2 }, cron ${ cron2 }, carpeta ${ archivos }` );
		return `desactivado: 2 tablas, ${ cobros1 } cobros, 4 opciones (cron quitado: ${ ! cron1 }); borrado: 0 tablas, 0 opciones, transients ${ t0 }→0, sin cron, sin carpeta; los ${ pedidos } pedidos de WooCommerce se quedan`;
	} );

	await comprobar( 1, 'El zip se instala y activa sin avisos; debug.log sin Warning/Notice/Deprecated/Fatal del plugin en todo el recorrido', async () => {
		const salida = INSTALACION.out + '\n' + INSTALACION.err;
		exigir( INSTALACION.status === 0 && /Plugin installed successfully/.test( salida ) && /activated/.test( salida ), 'instalación: ' + salida );
		exigir( ! /(Warning|Notice|Deprecated|Fatal|Parse error)/i.test( salida ), 'avisos al instalar: ' + salida );
		wp( 'eval', 'error_log( "canario del banco: el log funciona" );' );
		const log = dc( [ 'exec', '-T', 'cli', 'sh', '-c', 'cat wp-content/debug.log 2>/dev/null || true' ] ).out;
		exigir( log.includes( 'canario del banco' ), 'debug.log no registra nada (WP_DEBUG_LOG apagado)' );
		fs.writeFileSync( path.join( CAPTURAS, 'debug.log.txt' ), log );
		const lineas = log.split( '\n' ).filter( ( l ) => /^\[/.test( l ) && ! l.includes( 'canario del banco' ) );
		const delPlugin = lineas.filter( ( l ) => /paga-con-codi|paga_con_codi|Paga_Con_Codi|pcc-banco/i.test( l ) );
		const otras = lineas.filter( ( l ) => ! delPlugin.includes( l ) );
		exigir( ! delPlugin.length, 'del plugin en debug.log: ' + delPlugin.slice( 0, 5 ).join( ' | ' ) );
		exigir( ! AVISOS_CONSOLA.length, 'consola: ' + AVISOS_CONSOLA.join( ' | ' ) );
		exigir( ! ERRORES_JS.filter( ( e ) => ! /wc-|woocommerce/i.test( e ) ).length, 'errores de JS: ' + ERRORES_JS.join( ' | ' ) );
		return `«${ salida.split( '\n' ).filter( Boolean ).join( ' / ' ) }»; debug.log del recorrido: ${ lineas.length } líneas, 0 del plugin` + ( otras.length ? ` (otras ${ otras.length }: ${ [ ...new Set( otras.map( ( l ) => l.replace( /^\[[^\]]+\]\s*/, '' ).slice( 0, 110 ) ) ) ].slice( 0, 3 ).join( ' | ' ) })` : '' ) + `; errores de JS en páginas: ${ ERRORES_JS.length }, avisos de consola en páginas del plugin: 0 (más ${ RED_ESPERADA.length } respuestas 403/429 provocadas: ${ RED_ESPERADA.join( ',' ) }) · capturas/debug.log.txt`;
	} );

	for ( const c of [ admin, familia, editora, anon, tienda ] ) {
		await c.close().catch( () => {} );
	}
}

let fallo = null;
try {
	await main();
} catch ( e ) {
	fallo = e;
}
console.log( '\n== Versiones: ' + Object.entries( VERSIONES ).map( ( [ k, v ] ) => `${ k } ${ v }` ).join( ' · ' ) );
console.log( '== Resultado' );
const numeros = Array.from( { length: 15 }, ( _, i ) => i + 1 );
for ( const n of numeros ) {
	const r = resultados.get( n ) || { nombre: '(no se llegó)', estado: 'no se pudo', evidencia: fallo ? String( fallo.message ).split( '\n' )[ 0 ].slice( 0, 300 ) : '' };
	console.log( `${ String( n ).padStart( 2 ) }. ${ r.estado.padEnd( 10 ) } ${ r.nombre }\n      ${ r.evidencia }` );
}
const pasan = numeros.filter( ( n ) => resultados.get( n )?.estado === 'pasa' ).length;
console.log( `\n${ pasan } de ${ numeros.length } comprobaciones pasaron` );
if ( fallo ) {
	console.log( 'Se detuvo: ' + ( fallo.stack || fallo ) );
}
process.exit( pasan === numeros.length ? 0 : 1 );
