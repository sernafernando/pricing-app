"""The calls of Mi día and the team's activity: the real calls of the Anura log (`anura.registro`), one each whatever
Anura's records. Owner 23/12, after measuring it: a call counts for who took or made it; an internal one, for EACH
participant who has a user (both took part), and once in any total over people (`Llamada.cuentas`).

A class (`crm_clasificaciones`) is saved on one leg, the one of whom the call counts for, so both ends of an internal
call have their own. A class already saved on any other leg is neither lost nor moved: that leg stays on its seller's
day with its class, which still counts, but adds no call (`suma` False). A leg that could not be joined adds no call
either, as in the log."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Collection, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada
from app.models.crm_clasificacion import CrmClasificacion
from app.services.anura import registro


@dataclass(frozen=True)
class LlamadaDelDia:
    """A call as an item of one person's day."""

    id: int  # their leg's `anura_llamadas.id`: what the class is saved on
    fecha: datetime
    direccion: str
    numero: Optional[str]
    atendida: bool
    suma: bool  # adds one to the day's calls
    clase: Optional[CrmClasificacion]


@dataclass(frozen=True)
class Llamada:
    fila: registro.Fila
    clases: dict[int, CrmClasificacion]  # by leg

    @property
    def fecha(self) -> datetime:
        return self.fila.fecha

    @property
    def suma(self) -> bool:
        return not self.fila.suelta

    @property
    def _participantes(self) -> list[Any]:
        """The legs of whom the call counts for: both ends of an internal one, else who took or made it."""
        return self.fila.partes if self.fila.direccion == registro.INTERNA else [self.fila.propia]

    @property
    def cuentas(self) -> set[Optional[int]]:
        """The extensions it counts for."""
        return {registro.cuenta_de(leg) for leg in self._participantes}

    @property
    def todas_las_cuentas(self) -> set[Optional[int]]:
        return {registro.cuenta_de(leg) for leg in self.fila.partes}

    def entrante_a(self, linea: str) -> bool:
        """Whether it is an incoming call registered on the account named `linea` (lowercase)."""
        return any(leg.direccion == "IN" and (leg.cuenta_nombre or "").lower() == linea for leg in self._participantes)

    def items(self, cuentas: Collection[int]) -> list[LlamadaDelDia]:
        """What this call puts on the day of the person who holds `cuentas`: one item, also when both ends are
        theirs, plus any other of their legs that already had a class."""
        suyas = [leg for leg in self.fila.partes if registro.cuenta_de(leg) in cuentas]
        propias = [leg for leg in suyas if leg in self._participantes]
        principal = next((leg for leg in propias if leg.id in self.clases), propias[0] if propias else None)
        return [
            LlamadaDelDia(
                id=leg.id,
                fecha=self.fila.fecha,
                direccion=leg.direccion,
                numero=self.fila.numero,
                atendida=self.fila.resultado == registro.ATENDIDA,
                suma=leg is principal and self.suma,
                clase=self.clases.get(leg.id),
            )
            for leg in suyas
            if leg is principal or leg.id in self.clases
        ]


def leer(db: Session, inicio: datetime, fin: datetime) -> list[Llamada]:
    """Every call that starts in [inicio, fin), oldest first."""
    filas = registro.entre(db, inicio, fin)
    clases = {
        c.anura_llamada_id: c
        for c in db.scalars(
            select(CrmClasificacion)
            .join(AnuraLlamada, AnuraLlamada.id == CrmClasificacion.anura_llamada_id)
            .where(AnuraLlamada.fecha >= inicio - registro.MARGEN, AnuraLlamada.fecha < fin + registro.MARGEN)
        )
    }
    return [
        Llamada(f, {leg.id: clases[leg.id] for leg in f.partes if leg.id in clases})
        for f in sorted(filas, key=lambda f: (f.fecha, f.propia.id))
    ]
