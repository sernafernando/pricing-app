"""The full call log: the "Llamadas" screen (owner 23/12). Every call Anura reports, with or without a customer, one
row per real call: `tramos` joins the legs Anura writes for one.

- Who: the person whose legajo holds the interno that talked (or called); without one, the interno's or group's name in
  Anura. Never empty.
- Other side: the customers whose phone it is (the exact normalized number, as `contacto_cliente`), else the number,
  the other interno, or that the caller hid it.
- Result: `atendida` only when people talked. Anura also reports as answered a call that only heard the menu or left a
  voicemail: those are `menu` and `buzon`, and their seconds are never talk time.
- Talk and recording are those of the leg that talked, never the sum of the legs. The wait is the rest: the menu and
  the ringing (Anura's record has no ringing time of its own).

The legs of the period are joined, filtered and added up in memory: about 35 calls a day, 46,000 in three and a half
years.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Iterable, Optional

from sqlalchemy import Text, and_, func, literal_column, or_, select, text
from sqlalchemy.orm import Session

from app.models.anura import AnuraControlDiario, AnuraCuenta, AnuraLlamada, AnuraSyncEstado
from app.models.cliente_contacto import ClienteContacto
from app.models.rrhh_empleado import RRHHEmpleado, RRHHEmpleadoInterno
from app.models.tb_customer import CELLPHONE_LAST_6, PHONE1_LAST_6, SEVERAL_PHONES, TBCustomer
from app.services import telefonos
from app.services.anura import tramos
from app.services.anura.tramos import MARGEN
from app.services.anura.llamadas import ART, SOLO_BUZON, atendida
from app.services.cliente_contacto import COMP_ID
from app.services.clientes_busqueda import condicion_busqueda

CADA_MINUTOS = 5  # the `anura.llamadas` handler's cadence (pinned by a test)
DIAS_CONTROL = 30
# Three missed runs: the worker, Anura or its access stopped.
DETENIDA = timedelta(minutes=3 * CADA_MINUTOS)
ENTRANTE, SALIENTE, INTERNA = "entrante", "saliente", "interna"
ATENDIDA, PERDIDA, BUZON, MENU = "atendida", "perdida", "buzon", "menu"
SOLO_MENU = "IVR"
# An account of these types is not one person's: it cannot be linked to a legajo from the log.
TIPOS_COMPARTIDOS = {"grupo", tramos.PREATENDEDOR, "voicemail"}
# Below this many numbers the customers are looked up by number; above it every phone is read once.
MAX_NUMEROS_REGEX = 200


class RegistroError(Exception):
    """A request the log refuses (422)."""


@dataclass(frozen=True)
class Filtro:
    desde: date
    hasta: date
    direccion: Optional[str] = None
    quien: Optional[str] = None  # `p<empleado_id>` or `c<anura_cuenta_id>`, as `opciones_quien` lists them
    resultado: Optional[str] = None
    q: Optional[str] = None
    minimo_seg: int = 0
    grabada: bool = False


@dataclass
class Fila:
    anura_id: int  # the leg that talked: the one to play
    fecha: datetime
    direccion: str
    resultado: str
    quien: str
    es_persona: bool
    cuenta_id: Optional[int]
    vinculable: bool
    linea: Optional[str]
    recorrido: list[str]
    numero: Optional[str]
    otra_punta: Optional[str]
    hablado_seg: int
    espera_seg: int
    grabada: bool
    suelta: bool
    cuentas: set[int] = field(repr=False)  # every account the call went through
    tramos: set[int] = field(repr=False)  # the Anura ids it joins
    partes: list[Any] = field(repr=False)  # the stored legs, in order
    propia: Any = field(repr=False)  # the leg of `quien`
    clientes: list[dict[str, Any]] = field(default_factory=list)


ORDENES: dict[str, Callable[[Fila], Any]] = {
    "fecha": lambda f: f.fecha,
    "hablado": lambda f: f.hablado_seg,
    "espera": lambda f: f.espera_seg,
}


def hoy() -> date:
    return datetime.now(ART).date()


def _inicio(dia: date) -> datetime:
    return datetime.combine(dia, time.min, tzinfo=ART).astimezone(UTC)


def _utc(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def etiqueta(nombre: Optional[str], extension: Optional[str]) -> Optional[str]:
    if nombre and extension and nombre != extension:
        return f"{nombre} (ext. {extension})"
    return nombre or (f"Interno {extension}" if extension else None)


# --- customers by number ----------------------------------------------------------------------------------------


def _patron(numero: str) -> str:
    """The number's last 6 digits with anything but a digit between them: every written form of the phone holds them
    (the `15` of an old mobile goes before), and `telefonos.numeros` then decides."""
    return r"[^0-9]*".join(numero[-6:])


def _gbp_con(db: Session, buscados: set[str], patron: str) -> Any:
    """The GBP customers that may hold one of the numbers. On PostgreSQL through the indexes of `TBCustomer`, never a
    scan of its 415,000 rows; the unit tests' SQLite has no `regexp_replace`."""
    con_patron = or_(TBCustomer.cust_phone1.regexp_match(patron), TBCustomer.cust_cellphone.regexp_match(patron))
    if db.get_bind().dialect.name != "postgresql":
        return con_patron
    finales = sorted({n[-6:] for n in buscados})
    return or_(
        literal_column(PHONE1_LAST_6, Text).in_(finales),
        literal_column(CELLPHONE_LAST_6, Text).in_(finales),
        and_(text(SEVERAL_PHONES), con_patron),
    )


def _telefonos(db: Session, condicion_gbp: Any = None, condicion_propia: Any = None) -> Iterable[tuple[int, str]]:
    """(customer, normalized number) of GBP's phones and ours, narrowed by the conditions."""
    gbp = select(TBCustomer.cust_id, TBCustomer.cust_phone1, TBCustomer.cust_cellphone).where(
        TBCustomer.comp_id == COMP_ID, or_(TBCustomer.cust_phone1.isnot(None), TBCustomer.cust_cellphone.isnot(None))
    )
    propios = select(ClienteContacto.cust_id, ClienteContacto.valor).where(
        ClienteContacto.tipo == "telefono", ClienteContacto.borrado_at.is_(None)
    )
    if condicion_gbp is not None:
        gbp = gbp.where(condicion_gbp)
    if condicion_propia is not None:
        propios = propios.where(condicion_propia)
    for cust_id, *campos in [*db.execute(gbp), *db.execute(propios)]:
        for campo in campos:
            for numero in telefonos.numeros(campo):
                yield cust_id, numero


def clientes_de(db: Session, numeros: Iterable[Optional[str]]) -> dict[str, list[dict[str, Any]]]:
    """The customers of each number (`{cust_id, nombre}`, by code), linked like the customer panel does."""
    buscados = {n for n in numeros if n}
    if not buscados:
        return {}
    condiciones: tuple[Any, Any] = (None, None)
    if len(buscados) <= MAX_NUMEROS_REGEX:
        patron = "|".join(sorted({_patron(n) for n in buscados}))
        condiciones = (_gbp_con(db, buscados, patron), ClienteContacto.valor.regexp_match(patron))
    duenos: dict[str, set[int]] = {}
    for cust_id, numero in _telefonos(db, *condiciones):
        if numero in buscados:
            duenos.setdefault(numero, set()).add(cust_id)
    ids = {c for cs in duenos.values() for c in cs}
    nombres: dict[int, str] = {}
    pendientes = sorted(ids)
    for i in range(0, len(pendientes), 1000):
        nombres.update(
            db.execute(
                select(TBCustomer.cust_id, TBCustomer.cust_name).where(
                    TBCustomer.comp_id == COMP_ID, TBCustomer.cust_id.in_(pendientes[i : i + 1000])
                )
            )
            .tuples()
            .all()
        )
    return {
        n: [{"cust_id": c, "nombre": (nombres.get(c) or "").strip() or f"Cliente {c}"} for c in sorted(cs)]
        for n, cs in duenos.items()
    }


# --- the calls --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Quien:
    nombre: str
    es_persona: bool
    cuenta_id: Optional[int]
    vinculable: bool


class _Lector:
    """Turns the joined legs into rows, with the accounts' names and the people who hold them read once."""

    def __init__(self, db: Session) -> None:
        self.cuentas = {c.id: c for c in db.scalars(select(AnuraCuenta))}
        self.personas = {
            cuenta: " ".join(p for p in ((nombre or "").strip(), (apellido or "").strip()) if p)
            for cuenta, nombre, apellido in db.execute(
                select(RRHHEmpleadoInterno.anura_cuenta_id, RRHHEmpleado.nombre, RRHHEmpleado.apellido).join(
                    RRHHEmpleado, RRHHEmpleado.id == RRHHEmpleadoInterno.empleado_id
                )
            )
        }
        self.crudas: dict[int, Any] = {}

    def llamadas(self, db: Session, desde: datetime, hasta: datetime) -> list[Fila]:
        """The calls that start in [desde, hasta). Their legs are read a little around it, so one that crosses the
        edge is whole."""
        L = AnuraLlamada
        filas = self.unir(db, (L.fecha >= desde - MARGEN) & (L.fecha < hasta + MARGEN))
        return [f for f in filas if desde <= f.fecha < hasta]

    def unir(self, db: Session, condicion: Any) -> list[Fila]:
        """The calls the legs that meet `condicion` form."""
        L = AnuraLlamada
        self.crudas = {
            r.anura_id: r
            for r in db.execute(
                select(
                    L.id,
                    L.anura_id,
                    L.fecha,
                    L.direccion,
                    L.numero_externo,
                    L.estado,
                    L.ultima_accion,
                    L.duracion_seg,
                    L.segundos_facturados,
                    L.cuenta_id,
                    L.cuenta_nombre,
                    L.cuenta_atendio_id,
                    L.grabada,
                ).where(condicion)
            )
        }
        legs = (
            tramos.Tramo(
                anura_id=r.anura_id,
                fecha=_utc(r.fecha),
                entrante=r.direccion == "IN",
                numero=r.numero_externo,
                duracion=r.duracion_seg,
                cuenta_id=r.cuenta_id,
                tipo=self._tipo(r.cuenta_id),
            )
            for r in self.crudas.values()
        )
        return [self._fila(u) for u in tramos.unir(legs)]

    def _tipo(self, cuenta_id: Optional[int]) -> str:
        cuenta = self.cuentas.get(cuenta_id)
        return ((cuenta.tipo if cuenta else None) or "").strip().lower()

    def _linea(self, r: Any) -> str:
        cuenta = self.cuentas.get(r.cuenta_id)
        return (cuenta.nombre if cuenta else None) or r.cuenta_nombre or "Sin línea informada"

    def _quien(self, r: Any) -> _Quien:
        """Who is on our side of a leg: the interno that answered it, else the one it was made from or rang on."""
        cuenta_id = cuenta_de(r)
        persona = self.personas.get(cuenta_id)
        if persona:
            return _Quien(persona, True, cuenta_id, False)
        cuenta = self.cuentas.get(cuenta_id)
        nombre = (cuenta.nombre if cuenta else None) or self._linea(r)
        return _Quien(nombre, False, cuenta_id, cuenta is not None and self._tipo(cuenta_id) not in TIPOS_COMPARTIDOS)

    def _fila(self, u: tramos.Union) -> Fila:
        partes = [self.crudas[t.anura_id] for t in u.tramos]
        inicio = u.tramos[0].fecha
        # The leg that says how it ended: the one that took the call, else the last one known.
        final = partes[-1]
        resultado = _resultado(final)
        hablado = min(final.segundos_facturados, final.duracion_seg) if resultado == ATENDIDA else 0
        espera = int((_utc(final.fecha) - inicio).total_seconds()) + final.duracion_seg - hablado
        # In an internal call the caller is who and the called interno the other side; else who is who took or made it.
        quien, otro = self._quien(partes[0] if u.interna else final), self._quien(final)
        numero = next((r.numero_externo for r in partes if r.numero_externo), None)
        propia = partes[0] if u.interna else final  # the line of who the row shows
        cuenta = self.cuentas.get(propia.cuenta_id)
        # Both halves of a call may be recorded: the one that talked is played, else the one before it.
        audio = next((r for r in reversed(partes) if r.grabada), None)
        return Fila(
            anura_id=(audio or final).anura_id,
            fecha=inicio,
            direccion=INTERNA if u.interna else ENTRANTE if u.entrada or u.destino else SALIENTE,
            resultado=resultado,
            quien=quien.nombre,
            es_persona=quien.es_persona,
            cuenta_id=quien.cuenta_id,
            vinculable=quien.vinculable,
            linea=etiqueta(self._linea(propia), cuenta.extension if cuenta else None),
            recorrido=self._recorrido(u, partes),
            numero=numero,
            otra_punta=None if numero else otro.nombre if u.interna else _sin_numero(u),
            hablado_seg=hablado,
            espera_seg=max(espera, 0),
            grabada=audio is not None,
            suelta=u.suelta,
            cuentas={c for r in partes for c in (r.cuenta_id, r.cuenta_atendio_id) if c is not None},
            tramos={t.anura_id for t in u.tramos},
            partes=partes,
            propia=propia,
        )

    def _recorrido(self, u: tramos.Union, partes: list[Any]) -> list[str]:
        """The lines the call went through and who talked at the end, without repeating the same name in a row."""
        pasos: list[str] = []
        for r in partes:
            paso = [self._linea(r), self._quien(r).nombre] if r is partes[-1] or u.interna else [self._linea(r)]
            for nombre in paso:
                if not pasos or pasos[-1] != nombre:
                    pasos.append(nombre)
        return pasos


def cuenta_de(r: Any) -> Optional[int]:
    """The account a leg counts for: who answered it when Anura says so (a call through a group is answered by one
    extension), else the one that made it or it rang on."""
    return r.cuenta_atendio_id if r.cuenta_atendio_id is not None else r.cuenta_id


def _resultado(r: Any) -> str:
    accion = (r.ultima_accion or "").strip().upper()
    if accion == SOLO_BUZON:
        return BUZON
    if not atendida(r.estado, r.segundos_facturados, r.ultima_accion):
        return PERDIDA
    return MENU if accion == SOLO_MENU else ATENDIDA


def _sin_numero(u: tramos.Union) -> str:
    """Why a call has no number: an entry call without one hid it; for the rest Anura did not tell us."""
    return "Número privado" if u.entrada else "Sin número informado"


def entre(db: Session, inicio: datetime, fin: datetime) -> list[Fila]:
    """Every call that starts in [inicio, fin), as the log shows it."""
    return _Lector(db).llamadas(db, inicio, fin)


# The most legs of one call that carry its number: `tramos.Union.entrada` and `.destino` (its `salida` then has none).
TRAMOS_CON_NUMERO = 2


def de_numeros(db: Session, numeros: list[str], limite: int) -> list[Fila]:
    """The newest `limite` calls with these outside numbers, newest first, joined with the legs around each: the same
    calls the log shows."""
    L = AnuraLlamada
    momentos = db.scalars(
        select(L.fecha).where(L.numero_externo.in_(numeros)).order_by(L.fecha.desc()).limit(TRAMOS_CON_NUMERO * limite)
    )
    ventanas: list[tuple[datetime, datetime]] = []
    for m in sorted(_utc(m) for m in momentos):
        if ventanas and m - MARGEN <= ventanas[-1][1]:
            ventanas[-1] = (ventanas[-1][0], m + MARGEN)
        else:
            ventanas.append((m - MARGEN, m + MARGEN))
    if not ventanas:
        return []
    filas = _Lector(db).unir(db, or_(*(L.fecha.between(a, b) for a, b in ventanas)))
    return sorted((f for f in filas if f.numero in numeros), key=lambda f: (f.fecha, f.anura_id), reverse=True)[:limite]


def llamada_de(db: Session, anura_id: int) -> Optional[Fila]:
    """The whole call a recorded leg is part of, or None when there is no such recorded leg."""
    L = AnuraLlamada
    fecha = db.scalar(select(L.fecha).where(L.anura_id == anura_id, L.grabada.is_(True)))
    if fecha is None:
        return None
    cerca = entre(db, _utc(fecha) - tramos.MAX_MENU, _utc(fecha) + timedelta(seconds=1))
    return next((f for f in cerca if anura_id in f.tramos), None)


# --- the log ----------------------------------------------------------------------------------------------------


def _numeros_de_clientes(db: Session, q: str) -> set[str]:
    """The phones of the customers matching `q` with the Clientes search."""
    ids = select(TBCustomer.cust_id).where(TBCustomer.comp_id == COMP_ID, condicion_busqueda(q))
    return {n for _, n in _telefonos(db, TBCustomer.cust_id.in_(ids), ClienteContacto.cust_id.in_(ids))}


def _filtradas(db: Session, f: Filtro, ver_clientes: bool) -> list[Fila]:
    if f.desde > f.hasta:
        raise RegistroError("'desde' no puede ser posterior a 'hasta'")
    hasta = min(f.hasta, hoy())  # no call is in the future
    filas = _Lector(db).llamadas(db, _inicio(f.desde), _inicio(hasta + timedelta(days=1)))
    if f.direccion:
        filas = [x for x in filas if x.direccion == f.direccion]
    if f.resultado:
        filas = [x for x in filas if x.resultado == f.resultado]
    if f.minimo_seg:
        filas = [x for x in filas if x.hablado_seg >= f.minimo_seg]
    if f.grabada:
        filas = [x for x in filas if x.grabada]
    if f.quien:
        clase, ident = f.quien[0], int(f.quien[1:])
        cuentas = {ident}
        if clase == "p":
            cuentas = set(
                db.scalars(select(RRHHEmpleadoInterno.anura_cuenta_id).where(RRHHEmpleadoInterno.empleado_id == ident))
            )
        filas = [x for x in filas if x.cuentas & cuentas]
    q = (f.q or "").strip()
    if q:
        # Any part of a number (3 digits or more), or a customer (only for who may see customers).
        digitos = "" if re.search(r"[^\d\s()+\-./]", q) else telefonos.normalizar(q)
        numeros = _numeros_de_clientes(db, q) if ver_clientes and len(q) >= 3 else set()
        filas = [x for x in filas if x.numero and (x.numero in numeros or (len(digitos) >= 3 and digitos in x.numero))]
    return filas


def _con_clientes(db: Session, filas: list[Fila], ver_clientes: bool) -> list[Fila]:
    clientes = clientes_de(db, (f.numero for f in filas)) if ver_clientes else {}
    for f in filas:
        f.clientes = clientes.get(f.numero, [])
    return filas


def _totales(filas: list[Fila]) -> dict[str, int]:
    """The filter's totals. The legs that could not be joined are counted apart (`sueltas`), in no other figure: they
    are part of a call that may already be there."""
    llamadas = [f for f in filas if not f.suelta]
    cuantas = Counter(f.resultado for f in llamadas)
    hablado = sum(f.hablado_seg for f in llamadas)
    return {
        "llamadas": len(llamadas),
        "atendidas": cuantas[ATENDIDA],
        "perdidas": cuantas[PERDIDA],
        "buzon": cuantas[BUZON],
        "menu": cuantas[MENU],
        "sueltas": len(filas) - len(llamadas),
        "hablado_seg": hablado,
        "hablado_promedio_seg": round(hablado / cuantas[ATENDIDA]) if cuantas[ATENDIDA] else 0,
    }


def listar(
    db: Session, f: Filtro, *, orden: str, descendente: bool, limit: int, offset: int, ver_clientes: bool
) -> tuple[list[Fila], dict[str, int]]:
    """One page of the log and the totals of the whole filter."""
    filas = _filtradas(db, f, ver_clientes)
    totales = _totales(filas)
    filas.sort(key=lambda x: (x.fecha, x.anura_id), reverse=True)
    if orden != "fecha" or not descendente:
        filas.sort(key=ORDENES[orden], reverse=descendente)
    return _con_clientes(db, filas[offset : offset + limit], ver_clientes), totales


def exportar(db: Session, f: Filtro, *, ver_clientes: bool) -> list[Fila]:
    """Every call of the filter, newest first."""
    filas = sorted(_filtradas(db, f, ver_clientes), key=lambda x: (x.fecha, x.anura_id), reverse=True)
    return _con_clientes(db, filas, ver_clientes)


def opciones_quien(db: Session) -> list[dict[str, str]]:
    """The choices of the "Quién" filter: the people with an interno, then the lines and groups with calls that no
    legajo holds, each by name."""
    L = AnuraLlamada
    personas = db.execute(
        select(RRHHEmpleado.id, RRHHEmpleado.nombre, RRHHEmpleado.apellido)
        .where(RRHHEmpleado.id.in_(select(RRHHEmpleadoInterno.empleado_id)))
        .order_by(RRHHEmpleado.nombre, RRHHEmpleado.apellido)
    )
    out = [{"valor": f"p{i}", "nombre": f"{n} {a}".strip(), "tipo": "persona"} for i, n, a in personas]
    con_llamadas = {
        c: n
        for columna in (L.cuenta_atendio_id, L.cuenta_id)
        for c, n in db.execute(select(columna, func.max(L.cuenta_nombre)).where(columna.isnot(None)).group_by(columna))
    }
    de_legajos = set(db.scalars(select(RRHHEmpleadoInterno.anura_cuenta_id)))
    cuentas = {c.id: c for c in db.scalars(select(AnuraCuenta))}
    lineas = []
    for c, respaldo in con_llamadas.items():
        if c not in de_legajos:
            cuenta = cuentas.get(c)
            nombre = (cuenta.nombre if cuenta else None) or respaldo
            lineas.append((etiqueta(nombre, cuenta.extension if cuenta else None) or "Línea sin nombre", c))
    return out + [{"valor": f"c{c}", "nombre": n, "tipo": "linea"} for n, c in sorted(lineas)]


def grabada(db: Session, anura_id: int) -> Optional[list[int]]:
    """The customers of a recorded leg's call (maybe none), or None when there is no such recorded leg. The number is
    the whole call's: the leg that talked may not carry it."""
    llamada = llamada_de(db, anura_id)
    if llamada is None:
        return None
    return [c["cust_id"] for c in clientes_de(db, [llamada.numero]).get(llamada.numero, [])]


def actualizacion(db: Session) -> dict[str, Any]:
    """Up to when Anura was read, whether that reading stopped, how often it is, and the days of the last DIAS_CONTROL whose number of records is
    not the one in Anura's own report."""
    estado = db.get(AnuraSyncEstado, 1)
    hasta = estado.reconciliado_hasta if estado else None
    C = AnuraControlDiario
    diferencias = db.execute(
        select(C.dia, C.anura, C.nuestras)
        .where(C.listo, C.dia >= hoy() - timedelta(days=DIAS_CONTROL), C.anura.isnot(None), C.anura != C.nuestras)
        .order_by(C.dia.desc())
    )
    return {
        "leido_hasta": _utc(hasta) if hasta else None,
        "detenida": hasta is not None and datetime.now(UTC) - _utc(hasta) > DETENIDA,
        "cada_minutos": CADA_MINUTOS,
        "diferencias": [{"dia": d, "anura": a, "pricing": n} for d, a, n in diferencias],
    }
