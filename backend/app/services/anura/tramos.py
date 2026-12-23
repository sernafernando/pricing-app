"""One real call from Anura's legs (owner 23/12: "one real call = one row"). Read-time only: the stored rows are never
changed.

Anura writes one record per leg (measured on 90 days of our own table, gbs 23/12):
- interno to interno: 2 legs, an OUT of the caller and an IN of the called one, dialed together with the same duration.
- a call the Preatendedor passes on: 3 legs, its IN (the entry), its OUT when the menu ends, and the IN of the group or
  interno, dialed together with that OUT, with its duration and the entry's number.

Legs are joined only when a single combination fits them. The closest fit (same second, same duration) is tried first,
then a looser one; two calls that fit each other's legs equally well are never guessed: those legs stay on their own,
marked `suelta`."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, Optional

PREATENDEDOR = "preatendedor"
# (dialed together within, same duration within, the menu ends within), in seconds: closest fit first.
HOLGURAS = ((1, 0, 2), (5, 3, 5))
MAX_MENU = timedelta(minutes=15)  # the longest menu an entry is looked back for
MARGEN = timedelta(hours=1)  # how far around a period its calls' other legs are read


@dataclass(frozen=True)
class Tramo:
    """One stored leg, as `anura_llamadas` keeps it, with its account's type."""

    anura_id: int
    fecha: datetime
    entrante: bool
    numero: Optional[str]
    duracion: int
    cuenta_id: Optional[int]
    tipo: str = ""  # lowercase `anura_cuentas.tipo`

    @property
    def fin(self) -> datetime:
        return self.fecha + timedelta(seconds=self.duracion)

    @property
    def preatendedor(self) -> bool:
        return self.tipo == PREATENDEDOR


@dataclass(frozen=True)
class Union:
    """The legs of one call: `entrada` the Preatendedor's IN, `salida` the OUT (the Preatendedor's transfer or the
    calling interno), `destino` the IN that took it. A plain call has one."""

    entrada: Optional[Tramo] = None
    salida: Optional[Tramo] = None
    destino: Optional[Tramo] = None
    suelta: bool = False  # a leg of a longer call whose other legs could not be told for sure

    @property
    def tramos(self) -> tuple[Tramo, ...]:
        return tuple(t for t in (self.entrada, self.salida, self.destino) if t is not None)

    @property
    def interna(self) -> bool:
        return self.entrada is None and self.salida is not None and self.destino is not None


def _segundos(a: datetime, b: datetime) -> float:
    return abs((a - b).total_seconds())


class _Unidor:
    def __init__(self, tramos: Iterable[Tramo]) -> None:
        self.tramos = sorted({t.anura_id: t for t in tramos}.values(), key=lambda t: (t.fecha, t.anura_id))
        self.entradas = [t for t in self.tramos if t.entrante and t.preatendedor]
        self.destinos = [t for t in self.tramos if t.entrante and not t.preatendedor]
        self.salidas = [t for t in self.tramos if not t.entrante and t.numero is None]
        self._inicio_entradas = [t.fecha for t in self.entradas]
        self._inicio_destinos = [t.fecha for t in self.destinos]
        self.usados: set[int] = set()
        self.dudosos: set[int] = set()
        self.uniones: list[Union] = []

    def _libres(self, tramos: list[Tramo], inicios: list[datetime], desde: datetime, hasta: datetime) -> list[Tramo]:
        rango = tramos[bisect_left(inicios, desde) : bisect_right(inicios, hasta)]
        return [t for t in rango if t.anura_id not in self.usados]

    def _entradas_de(self, siguiente: Tramo, fin: int) -> list[Tramo]:
        """The entries whose menu ends when `siguiente` starts."""
        candidatas = self._libres(
            self.entradas, self._inicio_entradas, siguiente.fecha - MAX_MENU, siguiente.fecha + timedelta(seconds=1)
        )
        return [e for e in candidatas if _segundos(e.fin, siguiente.fecha) <= fin]

    def _destinos_de(self, salida: Tramo, juntos: int, duracion: int) -> list[Tramo]:
        margen = timedelta(seconds=juntos)
        return [
            d
            for d in self._libres(self.destinos, self._inicio_destinos, salida.fecha - margen, salida.fecha + margen)
            if abs(d.duracion - salida.duracion) <= duracion and d.cuenta_id != salida.cuenta_id
        ]

    def _candidatas(self, juntos: int, duracion: int, fin: int) -> list[Union]:
        """Every whole call (3 legs through the Preatendedor, 2 between internos) the free legs could form."""
        out: list[Union] = []
        for salida in self.salidas:
            if salida.anura_id in self.usados:
                continue
            destinos = self._destinos_de(salida, juntos, duracion)
            if salida.preatendedor:
                entradas = [e for e in self._entradas_de(salida, fin) if e.cuenta_id == salida.cuenta_id]
                out += [Union(e, salida, d) for e in entradas for d in destinos if d.numero == e.numero]
            else:
                out += [Union(None, salida, d) for d in destinos if d.numero is None]
        return out

    def _entrada_y_destino(self, fin: int) -> list[Union]:
        """What is left: an entry and its destination, with the same number."""
        return [
            Union(e, None, d)
            for d in self.destinos
            if d.anura_id not in self.usados and d.numero is not None
            for e in self._entradas_de(d, fin)
            if e.numero == d.numero
        ]

    def _entrada_y_salida(self, fin: int) -> list[Union]:
        """An entry and its transfer alone. When a leg that rang with the transfer is still free, it may be its
        destination: then the call is marked too."""
        juntos = timedelta(seconds=HOLGURAS[-1][0])
        return [
            Union(
                e,
                s,
                None,
                suelta=bool(self._libres(self.destinos, self._inicio_destinos, s.fecha - juntos, s.fecha + juntos)),
            )
            for s in self.salidas
            if s.preatendedor and s.anura_id not in self.usados
            for e in self._entradas_de(s, fin)
            if e.cuenta_id == s.cuenta_id
        ]

    def _tomar(self, candidatas: list[Union]) -> bool:
        """Keep the candidates none of whose legs fits another one. True when any was kept."""
        veces = Counter(t.anura_id for u in candidatas for t in u.tramos)
        alguna = False
        for u in candidatas:
            ids = [t.anura_id for t in u.tramos]
            if all(veces[i] == 1 for i in ids):
                self.usados.update(ids)
                self.uniones.append(u)
                alguna = True
            else:
                # Every leg of a contested candidate is doubtful, not only the shared one; a later pass may settle it.
                self.dudosos.update(ids)
        return alguna

    def unir(self) -> list[Union]:
        for juntos, duracion, fin in HOLGURAS:
            while self._tomar(self._candidatas(juntos, duracion, fin)):
                pass
        for parciales in (self._entrada_y_destino, self._entrada_y_salida):
            for _, _, fin in HOLGURAS:
                while self._tomar(parciales(fin)):
                    pass
        for t in self.tramos:
            if t.anura_id in self.usados:
                continue
            # A leg without a number that is not an entry, or the Preatendedor's own transfer, is always part of a
            # longer call; any other leg is a call of its own unless it fitted more than one.
            parte = t.numero is None and not (t.entrante and t.preatendedor)
            campo = "entrada" if t.entrante and t.preatendedor else "destino" if t.entrante else "salida"
            self.uniones.append(Union(**{campo: t}, suelta=parte or t.anura_id in self.dudosos))
        return self.uniones


def unir(tramos: Iterable[Tramo]) -> list[Union]:
    """The real calls the legs form. Every leg is in exactly one of them."""
    return _Unidor(tramos).unir()
