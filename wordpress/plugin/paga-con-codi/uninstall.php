<?php
/**
 * Al desinstalar «Paga con CoDi»: borra sus opciones (ajustes con las llaves, llave de los botones, versión de
 * la base y ajustes de la pasarela), su cron, sus transients de límite y sus dos tablas. Los pedidos de
 * WooCommerce y sus notas se quedan.
 *
 * @package PagaConCodi
 */

defined( 'WP_UNINSTALL_PLUGIN' ) || exit;

/**
 * Limpia un sitio.
 */
function paga_con_codi_desinstalar_sitio() {
	global $wpdb;
	foreach ( array( 'paga_con_codi_ajustes', 'paga_con_codi_llave_botones', 'paga_con_codi_bd', 'woocommerce_paga_con_codi_settings' ) as $opcion ) {
		delete_option( $opcion );
	}
	wp_clear_scheduled_hook( 'paga_con_codi_revisar' );
	// phpcs:disable WordPress.DB.DirectDatabaseQuery, WordPress.DB.PreparedSQL.InterpolatedNotPrepared -- tablas propias.
	$wpdb->query(
		$wpdb->prepare(
			"DELETE FROM {$wpdb->options} WHERE option_name LIKE %s OR option_name LIKE %s",
			$wpdb->esc_like( '_transient_pcc_' ) . '%',
			$wpdb->esc_like( '_transient_timeout_pcc_' ) . '%'
		)
	);
	$wpdb->query( "DROP TABLE IF EXISTS {$wpdb->prefix}paga_con_codi_cobros" );
	$wpdb->query( "DROP TABLE IF EXISTS {$wpdb->prefix}paga_con_codi_avisos" );
	// phpcs:enable
}

if ( is_multisite() ) {
	foreach ( get_sites( array( 'fields' => 'ids', 'number' => 0 ) ) as $paga_con_codi_sitio ) {
		switch_to_blog( $paga_con_codi_sitio );
		paga_con_codi_desinstalar_sitio();
		restore_current_blog();
	}
} else {
	paga_con_codi_desinstalar_sitio();
}
