/**
 * Paga con CoDi en el checkout de bloques de WooCommerce: solo el título y la descripción. El cobro ocurre en la
 * página de pago del pedido, con la misma pantalla del shortcode.
 *
 * @package PagaConCodi
 */
( function () {
	'use strict';
	var wc = window.wc || {};
	if ( ! wc.wcBlocksRegistry || ! wc.wcSettings ) {
		return;
	}
	var el = window.wp.element.createElement;
	var decodeEntities = window.wp.htmlEntities.decodeEntities;
	var datos = wc.wcSettings.getSetting( 'paga_con_codi_data', {} );
	var titulo = decodeEntities( datos.title || '' );

	function Contenido() {
		return el( 'p', null, decodeEntities( datos.description || '' ) );
	}

	wc.wcBlocksRegistry.registerPaymentMethod( {
		name: 'paga_con_codi',
		label: el( 'span', null, titulo ),
		ariaLabel: titulo,
		content: el( Contenido ),
		edit: el( Contenido ),
		canMakePayment: function () {
			return true;
		},
		supports: { features: datos.supports || [ 'products' ] },
	} );
}() );
