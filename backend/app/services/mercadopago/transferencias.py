"""Transfers of the company's Mercado Pago account between two dates: received ones read live, sent ones from the
reports we hold. What Mercado Pago does not say is "no disponible", never guessed."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models.mercadopago import LISTO, MpTransferencia
from app.services.mercadopago import informes
from app.services.mercadopago.columnas import DESTINO, REFERENCIA, RESERVADAS
from app.services.mercadopago.cliente import MpCliente, MpError

NO_DISPONIBLE = "no disponible"  # Mercado Pago does not give it to us
SIN_DATO = "sin dato"  # it does, but came empty
_REFERENCIAS = ("bank_transfer_id", "e2e_id", "transaction_id")
AVISOS = (
    "El día es el de Mercado Pago: el banco puede haberla acreditado otro día.",
    "Mercado Pago no informa el nombre de quien recibe una enviada, ni si la cuenta es propia. Una transferencia a "
    "otra cuenta de Mercado Pago puede no figurar entre las enviadas.",
    "Una recibida desde otra cuenta de Mercado Pago no figura: llega con el mismo tipo que las bonificaciones de "
    "Mercado Libre.",
)


def _buscar(dato: Any, clave: str) -> str | None:
    """The first value under that key, at any depth: Mercado Pago does not document where it comes."""
    if isinstance(dato, dict):
        if dato.get(clave) not in (None, ""):
            return str(dato[clave])
        dato = list(dato.values())
    if isinstance(dato, list):
        return next((v for v in (_buscar(d, clave) for d in dato) if v), None)
    return None


def _cuenta(numero: str | None) -> str:
    if not numero:
        return SIN_DATO
    return f"termina en {numero[-4:]}" if len(numero) > 4 else "****"


def _recibidas(cliente: MpCliente, desde: datetime, hasta: datetime) -> list[dict[str, Any]]:
    filas = []
    for pago in cliente.recibidas(desde, hasta):
        try:
            filas.append(
                {
                    "sentido": "recibida",
                    "fecha": datetime.fromisoformat(pago["date_created"]).astimezone(informes.AR),
                    "importe": Decimal(str(pago["transaction_amount"])),
                    "moneda": pago.get("currency_id") or SIN_DATO,
                    "mp_id": str(pago["id"]),
                    "estado": "acreditada" if pago.get("status") == "approved" else f"{pago.get('status') or SIN_DATO}",
                    "contraparte": NO_DISPONIBLE,
                    "referencias": {c: v for c in _REFERENCIAS if (v := _buscar(pago, c))},
                    "cuenta_destino": None,
                }
            )
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise MpError("Mercado Pago contestó algo que no se pudo leer") from exc
    return filas


def _otros(fila: MpTransferencia) -> dict[str, str]:
    return {columna: valor or SIN_DATO for columna, valor in (fila.otros or {}).items()}


def _nombres(db: Session, filas: list[dict[str, Any]]) -> None:
    ids = [f["mp_id"] for f in filas]
    if not ids:
        return
    guardadas = {
        guardada.mp_id: guardada
        for guardada in db.query(MpTransferencia)
        .filter(MpTransferencia.sentido == "recibida", MpTransferencia.mp_id.in_(ids))
        .order_by(MpTransferencia.id)
    }
    nombres = dict(
        db.query(MpTransferencia.mp_id, MpTransferencia.contraparte)
        .filter(
            MpTransferencia.sentido == "recibida",
            MpTransferencia.mp_id.in_(ids),
            MpTransferencia.contraparte.isnot(None),  # a later report without the name never hides it
        )
        .order_by(MpTransferencia.id)
        .all()
    )
    for fila in filas:
        guardada = guardadas.get(fila["mp_id"])
        if guardada:
            fila.update(contraparte=nombres.get(fila["mp_id"], NO_DISPONIBLE), otros=_otros(guardada))


def _enviadas(db: Session, cobertura: list[informes.Dia]) -> list[dict[str, Any]]:
    filas = []
    for fila, informe in informes.enviadas(db, cobertura):
        columnas = informe.columnas or []
        filas.append(
            {
                "sentido": "enviada",
                "fecha": informes.con_zona(fila.fecha_at).astimezone(informes.AR),
                "importe": Decimal(fila.importe),
                "moneda": fila.moneda or SIN_DATO,
                "mp_id": fila.mp_id,
                "estado": "devuelta" if fila.devuelta else "enviada",
                "contraparte": NO_DISPONIBLE,
                "referencias": {"external_reference": fila.referencia or SIN_DATO} if REFERENCIA in columnas else {},
                "cuenta_destino": _cuenta(fila.destino) if DESTINO in columnas else NO_DISPONIBLE,
                "otros": _otros(fila),
            }
        )
    return filas


def _totales(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per direction, state and currency: a returned or a not credited one never adds to the good ones."""
    grupos: dict[tuple[str, str, str], list[Decimal]] = {}
    for fila in filas:
        grupos.setdefault((fila["sentido"], fila["estado"], fila["moneda"]), []).append(fila["importe"])
    return [
        {"sentido": s, "estado": e, "moneda": m, "cantidad": len(importes), "importe": sum(importes)}
        for (s, e, m), importes in sorted(grupos.items())
    ]


def consultar(
    db: Session,
    desde: date,
    hasta: date,
    sentido: str,
    importe: Decimal | None,
    operacion: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    informes.validar_rango(desde, hasta)
    momento = informes.ahora()
    filas: list[dict[str, Any]] = []
    avisos = list(AVISOS)
    recibidas = enviadas = None
    if sentido != "enviadas":
        inicio = max(informes.inicio(desde), momento - informes.HISTORIA_RECIBIDAS)
        fin = min(informes.fin(hasta), momento)
        recibidas = {"estado": LISTO, "motivo": None, "datos_desde": inicio, "datos_hasta": fin}
        if inicio > informes.inicio(desde):
            avisos.append("Mercado Pago solo informa las recibidas del último año.")
        if inicio > fin:
            recibidas.update(estado=NO_DISPONIBLE, datos_desde=None, datos_hasta=None)
        else:
            db.commit()  # the connection goes back to the pool while Mercado Pago answers
            try:
                with MpCliente() as cliente:
                    propias = _recibidas(cliente, inicio, fin)
                _nombres(db, propias)
                filas += propias
            except MpError as exc:
                if sentido == "recibidas":
                    raise
                recibidas.update(estado="fallo", motivo=str(exc), datos_desde=None, datos_hasta=None)
                avisos.append("Las recibidas no se pudieron leer: no están en la lista ni en los totales.")
    if sentido != "recibidas":
        cobertura = informes.dias(db, desde, hasta)
        filas += _enviadas(db, cobertura)
        listos = [d.fecha for d in cobertura if d.estado == LISTO]
        enviadas = {
            "completas": len(listos) == len(cobertura),
            "datos_hasta": max(listos, default=None),
            "completables": any(d.completable for d in cobertura),
            "tramos": informes.tramos(cobertura),
        }
        reservadas = {c for d in cobertura if d.estado == LISTO for c in d.informe.columnas or []} & RESERVADAS
        if reservadas:
            avisos.append(
                "El informe trae columnas con datos personales que no se guardan ni se muestran: "
                f"{', '.join(sorted(reservadas))}."
            )
        if not enviadas["completas"]:
            avisos.append("Faltan días de las enviadas (ver tramos): los totales no los incluyen.")
    if importe is not None:
        filas = [f for f in filas if f["importe"] == abs(importe)]
    if operacion:
        buscada = operacion.strip()
        filas = [f for f in filas if buscada == f["mp_id"] or buscada in f["referencias"].values()]
    filas.sort(key=lambda f: (f["fecha"], f["mp_id"]), reverse=True)
    return {
        "desde": desde,
        "hasta": hasta,
        "movimientos": filas[offset : offset + limit],
        "total": len(filas),
        "limit": limit,
        "offset": offset,
        "totales": _totales(filas),
        "recibidas": recibidas,
        "enviadas": enviadas,
        "avisos": avisos,
    }
