"""Almacén sobre DynamoDB: sustituye al storage del Durable Object `Tablero` (src/tablero.ts) y guarda
también los datos del plugin de WordPress. UNA tabla, llaves `pk` (partición) y `sk` (orden).

  pk                     sk          qué es
  escuela#<escuelaId>    tablero     el tablero de admisiones de un colegio (en la demo, uno por visitante):
                                     `datos` (JSON con leads, contactos, colegiaturas, bitácora, webhook-id
                                     ya vistos y celulares), `version`, `ttl`, y `alarma`/`alarmaEn` si hay
                                     un vencimiento o un paso de cobranza por revisar (índice disperso
                                     `alarmas`, lo lee la Lambda programada).
  sitio#<sitioId>        -           plugin: sitio WordPress (SHA-256 de su llave, ARN de su secreto)
  cobro#<cobroId>        -           plugin: un cobro
  pey#<peyId>            -           plugin: enlace del id de pey al cobro
  evento#<webhookId>     -           plugin: idempotencia de webhooks (se escribe solo si no existe)

Concurrencia. El Durable Object era de un solo hilo por escuela; DynamoDB no. Cada escritura del tablero
es CONDICIONAL a la versión que se leyó (`version = :leida`, bloqueo optimista). Si otra Lambda escribió
en medio (p. ej. pey reintenta el mismo webhook y llegan dos a la vez), la escritura falla, se vuelve a
leer y se vuelve a aplicar: el segundo ve el webhook-id o la transacción ya conciliada y responde
«duplicado». Un pago nunca se concilia dos veces.

Hay dos implementaciones con la misma interfaz: `TablaDynamo` (boto3, viene en el runtime de Lambda) y
`TablaMemoria` (pruebas, sin AWS).
"""

from __future__ import annotations

import copy
import threading
from decimal import Decimal
from typing import Any, Protocol

SK_PLUGIN = "-"
SK_TABLERO = "tablero"
INDICE_ALARMAS = "alarmas"
ALARMA_PENDIENTE = "pendiente"


class Tabla(Protocol):
    def obtener(self, pk: str, sk: str = SK_PLUGIN) -> dict[str, Any] | None: ...

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        """Escribe el item. Con `solo_si_nuevo`, solo si no existe (False si ya existía)."""
        ...

    def actualizar(self, pk: str, campos: dict[str, Any], sk: str = SK_PLUGIN) -> None: ...

    def poner_si_version(self, item: dict[str, Any], version_leida: int | None) -> bool:
        """Escribe el item solo si su `version` sigue siendo `version_leida` (None = no existía).
        False si otra escritura ganó: hay que volver a leer."""
        ...

    def borrar(self, pk: str, sk: str = SK_PLUGIN) -> None: ...

    def con_alarma_vencida(self, hasta: int) -> list[str]:
        """Las `pk` cuya alarma (`alarmaEn`, unix s) ya llegó."""
        ...


class TablaMemoria:
    """Implementación en memoria para las pruebas. Mismo contrato que DynamoDB, incluidas las condiciones."""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, Any]] = {}
        self._candado = threading.Lock()

    def _llave(self, item: dict[str, Any]) -> tuple[str, str]:
        return item["pk"], item.get("sk", SK_PLUGIN)

    def obtener(self, pk: str, sk: str = SK_PLUGIN) -> dict[str, Any] | None:
        with self._candado:
            item = self.items.get((pk, sk))
            return copy.deepcopy(item) if item is not None else None

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        with self._candado:
            llave = self._llave(item)
            if solo_si_nuevo and llave in self.items:
                return False
            self.items[llave] = {**copy.deepcopy(_sin_nulos(item)), "sk": llave[1]}
            return True

    def actualizar(self, pk: str, campos: dict[str, Any], sk: str = SK_PLUGIN) -> None:
        with self._candado:
            self.items.setdefault((pk, sk), {"pk": pk, "sk": sk}).update(copy.deepcopy(_sin_nulos(campos)))

    def poner_si_version(self, item: dict[str, Any], version_leida: int | None) -> bool:
        with self._candado:
            llave = self._llave(item)
            actual = self.items.get(llave)
            if (actual or {}).get("version") != version_leida:
                return False
            self.items[llave] = {**copy.deepcopy(_sin_nulos(item)), "sk": llave[1]}
            return True

    def borrar(self, pk: str, sk: str = SK_PLUGIN) -> None:
        with self._candado:
            self.items.pop((pk, sk), None)

    def con_alarma_vencida(self, hasta: int) -> list[str]:
        with self._candado:
            return [i["pk"] for i in self.items.values()
                    if i.get("alarma") == ALARMA_PENDIENTE and i.get("alarmaEn", hasta + 1) <= hasta]


class TablaDynamo:
    """Adaptador a DynamoDB con boto3 (incluido en el runtime de Lambda; no se empaqueta)."""

    def __init__(self, nombre: str, recurso: Any = None):
        if recurso is None:
            import boto3  # noqa: PLC0415

            recurso = boto3.resource("dynamodb")
        self._t = recurso.Table(nombre)

    def obtener(self, pk: str, sk: str = SK_PLUGIN) -> dict[str, Any] | None:
        # Lectura fuerte: el tablero no puede leer una versión vieja (el Durable Object nunca lo hacía).
        r = self._t.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True)
        return _de_dynamo(r.get("Item"))

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        args: dict[str, Any] = {"Item": _a_dynamo({"sk": SK_PLUGIN, **item})}
        if solo_si_nuevo:
            args["ConditionExpression"] = "attribute_not_exists(pk)"
        return self._condicional(args)

    def actualizar(self, pk: str, campos: dict[str, Any], sk: str = SK_PLUGIN) -> None:
        valores = _a_dynamo(campos)
        nombres = {f"#c{i}": k for i, k in enumerate(valores)}
        expr = "SET " + ", ".join(f"#c{i} = :v{i}" for i in range(len(valores)))
        self._t.update_item(Key={"pk": pk, "sk": sk}, UpdateExpression=expr, ExpressionAttributeNames=nombres,
                            ExpressionAttributeValues={f":v{i}": v for i, v in enumerate(valores.values())})

    def poner_si_version(self, item: dict[str, Any], version_leida: int | None) -> bool:
        args: dict[str, Any] = {"Item": _a_dynamo({"sk": SK_PLUGIN, **item})}
        if version_leida is None:
            args["ConditionExpression"] = "attribute_not_exists(pk)"
        else:
            args["ConditionExpression"] = "#v = :v"
            args["ExpressionAttributeNames"] = {"#v": "version"}
            args["ExpressionAttributeValues"] = {":v": version_leida}
        return self._condicional(args)

    def borrar(self, pk: str, sk: str = SK_PLUGIN) -> None:
        self._t.delete_item(Key={"pk": pk, "sk": sk})

    def con_alarma_vencida(self, hasta: int) -> list[str]:
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415

        pks, inicio = [], None
        while True:
            args: dict[str, Any] = {
                "IndexName": INDICE_ALARMAS,
                "KeyConditionExpression": Key("alarma").eq(ALARMA_PENDIENTE) & Key("alarmaEn").lte(hasta),
            }
            if inicio:
                args["ExclusiveStartKey"] = inicio
            r = self._t.query(**args)
            pks += [i["pk"] for i in r.get("Items", [])]
            inicio = r.get("LastEvaluatedKey")
            if not inicio:
                return pks

    def _condicional(self, args: dict[str, Any]) -> bool:
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            self._t.put_item(**args)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise


def _sin_nulos(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def _a_dynamo(d: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB no acepta float: se guardan como Decimal (solo el primer nivel; el tablero va en JSON)."""
    return {k: (Decimal(str(v)) if isinstance(v, float) else v) for k, v in _sin_nulos(d).items()}


def _de_dynamo(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if d is None:
        return None
    return {k: ((int(v) if v == v.to_integral_value() else float(v)) if isinstance(v, Decimal) else v)
            for k, v in d.items()}
