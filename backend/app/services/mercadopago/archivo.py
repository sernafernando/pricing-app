"""Reads a releases report (CSV or XLSX) and keeps only the transfers."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook

from app.services.mercadopago.cliente import MpError

FECHAS = ("DATE", "RELEASE_DATE")  # the configuration says DATE, the file RELEASE_DATE
OBLIGATORIAS = ("SOURCE_ID", "DESCRIPTION", "NET_CREDIT_AMOUNT", "NET_DEBIT_AMOUNT")
REFERENCIA, DESTINO, PAGADOR = "EXTERNAL_REFERENCE", "PAYOUT_BANK_ACCOUNT_NUMBER", "PAYER_NAME"
ENVIO = "payout"  # `reserve_for_payout` is only the hold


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
    return abs(Decimal(texto)) if texto else Decimal(0)


def _fecha(valor: Any) -> datetime:
    momento = valor if isinstance(valor, datetime) else datetime.fromisoformat(str(valor).strip())
    if momento.tzinfo is None:
        raise ValueError("date without its time zone")
    return momento


def leer(contenido: bytes) -> tuple[list[str], list[Fila]]:
    """The file's columns, and its rows that are money of an operation (the balance and total lines have no id)."""
    try:
        celdas = _celdas(contenido)
        columnas = [(_texto(c) or "").upper() for c in next(celdas, [])]
        fecha = next((c for c in FECHAS if c in columnas), None)
        faltan = [c for c in OBLIGATORIAS if c not in columnas] + ([] if fecha else [FECHAS[0]])
        if faltan:
            raise MpError(f"El informe vino sin estas columnas: {', '.join(faltan)}")
        filas = []
        for fila in celdas:
            valores = dict(zip(columnas, fila))
            mp_id = _texto(valores.get("SOURCE_ID"))
            if mp_id is None or not _texto(valores.get(fecha)):
                continue
            filas.append(
                Fila(
                    fecha=_fecha(valores[fecha]),
                    mp_id=mp_id,
                    descripcion=(_texto(valores["DESCRIPTION"]) or "").lower(),
                    credito=_importe(valores["NET_CREDIT_AMOUNT"]),
                    debito=_importe(valores["NET_DEBIT_AMOUNT"]),
                    referencia=_texto(valores.get(REFERENCIA)),
                    destino=_texto(valores.get(DESTINO)),
                    pagador=_texto(valores.get(PAGADOR)),
                )
            )
        return [c for c in columnas if c], filas
    except MpError:
        raise
    except (ValueError, InvalidOperation, KeyError, OSError, BadZipFile, csv.Error) as exc:
        # The text of the error could carry a cell of the file: only its type.
        raise MpError(f"No se pudo leer el informe ({type(exc).__name__})") from None
