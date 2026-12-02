/**
 * Paga con CoDi: la pantalla de cobro (shortcode, bloque y pago del pedido de WooCommerce).
 *
 * Manda al sitio (nunca al backend ni a pey) el celular, el «sí» y el token del botón o el pedido; el monto y el
 * concepto los pone el servidor. Luego consulta el estado cada pocos segundos hasta que el pago se confirme o venza.
 * Sin dependencias, salvo qrcode-generator (MIT) para dibujar el QR.
 *
 * @package PagaConCodi
 */
( function () {
	'use strict';

	if ( window.qrcode && window.qrcode.stringToBytesFuncs ) {
		window.qrcode.stringToBytes = window.qrcode.stringToBytesFuncs[ 'UTF-8' ];
	}

	function iniciar( caja ) {
		var cfg;
		try {
			cfg = JSON.parse( caja.getAttribute( 'data-paga-con-codi' ) );
		} catch ( e ) {
			return;
		}
		var t = cfg.textos || {};
		var form = caja.querySelector( '.paga-con-codi__form' );
		var estado = caja.querySelector( '.paga-con-codi__estado' );
		var qr = caja.querySelector( '.paga-con-codi__qr' );
		var verQr = caja.querySelector( '.paga-con-codi__ver-qr' );
		var ocupado = false;
		var vueltas = 0;
		var MAX_VUELTAS = 400; // ~33 min con 5 s: la vigencia del cobro es de 30 min.

		function decir( texto ) {
			estado.textContent = texto || '';
		}

		function pedir( metodo, ruta, datos ) {
			var opciones = {
				method: metodo,
				credentials: 'same-origin',
				headers: { 'X-WP-Nonce': cfg.nonce, Accept: 'application/json' },
			};
			if ( datos ) {
				opciones.headers[ 'Content-Type' ] = 'application/json';
				opciones.body = JSON.stringify( datos );
			}
			return window.fetch( cfg.rest + ruta, opciones ).then( function ( r ) {
				return r.json().catch( function () {
					return {};
				} ).then( function ( j ) {
					if ( ! r.ok ) {
						throw new Error( j && j.message ? j.message : t.error );
					}
					return j;
				} );
			} );
		}

		function dibujarQr( texto ) {
			if ( typeof window.qrcode !== 'function' ) {
				return;
			}
			var codigo = window.qrcode( 0, 'M' );
			codigo.addData( texto, 'Byte' );
			codigo.make();
			// createSvgTag escapa el título; el resto del SVG son rectángulos.
			qr.innerHTML = codigo.createSvgTag( { cellSize: 4, margin: 2, scalable: true, title: t.tituloQr } );
			qr.hidden = false;
		}

		function esperar( id ) {
			vueltas += 1;
			if ( vueltas > MAX_VUELTAS ) {
				decir( t.vencido );
				form.hidden = false;
				return;
			}
			window.setTimeout( function () {
				pedir( 'GET', 'cobros/' + encodeURIComponent( id ) ).then( function ( c ) {
					if ( c.estado === 'PAGADO' ) {
						qr.hidden = true;
						decir( t.pagado );
						if ( cfg.gracias ) {
							window.location.assign( cfg.gracias );
						}
					} else if ( c.estado === 'VENCIDO' ) {
						qr.hidden = true;
						decir( t.vencido );
						form.hidden = false;
					} else if ( c.estado === 'REVISAR' ) {
						qr.hidden = true;
						decir( t.revisar );
					} else {
						esperar( id );
					}
				} ).catch( function () {
					esperar( id );
				} );
			}, cfg.intervalo || 5000 );
		}

		function cobrar( medio ) {
			if ( ocupado ) {
				return;
			}
			var datos = { medio: medio };
			if ( cfg.boton ) {
				datos.boton = cfg.boton;
			} else {
				datos.pedido_wc = cfg.pedido;
				datos.clave = cfg.clave;
			}
			if ( medio === 'push' ) {
				var celular = ( form.elements.celular.value || '' ).replace( /\D/g, '' );
				if ( celular.length !== 10 && ! /^521?\d{10}$/.test( celular ) ) {
					decir( t.celular );
					form.elements.celular.focus();
					return;
				}
				if ( ! form.elements.acepta.checked ) {
					decir( t.acepta );
					form.elements.acepta.focus();
					return;
				}
				datos.celular = celular;
				datos.acepta = true;
			}
			ocupado = true;
			decir( t.enviando );
			pedir( 'POST', 'cobros', datos ).then( function ( c ) {
				form.hidden = true;
				vueltas = 0;
				if ( c.medio === 'qr' && c.qrString ) {
					dibujarQr( c.qrString );
					decir( t.escanea );
				} else {
					decir( ( t.enviada || '' ).replace( '%s', c.celular || '' ) );
				}
				esperar( c.id );
			} ).catch( function ( e ) {
				decir( e.message || t.error );
			} ).then( function () {
				ocupado = false;
			} );
		}

		form.addEventListener( 'submit', function ( ev ) {
			ev.preventDefault();
			cobrar( 'push' );
		} );
		verQr.addEventListener( 'click', function () {
			cobrar( 'qr' );
		} );
	}

	function todos() {
		Array.prototype.forEach.call( document.querySelectorAll( '.paga-con-codi[data-paga-con-codi]' ), iniciar );
	}
	if ( document.readyState === 'loading' ) {
		document.addEventListener( 'DOMContentLoaded', todos );
	} else {
		todos();
	}
}() );
