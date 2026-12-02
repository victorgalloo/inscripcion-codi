<?php
/**
 * Dónde viven los cobros y los avisos vistos: dos tablas propias del plugin, siempre con `$wpdb->prepare`.
 *
 * Un cobro guarda el id del backend, el pedido, el monto en centavos, el concepto, el medio, el estado y el
 * celular ENMASCARADO (nunca completo). Los avisos vistos guardan solo su webhook-id (idempotencia).
 *
 * @package PagaConCodi
 */

defined( 'ABSPATH' ) || exit;

/**
 * Lo que la lógica necesita del almacén (las pruebas usan uno en memoria).
 */
interface Paga_Con_Codi_Almacen {

	/**
	 * Cobro guardado o null.
	 *
	 * @param string $id Id del cobro.
	 * @return array|null {id, pedido, pedido_wc, centavos, concepto, medio, estado, celular, clave_rastreo}
	 */
	public function obtener( $id );

	/**
	 * Guarda un cobro nuevo.
	 *
	 * @param array $cobro Cobro.
	 * @return bool
	 */
	public function guardar( array $cobro );

	/**
	 * Cambia el estado solo si el actual está en `$desde`. True si cambió (así solo un aviso o una consulta
	 * mueve el pedido, aunque lleguen a la vez).
	 *
	 * @param string $id    Id.
	 * @param string $nuevo Estado nuevo.
	 * @param array  $desde Estados de los que se puede pasar.
	 * @param array  $datos {clave_rastreo?}.
	 * @return bool
	 */
	public function actualizar_estado( $id, $nuevo, array $desde, array $datos = array() );

	/**
	 * Marca un webhook-id como visto. True si era nuevo.
	 *
	 * @param string $aviso_id webhook-id.
	 * @return bool
	 */
	public function marcar_aviso( $aviso_id );

	/**
	 * Cobros pendientes creados desde `$desde` (unix), los más viejos primero.
	 *
	 * @param int $desde  Unix.
	 * @param int $limite Máximo.
	 * @return array
	 */
	public function pendientes( $desde, $limite );
}

/**
 * Almacén en la base de datos de WordPress.
 */
final class Paga_Con_Codi_Almacen_WPDB implements Paga_Con_Codi_Almacen {

	const VERSION_BD = '1';
	const OPCION_BD  = 'paga_con_codi_bd';

	/**
	 * La conexión (`$wpdb`).
	 *
	 * @var wpdb
	 */
	private $db;

	/**
	 * Constructor.
	 *
	 * @param wpdb|null $db Conexión; por omisión, `$wpdb`.
	 */
	public function __construct( $db = null ) {
		global $wpdb;
		$this->db = $db ? $db : $wpdb;
	}

	/**
	 * Nombre de una tabla del plugin.
	 *
	 * @param string $nombre «cobros» o «avisos».
	 * @return string
	 */
	private function tabla( $nombre ) {
		return $this->db->prefix . 'paga_con_codi_' . $nombre;
	}

	/**
	 * Crea o actualiza las tablas (al activar y cuando cambie VERSION_BD).
	 */
	public static function instalar() {
		global $wpdb;
		require_once ABSPATH . 'wp-admin/includes/upgrade.php';
		$cotejo = $wpdb->get_charset_collate();
		dbDelta(
			"CREATE TABLE {$wpdb->prefix}paga_con_codi_cobros (
  id varchar(32) NOT NULL,
  pedido varchar(64) NOT NULL,
  pedido_wc bigint(20) unsigned NOT NULL DEFAULT 0,
  centavos bigint(20) unsigned NOT NULL,
  concepto varchar(160) NOT NULL,
  medio varchar(8) NOT NULL,
  estado varchar(16) NOT NULL,
  celular varchar(64) NOT NULL DEFAULT '',
  clave_rastreo varchar(64) NOT NULL DEFAULT '',
  creado datetime NOT NULL,
  actualizado datetime NOT NULL,
  PRIMARY KEY  (id),
  KEY estado_creado (estado,creado),
  KEY pedido_wc (pedido_wc)
) $cotejo;
CREATE TABLE {$wpdb->prefix}paga_con_codi_avisos (
  aviso_id varchar(128) NOT NULL,
  recibido datetime NOT NULL,
  PRIMARY KEY  (aviso_id)
) $cotejo;"
		);
		update_option( self::OPCION_BD, self::VERSION_BD, false );
	}

	/**
	 * Fila → cobro.
	 *
	 * @param array|null $fila Fila.
	 * @return array|null
	 */
	private static function cobro( $fila ) {
		if ( ! is_array( $fila ) ) {
			return null;
		}
		return array(
			'id'            => (string) $fila['id'],
			'pedido'        => (string) $fila['pedido'],
			'pedido_wc'     => (int) $fila['pedido_wc'],
			'centavos'      => (int) $fila['centavos'],
			'concepto'      => (string) $fila['concepto'],
			'medio'         => (string) $fila['medio'],
			'estado'        => (string) $fila['estado'],
			'celular'       => (string) $fila['celular'],
			'clave_rastreo' => (string) $fila['clave_rastreo'],
			'creado'        => (string) $fila['creado'],
		);
	}

	/**
	 * {@inheritDoc}
	 *
	 * @param string $id Id.
	 */
	public function obtener( $id ) {
		$t = $this->tabla( 'cobros' );
		// phpcs:ignore WordPress.DB.DirectDatabaseQuery, WordPress.DB.PreparedSQL.InterpolatedNotPrepared -- tabla propia; el nombre lleva el prefijo.
		return self::cobro( $this->db->get_row( $this->db->prepare( "SELECT * FROM {$t} WHERE id = %s", (string) $id ), ARRAY_A ) );
	}

	/**
	 * {@inheritDoc}
	 *
	 * @param array $c Cobro.
	 */
	public function guardar( array $c ) {
		$ahora = gmdate( 'Y-m-d H:i:s' );
		// phpcs:ignore WordPress.DB.DirectDatabaseQuery
		return false !== $this->db->insert(
			$this->tabla( 'cobros' ),
			array(
				'id'          => (string) $c['id'],
				'pedido'      => (string) $c['pedido'],
				'pedido_wc'   => (int) $c['pedido_wc'],
				'centavos'    => (int) $c['centavos'],
				'concepto'    => (string) $c['concepto'],
				'medio'       => (string) $c['medio'],
				'estado'      => (string) $c['estado'],
				'celular'     => Paga_Con_Codi_Logica::celular_seguro( isset( $c['celular'] ) ? $c['celular'] : '' ),
				'creado'      => $ahora,
				'actualizado' => $ahora,
			),
			array( '%s', '%s', '%d', '%d', '%s', '%s', '%s', '%s', '%s', '%s' )
		);
	}

	/**
	 * {@inheritDoc}
	 *
	 * @param string $id    Id.
	 * @param string $nuevo Estado nuevo.
	 * @param array  $desde Estados de origen.
	 * @param array  $datos Datos.
	 */
	public function actualizar_estado( $id, $nuevo, array $desde, array $datos = array() ) {
		$desde = array_values( array_intersect( $desde, Paga_Con_Codi_Logica::ESTADOS ) );
		if ( ! in_array( $nuevo, Paga_Con_Codi_Logica::ESTADOS, true ) || ! $desde ) {
			return false;
		}
		$t      = $this->tabla( 'cobros' );
		$sql    = "UPDATE {$t} SET estado = %s, actualizado = %s";
		$valores = array( $nuevo, gmdate( 'Y-m-d H:i:s' ) );
		if ( ! empty( $datos['clave_rastreo'] ) ) {
			$sql      .= ', clave_rastreo = %s';
			$valores[] = (string) $datos['clave_rastreo'];
		}
		$sql    .= ' WHERE id = %s AND estado IN (' . implode( ', ', array_fill( 0, count( $desde ), '%s' ) ) . ')';
		$valores = array_merge( $valores, array( (string) $id ), $desde );
		// phpcs:ignore WordPress.DB.DirectDatabaseQuery, WordPress.DB.PreparedSQL.NotPrepared -- se prepara aquí mismo.
		return 1 === (int) $this->db->query( $this->db->prepare( $sql, $valores ) );
	}

	/**
	 * {@inheritDoc}
	 *
	 * @param string $aviso_id webhook-id.
	 */
	public function marcar_aviso( $aviso_id ) {
		$t = $this->tabla( 'avisos' );
		// phpcs:ignore WordPress.DB.DirectDatabaseQuery, WordPress.DB.PreparedSQL.InterpolatedNotPrepared
		$n = $this->db->query( $this->db->prepare( "INSERT IGNORE INTO {$t} (aviso_id, recibido) VALUES (%s, %s)", (string) $aviso_id, gmdate( 'Y-m-d H:i:s' ) ) );
		return 1 === (int) $n;
	}

	/**
	 * {@inheritDoc}
	 *
	 * @param int $desde  Unix.
	 * @param int $limite Máximo.
	 */
	public function pendientes( $desde, $limite ) {
		$t = $this->tabla( 'cobros' );
		// phpcs:ignore WordPress.DB.DirectDatabaseQuery, WordPress.DB.PreparedSQL.InterpolatedNotPrepared
		$filas = $this->db->get_results( $this->db->prepare( "SELECT * FROM {$t} WHERE estado = %s AND creado >= %s ORDER BY creado ASC LIMIT %d", 'PENDIENTE', gmdate( 'Y-m-d H:i:s', (int) $desde ), (int) $limite ), ARRAY_A );
		return array_values( array_filter( array_map( array( __CLASS__, 'cobro' ), is_array( $filas ) ? $filas : array() ) ) );
	}
}
