"""La tabla del plugin (DynamoDB, llave `pk`, TTL en `ttl`) y la misma interfaz en memoria para las pruebas.

  sitio#<sitioId>    → {llaveSha256, secretoArn, avisoUrl, nombre}
  cobro#<cobroId>    → el cobro
  pey#<peyId>        → {cobroId}: casa el webhook con el cobro
  evento#<webhookId> → idempotencia de webhooks (se escribe solo si no existe)
"""

from __future__ import annotations

import copy
import threading
from decimal import Decimal
from typing import Any, Protocol


class Tabla(Protocol):
    def obtener(self, pk: str) -> dict[str, Any] | None: ...
    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool: ...
    def actualizar(self, pk: str, campos: dict[str, Any]) -> None: ...


def _sin_nulos(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


class TablaMemoria:
    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self._candado = threading.Lock()

    def obtener(self, pk: str) -> dict[str, Any] | None:
        with self._candado:
            item = self.items.get(pk)
            return copy.deepcopy(item) if item is not None else None

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        with self._candado:
            if solo_si_nuevo and item["pk"] in self.items:
                return False
            self.items[item["pk"]] = copy.deepcopy(_sin_nulos(item))
            return True

    def actualizar(self, pk: str, campos: dict[str, Any]) -> None:
        with self._candado:
            self.items.setdefault(pk, {"pk": pk}).update(copy.deepcopy(_sin_nulos(campos)))


class TablaDynamo:
    """boto3 viene en el runtime de Lambda."""

    def __init__(self, nombre: str):
        import boto3  # noqa: PLC0415

        self._t = boto3.resource("dynamodb").Table(nombre)

    def obtener(self, pk: str) -> dict[str, Any] | None:
        return _de_dynamo(self._t.get_item(Key={"pk": pk}).get("Item"))

    def poner(self, item: dict[str, Any], solo_si_nuevo: bool = False) -> bool:
        from botocore.exceptions import ClientError  # noqa: PLC0415

        args: dict[str, Any] = {"Item": _a_dynamo(item)}
        if solo_si_nuevo:
            args["ConditionExpression"] = "attribute_not_exists(pk)"
        try:
            self._t.put_item(**args)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def actualizar(self, pk: str, campos: dict[str, Any]) -> None:
        campos = _a_dynamo(campos)
        nombres = {f"#c{i}": k for i, k in enumerate(campos)}
        valores = {f":v{i}": v for i, v in enumerate(campos.values())}
        self._t.update_item(Key={"pk": pk}, UpdateExpression="SET " + ", ".join(f"#c{i} = :v{i}" for i in range(len(campos))),
                            ExpressionAttributeNames=nombres, ExpressionAttributeValues=valores)


def _a_dynamo(d: dict[str, Any]) -> dict[str, Any]:
    """DynamoDB no acepta float."""
    return {k: (Decimal(str(v)) if isinstance(v, float) else v) for k, v in _sin_nulos(d).items()}


def _de_dynamo(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if d is None:
        return None
    return {k: ((int(v) if v == v.to_integral_value() else float(v)) if isinstance(v, Decimal) else v)
            for k, v in d.items()}
