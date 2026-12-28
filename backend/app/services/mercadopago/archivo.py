"""Reads a releases report (CSV or XLSX) and keeps only the transfers."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook

from app.services.mercadopago import columnas as col
from app.services.mercadopago.cliente import MpError

ENVIO = "payout"  # `reserve_for_payout` is only the hold
# Mercado Pago's own codes. A payout told in another language must stop the reading, never be left out in silence.
_CODIGO = re.compile(r"[a-z0-9_\-]*")
_EN_ESPAÑOL = {"retiro", "extraccion", "transferencia", "pago", "envio", "devolucion", "reclamo", "contracargo"}
_NUMERO = re.compile(r"[+-]?\d+(\.\d{1,2})?")


@dataclass(frozen=True)
class Fila:
    fecha: datetime
    mp_id: str
    descripcion: str
    credito: Decimal
    debito: Decimal
    referencia: str | None
    destino: str | None
    pagador: str | None
    otros: dict[str, str | None]


def _celdas(contenido: bytes) -> Iterator[list[Any]]:
    if contenido[:2] == b"PK":
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        try:
            yield from (list(fila) for fila in libro.active.iter_rows(values_only=True))
        finally:
            libro.close()
        return
    texto = contenido.decode("utf-8-sig")
    primera = texto.split("\n", 1)[0]
    yield from csv.reader(io.StringIO(texto, newline=""), delimiter=";" if ";" in primera else ",")


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return str(valor).strip() or None


def _importe(valor: Any) -> Decimal:
    texto = _texto(valor)
    if not texto:
        return Decimal(0)
    if isinstance(valor, str) and not _NUMERO.fullmatch(texto):  # 26.000 could be thousands: not guessed
        raise ValueError("amount in another format")
    return abs(Decimal(texto))


def _descripcion(valor: Any) -> str:
    texto = (_texto(valor) or "").lower()
    if not _CODIGO.fullmatch(texto) or texto in _EN_ESPAÑOL:
        raise MpError("El informe trae las descripciones en otro idioma: no se puede saber cuáles son transferencias")
    return texto


def _fecha(valor: Any) -> datetime:
    momento = valor if isinstance(valor, datetime) else datetime.fromisoformat(str(valor).strip())
    if momento.tzinfo is None:
        raise ValueError("date without its time zone")
    return momento


def leer(contenido: bytes) -> tuple[list[str], list[Fila]]:
    """The file's columns, and its rows that are money of an operation (the balance and total lines have no id)."""
    try:
        celdas = _celdas(contenido)
        columnas = col.reconocer([_texto(c) or "" for c in next(celdas, [])])
        filas = []
        for fila in celdas:
            valores = dict(zip(columnas, fila))
            mp_id = _texto(valores.get("SOURCE_ID"))
            if mp_id is None or not _texto(valores.get("DATE")):
                continue
            filas.append(
                Fila(
                    fecha=_fecha(valores["DATE"]),
                    mp_id=mp_id,
                    descripcion=_descripcion(valores["DESCRIPTION"]),
                    credito=_importe(valores["NET_CREDIT_AMOUNT"]),
                    debito=_importe(valores["NET_DEBIT_AMOUNT"]),
                    referencia=_texto(valores.get(col.REFERENCIA)),
                    destino=_texto(valores.get(col.DESTINO)),
                    pagador=_texto(valores.get(col.PAGADOR)),
                    otros={c: _texto(v) for c, v in sorted(valores.items()) if c in col.EXTRAS},
                )
            )
        return [c for c in columnas if c], filas
    except MpError:
        raise
    except (ValueError, InvalidOperation, KeyError, OSError, BadZipFile, csv.Error) as exc:
        # The text of the error could carry a cell of the file: only its type.
        raise MpError(f"No se pudo leer el informe ({type(exc).__name__})") from None
