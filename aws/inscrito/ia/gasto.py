"""Contador de gasto de Grok con tope duro. UN item en la tabla de Inscrito:

  pk = "ia#gasto"   sk = "grok"   microUSD (número)   llamadas (número)

Cada llamada al modelo hace dos escrituras, las dos con suma atómica (`ADD`):

1. ANTES de llamar se aparta lo más que puede costar la llamada (`reserva`), con la condición
   `microUSD <= tope − reserva`. Si la condición falla, ya se llegó al tope: no se llama y se usa la plantilla.
   Como la condición y la suma van en la MISMA escritura, dos Lambdas a la vez no pueden pasar las dos con el
   último hueco: la segunda ve la suma de la primera.
2. DESPUÉS se ajusta a lo real: `ADD microUSD (costo real − reserva)`, con los tokens que reportó la respuesta ×
   precio. Si la llamada no reportó tokens (tiempo límite, red), se queda la reserva: se cuenta de más, nunca
   de menos.

Así el contador nunca rebasa el tope con reservas; solo podría rebasarlo lo que una llamada cueste por encima de
su reserva (la reserva ya supone 4,000 tokens de salida contra 400 que se piden).

Para empezar de cero (p. ej. al recargar créditos) se borra el item. `GastoMemoria` es la versión de las pruebas.
"""

from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any, Protocol

PK = "ia#gasto"
SK = "grok"


class Gasto(Protocol):
    def actual(self) -> int:
        """Micro-dólares gastados (0 si no hay item)."""
        ...

    def reservar(self, micro: int, tope_micro: int) -> bool:
        """Suma `micro` solo si así no se pasa de `tope_micro`. False si ya no cabe (no se llama al modelo)."""
        ...

    def ajustar(self, delta_micro: int) -> None:
        """Suma `delta_micro` (negativo si la llamada costó menos que su reserva)."""
        ...


class GastoMemoria:
    """Mismo contrato que DynamoDB, con un candado en lugar de la escritura condicional."""

    def __init__(self, micro: int = 0) -> None:
        self.micro = micro
        self.llamadas = 0
        self._candado = threading.Lock()

    def actual(self) -> int:
        with self._candado:
            return self.micro

    def reservar(self, micro: int, tope_micro: int) -> bool:
        with self._candado:
            if self.micro > tope_micro - micro:
                return False
            self.micro += micro
            self.llamadas += 1
            return True

    def ajustar(self, delta_micro: int) -> None:
        with self._candado:
            self.micro += delta_micro


class GastoDynamo:
    """El item de gasto en DynamoDB (boto3, incluido en el runtime de Lambda). Solo usa GetItem y UpdateItem."""

    def __init__(self, nombre_tabla: str, recurso: Any = None):
        if recurso is None:
            import boto3  # noqa: PLC0415

            recurso = boto3.resource("dynamodb")
        self._t = recurso.Table(nombre_tabla)

    def actual(self) -> int:
        r = self._t.get_item(Key={"pk": PK, "sk": SK}, ConsistentRead=True,
                             ProjectionExpression="microUSD")
        return int((r.get("Item") or {}).get("microUSD") or 0)

    def reservar(self, micro: int, tope_micro: int) -> bool:
        from botocore.exceptions import ClientError  # noqa: PLC0415

        limite = tope_micro - micro
        if limite < 0:
            return False
        try:
            self._t.update_item(
                Key={"pk": PK, "sk": SK},
                UpdateExpression="ADD microUSD :m, llamadas :uno",
                ConditionExpression="attribute_not_exists(microUSD) OR microUSD <= :limite",
                ExpressionAttributeValues={":m": Decimal(micro), ":uno": Decimal(1), ":limite": Decimal(limite)},
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def ajustar(self, delta_micro: int) -> None:
        if delta_micro:
            self._t.update_item(Key={"pk": PK, "sk": SK}, UpdateExpression="ADD microUSD :d",
                                ExpressionAttributeValues={":d": Decimal(delta_micro)})
