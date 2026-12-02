/**
 * Bloque «Paga con CoDi» para el editor. Guarda solo el monto y el concepto; el sitio dibuja la pantalla en el
 * servidor con el mismo código del shortcode. Sin paso de compilación.
 *
 * @package PagaConCodi
 */
( function ( wp ) {
	'use strict';
	var el = wp.element.createElement;
	var __ = wp.i18n.__;
	var TextControl = wp.components.TextControl;
	var useBlockProps = wp.blockEditor.useBlockProps;

	wp.blocks.registerBlockType( 'paga-con-codi/boton', {
		apiVersion: 3,
		title: __( 'Paga con CoDi', 'paga-con-codi' ),
		description: __( 'Botón para cobrar con CoDi: solicitud a la app del banco o QR.', 'paga-con-codi' ),
		category: 'widgets',
		icon: 'money-alt',
		attributes: {
			monto: { type: 'string', default: '' },
			concepto: { type: 'string', default: '' },
		},
		edit: function ( props ) {
			var a = props.attributes;
			return el(
				'div',
				useBlockProps( { className: 'paga-con-codi-editor' } ),
				el( 'strong', null, __( 'Paga con CoDi', 'paga-con-codi' ) ),
				el( TextControl, {
					label: __( 'Monto en pesos (por ejemplo 4850)', 'paga-con-codi' ),
					value: a.monto,
					inputMode: 'decimal',
					onChange: function ( v ) {
						props.setAttributes( { monto: v } );
					},
				} ),
				el( TextControl, {
					label: __( 'Concepto (máximo 40 caracteres)', 'paga-con-codi' ),
					value: a.concepto,
					maxLength: 40,
					onChange: function ( v ) {
						props.setAttributes( { concepto: v } );
					},
				} )
			);
		},
		save: function () {
			return null;
		},
	} );
}( window.wp ) );
