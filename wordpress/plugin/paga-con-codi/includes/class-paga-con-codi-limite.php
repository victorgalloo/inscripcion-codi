<?php
/**
 * Límite de solicitudes: que nadie use el formulario para mandar solicitudes de cobro en ráfaga a un celular.
 * La lectura y la escritura se inyectan (transients en WordPress, un arreglo en las pruebas).
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Contador por clave con ventana.
 */
final class Paga_Con_Codi_Limite {

	/**
	 * Clave → conteo (false si no hay).
	 *
	 * @var callable
	 */
	private $leer;

	/**
	 * (clave, conteo, segundos).
	 *
	 * @var callable
	 */
	private $guardar;

	/**
	 * Constructor.
	 *
	 * @param callable $leer    Lectura.
	 * @param callable $guardar Escritura.
	 */
	public function __construct( $leer, $guardar ) {
		$this->leer    = $leer;
		$this->guardar = $guardar;
	}

	/**
	 * True si todavía se permite (y lo cuenta).
	 *
	 * @param string $clave   Clave.
	 * @param int    $max     Máximo en la ventana.
	 * @param int    $ventana Segundos.
	 * @return bool
	 */
	public function permitir( $clave, $max, $ventana ) {
		$n = (int) call_user_func( $this->leer, $clave );
		if ( $n >= $max ) {
			return false;
		}
		call_user_func( $this->guardar, $clave, $n + 1, $ventana );
		return true;
	}
}
