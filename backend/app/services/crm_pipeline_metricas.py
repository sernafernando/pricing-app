"""CRM D4b PR 6 (handoffs/crm-d4-plan.md §3.3 and §8b): close rate and funnel per seller and creation month.

The month is the opportunity's creation month in Buenos Aires (the sheet's "mes", the list's `mes` filter): a cohort
reading, so a month's close rate keeps moving while its opportunities close. Each opportunity counts in its current
stage, whose `resultado` makes it open, won or lost. Read at request time, nothing stored; two queries (stages, then
the opportunities of the range with their seller) whatever the number of sellers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timezone
from decimal import Decimal
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.crm_oportunidades import CrmOportunidad
from app.models.usuario import Usuario
from app.services.crm_oportunidades import etapas, mes_en_utc

MAX_MESES = 12
CIEN = Decimal(100)


class RangoInvalido(ValueError):
    pass


@dataclass
class Conteo:
    total: int = 0
    abiertas: int = 0
    ganadas: int = 0
    perdidas: int = 0
    monto_total: Decimal = Decimal(0)
    monto_ganado: Decimal = Decimal(0)
    monto_ponderado_abierto: Decimal = Decimal(0)
    # etapa_id -> [count, amount]
    etapas: Dict[int, list] = field(default_factory=dict)

    def sumar(self, resultado: str, etapa_id: int, monto: Decimal, probabilidad: int) -> None:
        self.total += 1
        self.monto_total += monto
        if resultado == "ganada":
            self.ganadas += 1
            self.monto_ganado += monto
        elif resultado == "perdida":
            self.perdidas += 1
        else:
            self.abiertas += 1
            self.monto_ponderado_abierto += monto * probabilidad / CIEN
        celda = self.etapas.setdefault(etapa_id, [0, Decimal(0)])
        celda[0] += 1
        celda[1] += monto

    @property
    def tasa_cierre(self) -> Optional[float]:
        """Won over closed (won + lost); None with nothing closed, so an open month never reads as 0 %."""
        cerradas = self.ganadas + self.perdidas
        return self.ganadas / cerradas if cerradas else None


def _meses(desde: str, hasta: str) -> int:
    (a1, m1), (a2, m2) = ((int(x) for x in mes.split("-")) for mes in (desde, hasta))
    return (a2 - a1) * 12 + (m2 - m1) + 1


def metricas(db: Session, desde: str, hasta: str, usuario_id: Optional[int]) -> dict:
    """Per seller and month between `desde` and `hasta` (YYYY-MM, both included, at most MAX_MESES months), and per month
    the total over the rows returned; `usuario_id` None = every seller, so that total is the team's."""
    n = _meses(desde, hasta)
    if n < 1:
        raise RangoInvalido("`desde` no puede ser posterior a `hasta`")
    if n > MAX_MESES:
        raise RangoInvalido(f"El rango no puede superar {MAX_MESES} meses")
    lista = etapas(db)
    orden = {e.id: i for i, e in enumerate(lista)}
    resultado = {e.id: e.resultado for e in lista}
    inicio, _ = mes_en_utc(desde)
    _, fin = mes_en_utc(hasta)
    O = CrmOportunidad  # noqa: N806, E741 -- the module's table alias, as in crm_oportunidades
    consulta = (
        select(O.usuario_id, Usuario.nombre, O.creado_at, O.etapa_id, O.monto_estimado, O.probabilidad)
        .outerjoin(Usuario, Usuario.id == O.usuario_id)
        .where(O.creado_at >= inicio, O.creado_at < fin)
    )
    if usuario_id is not None:
        consulta = consulta.where(O.usuario_id == usuario_id)
    zona = ZoneInfo(BUSINESS_TIMEZONE)
    filas: Dict[Tuple[int, str], Conteo] = defaultdict(Conteo)
    totales: Dict[str, Conteo] = defaultdict(Conteo)
    nombres: Dict[int, str] = {}
    for uid, nombre, creado, etapa_id, monto, probabilidad in db.execute(consulta):
        if creado.tzinfo is None:  # SQLite hands back naive UTC
            creado = creado.replace(tzinfo=timezone.utc)
        mes = creado.astimezone(zona).strftime("%Y-%m")
        nombres[uid] = nombre or f"Usuario {uid}"
        args = (resultado[etapa_id], etapa_id, Decimal(monto), probabilidad)
        filas[(uid, mes)].sumar(*args)
        totales[mes].sumar(*args)

    def salida(conteo: Conteo, **clave) -> dict:
        por_etapa = sorted(conteo.etapas.items(), key=lambda kv: orden.get(kv[0], len(orden)))
        return {
            **clave,
            "total": conteo.total,
            "abiertas": conteo.abiertas,
            "ganadas": conteo.ganadas,
            "perdidas": conteo.perdidas,
            "tasa_cierre": conteo.tasa_cierre,
            "monto_total": conteo.monto_total,
            "monto_ganado": conteo.monto_ganado,
            "monto_ponderado_abierto": conteo.monto_ponderado_abierto.quantize(Decimal("0.01")),
            "por_etapa": [{"etapa_id": e, "cantidad": c, "monto": m} for e, (c, m) in por_etapa],
        }

    return {
        "desde": desde,
        "hasta": hasta,
        "etapas": lista,
        "filas": [
            salida(c, usuario_id=uid, vendedor=nombres[uid], mes=mes)
            for (uid, mes), c in sorted(filas.items(), key=lambda kv: (kv[0][1], nombres[kv[0][0]].lower()))
        ],
        "totales": [salida(c, mes=mes) for mes, c in sorted(totales.items())],
    }
