<?php
/**
 * Corre las pruebas del plugin sin WordPress: `php wordpress/plugin/tests/run.php` (lo llama check.sh).
 *
 * @package PagaConCodi
 */

error_reporting( E_ALL );
set_error_handler(
	function ( $nivel, $mensaje, $archivo, $linea ) {
		throw new ErrorException( $mensaje, 0, $nivel, $archivo, $linea );
	}
);

require __DIR__ . '/bootstrap.php';
foreach ( glob( __DIR__ . '/test-*.php' ) as $archivo ) {
	require $archivo;
}

$fallas = 0;
foreach ( $GLOBALS['pruebas'] as $nombre => $fn ) {
	dobles_reiniciar();
	Paga_Con_Codi_Cobros::$almacen = new Almacen_Memoria();
	Paga_Con_Codi_Cobros::$http    = null;
	try {
		$fn();
		echo "ok    $nombre\n";
	} catch ( Throwable $e ) {
		$fallas++;
		echo "FALLA $nombre: " . $e->getMessage() . ' (' . basename( $e->getFile() ) . ':' . $e->getLine() . ")\n";
	}
}
$total = count( $GLOBALS['pruebas'] );
echo "\n" . ( $total - $fallas ) . " de $total pruebas de PHP pasaron (PHP " . PHP_VERSION . ")\n";
exit( $fallas ? 1 : 0 );
