"""GBP's customers into `tb_customer`: the two frequent reads and the weekly full (clientes-noche).

- `sincronizar_por_cambios` (every 15 minutes, `app.scripts.sync_customers_hybrid --minutes 30`): creations and edits,
  by GBP's last change.
- `sincronizar_por_numero` (every 5 minutes, the customers step of `sync_all_incremental`): creations, by number. It
  also brings a customer GBP saved without a last change.
- `sincronizar_completo` (Sundays, `sync_customers_hybrid` without arguments): every customer, by blocks of numbers.

No customer is skipped: each frequent read resumes from what IT read well, kept in its own `worker_job_state` row, with
an overlap, and never from what another job wrote. (Both start at 06:00; the by-number one used to resume from the
highest number held, which the other had just saved, and the whole night was lost.) A read that fails, comes empty or
brings a customer that cannot be saved does not move its cursor: the next run reads the same again.

Dates are GBP's own, in Argentina's time whatever the process's timezone is (the cron sets it, the worker runs in UTC).

What Pricing corrected is kept:
- the IVA condition lives in `cliente_condicion_iva`, which this module never touches;
- the contact data edited in Clientes stands field by field while GBP keeps the value it had (`clientes_correcciones`).
  A customer edited before those were kept keeps all of it until the full compares it with GBP.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import BUSINESS_TIMEZONE
from app.core.logging import get_logger
from app.models.tb_customer import TBCustomer
from app.models.worker_job_state import WorkerJobState
from app.services import clientes_condicion_iva, clientes_correcciones
from app.services.erp_worker_client import ERPWorkerClient
from app.services.gbp.lectura import LecturaGbpInvalida, filas_con_id

logger = get_logger(__name__)

# Customers lost or left behind BEFORE this moment (Argentina's time) are not repaired here: that waits for the owner.
# It is also where each read starts the first time it runs.
ARREGLO_DESDE = datetime(2026, 12, 23, 12, 0)

# `worker_job_state` rows. Not worker handler names: a handler's row is rewritten by the worker.
CURSOR_CAMBIOS = "clientes_gbp.por_cambios"
CURSOR_NUMERO = "clientes_gbp.por_numero"
# When this module saved for the first time, which is when the old sync stopped moving `updated_at`.
CORTE = "clientes_gbp.corte"
# When a full read every customer for the first time, so our copy holds what GBP has.
AL_DIA = "clientes_gbp.al_dia"

SOLAPE_NUMEROS = 200
LOTE_COMPLETO = 10_000
LOTE_GUARDADO = 500
# A read after a long outage brings many customers (a year of changes took 49 s).
TIMEOUT_SEGUNDOS = 120.0

_T = TBCustomer.__table__
_LARGOS = {c.name: c.type.length for c in _T.c if isinstance(c.type, String) and c.type.length}


@dataclass
class Resultado:
    nuevos: int = 0
    actualizados: int = 0
    # Customers Postgres refused (their numbers).
    rechazados: list[int] = field(default_factory=list)


class ClientesSinGuardar(RuntimeError):
    """Some customers could not be saved; the others were, and the cursor stays."""


def _ahora() -> datetime:
    return datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).replace(tzinfo=None)


def parse_datetime(value: Any) -> Optional[datetime]:
    """A GBP date, as GBP writes it (its local time)."""
    if not value:
        return None
    texto = str(value)
    try:
        if "T" in texto:
            return datetime.fromisoformat(texto.replace("Z", "+00:00")).replace(tzinfo=None)
        return datetime.strptime(texto, "%m/%d/%Y %I:%M:%S %p")
    except ValueError:
        logger.warning("clientes GBP: fecha no reconocida %r", texto[:40])
        return None


def parse_bool(value: Any) -> Optional[bool]:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return bool(value)


def _valores(cust_id: int, fila: dict[str, Any]) -> dict[str, Any]:
    """GBP's record as a `tb_customer` row; text longer than its column is cut."""
    valores = {
        "comp_id": int(fila.get("comp_id") or 1),
        "cust_id": cust_id,
        "bra_id": fila.get("bra_id"),
        "cust_name": fila.get("cust_name"),
        "cust_name1": fila.get("cust_name1"),
        "fc_id": fila.get("fc_id"),
        "cust_taxnumber": fila.get("cust_taxNumber"),
        "tnt_id": fila.get("tnt_id"),
        "cust_address": fila.get("cust_address"),
        "cust_city": fila.get("cust_city"),
        "cust_zip": fila.get("cust_zip"),
        "country_id": fila.get("country_id"),
        "state_id": fila.get("state_id"),
        "cust_phone1": fila.get("cust_phone1"),
        "cust_cellphone": fila.get("cust_cellPhone"),
        "cust_email": fila.get("cust_email"),
        "sm_id": fila.get("sm_id"),
        "sm_id_2": fila.get("sm_id_2"),
        "cust_inactive": parse_bool(fila.get("cust_inactive")),
        "prli_id": fila.get("prli_id"),
        "cust_mercadolibrenickname": fila.get("cust_MercadoLibreNickName"),
        "cust_mercadolibreid": fila.get("cust_MercadoLibreID"),
        "cust_gbpcomunityid": fila.get("cust_GBPComunityID"),
        "cust_cd": parse_datetime(fila.get("cust_cd")),
        "cust_lastupdate": parse_datetime(fila.get("cust_LastUpdate")),
    }
    for campo, largo in _LARGOS.items():
        if valores.get(campo) is not None:
            valores[campo] = str(valores[campo])[:largo]
    return valores


def _upsert(db: Session, filas: list[dict[str, Any]], corte: datetime) -> Resultado:
    """Adds the customers we do not hold and updates those GBP changed after our copy, by the last change: GBP keeps
    the GUID of an edited customer. One statement, so two jobs saving the same customer never collide."""
    filas = clientes_correcciones.fusionar(db, filas, corte)
    alta = insert(_T).values(filas)
    sentencia = alta.on_conflict_do_update(
        index_elements=[_T.c.comp_id, _T.c.cust_id],
        set_={campo: alta.excluded[campo] for campo in filas[0] if campo not in ("comp_id", "cust_id")},
        where=and_(
            alta.excluded.cust_lastupdate.is_not(None),
            or_(_T.c.cust_lastupdate.is_(None), alta.excluded.cust_lastupdate > _T.c.cust_lastupdate),
        ),
    ).returning(literal_column("(xmax = 0)"))
    nuevos = list(db.execute(sentencia).scalars())
    return Resultado(nuevos=nuevos.count(True), actualizados=nuevos.count(False))


def _anotar(db: Session, nombre: str) -> None:
    """Notes that `nombre` happened now, if it was not noted yet. Commits."""
    detalle = {"desde": datetime.now(timezone.utc).isoformat()}
    db.execute(insert(WorkerJobState.__table__).values(name=nombre, detail=detalle).on_conflict_do_nothing())
    db.commit()


def leer_corte(db: Session) -> datetime:
    """`CORTE`, noted by the first run after the deploy, whenever that is, and never moved."""
    _anotar(db, CORTE)
    return datetime.fromisoformat(db.scalar(select(WorkerJobState.detail).where(WorkerJobState.name == CORTE))["desde"])


def copia_al_dia(db: Session) -> bool:
    """Whether a full already brought the customers left behind before the fix (139 on 23/12). Until then our value of
    a field may be older than GBP's."""
    return db.scalar(select(WorkerJobState.name).where(WorkerJobState.name == AL_DIA)) is not None


def guardar(db: Session, filas: Iterable[tuple[int, dict[str, Any]]]) -> Resultado:
    """Saves and commits GBP's customers. One that Postgres refuses is left out and reported, the rest go in."""
    por_clave = {(v["comp_id"], v["cust_id"]): v for v in (_valores(i, f) for i, f in filas)}
    valores = [por_clave[clave] for clave in sorted(por_clave)]
    corte = leer_corte(db)
    total = Resultado()
    for i in range(0, len(valores), LOTE_GUARDADO):
        lote = valores[i : i + LOTE_GUARDADO]
        try:
            with db.begin_nested():
                partes = [_upsert(db, lote, corte)]
        except (DataError, IntegrityError):
            partes = [_guardar_uno(db, v, corte) for v in lote]
        for parte in partes:
            total.nuevos += parte.nuevos
            total.actualizados += parte.actualizados
            total.rechazados += parte.rechazados
        db.commit()
    try:
        clientes_condicion_iva.comparar_con_gbp(db)
    except Exception:  # noqa: BLE001 - the customers are saved; the next run compares again
        db.rollback()
        logger.exception("clientes GBP: no se pudo comparar la condición de los creados en Pricing")
    return total


def _guardar_uno(db: Session, valores: dict[str, Any], corte: datetime) -> Resultado:
    try:
        with db.begin_nested():
            return _upsert(db, [valores], corte)
    except (DataError, IntegrityError) as error:
        # The type only: the message carries the customer's data.
        logger.error("clientes GBP: no se pudo guardar el cliente %s (%s)", valores["cust_id"], type(error).__name__)
        return Resultado(rechazados=[valores["cust_id"]])


async def _leer(db: Session, params: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """GBP's customers for `params`, or [] when it has none. Raises when the answer is not GBP's customers."""
    db.rollback()  # no transaction stays open while GBP answers
    cliente = ERPWorkerClient()
    cliente.timeout = TIMEOUT_SEGUNDOS
    filas = await cliente._fetch("scriptCustomer", params)
    if isinstance(filas, list) and len(filas) == 1 and isinstance(filas[0], dict) and "Column1" in filas[0]:
        return []
    return filas_con_id(filas, "cust_id")


async def _leer_tramo(db: Session, desde: int, hasta: int) -> list[tuple[int, dict[str, Any]]]:
    """The customers numbered `desde` to `hasta`. None where we hold some is a failed read, not an empty block."""
    filas = await _leer(db, {"fromCustID": desde, "toCustID": hasta})
    if not filas and db.scalar(select(_T.c.cust_id).where(_T.c.cust_id.between(desde, hasta)).limit(1)) is not None:
        raise LecturaGbpInvalida(f"GBP no devolvió ningún cliente entre {desde} y {hasta}, y ahí tenemos")
    return filas


def _cursor(db: Session, nombre: str) -> Optional[Any]:
    detalle = db.scalar(select(WorkerJobState.detail).where(WorkerJobState.name == nombre))
    return (detalle or {}).get("cursor")


def _guardar_cursor(db: Session, nombre: str, valor: Any) -> None:
    ahora = func.now()
    alta = insert(WorkerJobState.__table__).values(name=nombre, detail={"cursor": valor}, last_success_at=ahora)
    db.execute(
        alta.on_conflict_do_update(
            index_elements=["name"], set_={"detail": alta.excluded.detail, "last_success_at": ahora}
        )
    )
    db.commit()


def _exigir_guardados(resultado: Resultado) -> None:
    if resultado.rechazados:
        raise ClientesSinGuardar(f"No se pudieron guardar {len(resultado.rechazados)} clientes")


async def sincronizar_por_cambios(db: Session, solape: timedelta) -> Resultado:
    """The customers created or edited in GBP since `solape` before the last change this read brought."""
    guardado = _cursor(db, CURSOR_CAMBIOS)
    cursor = datetime.fromisoformat(guardado) if guardado else ARREGLO_DESDE
    ahora = _ahora()
    filas = await _leer(db, {"lastUpdate": (cursor - solape).strftime("%Y-%m-%d %H:%M:%S")})
    resultado = guardar(db, filas)
    _exigir_guardados(resultado)
    # GBP's own dates, never our clock; a date in the future would skip what comes until then.
    leidos = [c for _, f in filas if (c := parse_datetime(f.get("cust_LastUpdate"))) and c <= ahora]
    if leidos and (not guardado or max(leidos) > cursor):
        _guardar_cursor(db, CURSOR_CAMBIOS, max(leidos).isoformat())
    return resultado


async def sincronizar_por_numero(db: Session, lote: int) -> Resultado:
    """The customers created in GBP after the highest number this read brought."""
    guardado = _cursor(db, CURSOR_NUMERO)
    # The first time, from the last customer created before the fix: never from the highest number held.
    cursor = guardado or db.scalar(select(func.max(_T.c.cust_id)).where(_T.c.cust_cd < ARREGLO_DESDE)) or 0
    ultimo_nuestro = db.scalar(select(func.max(_T.c.cust_id))) or 0
    desde = max(1, cursor - SOLAPE_NUMEROS + 1)
    total = Resultado()
    while True:
        hasta = desde + lote - 1
        filas = await _leer_tramo(db, desde, hasta)
        if not filas and hasta >= ultimo_nuestro:
            _exigir_guardados(total)
            return total
        resultado = guardar(db, filas)
        total.nuevos += resultado.nuevos
        total.actualizados += resultado.actualizados
        total.rechazados += resultado.rechazados
        leido = max((i for i, _ in filas), default=0)
        # After a refused customer the later ones still go in, and the cursor stays before it.
        if not total.rechazados and (leido > cursor or (filas and not guardado)):
            guardado = cursor = max(leido, cursor)
            _guardar_cursor(db, CURSOR_NUMERO, cursor)
        desde = hasta + 1


async def sincronizar_rango(db: Session, desde: int, hasta: int) -> Resultado:
    """The customers numbered `desde` to `hasta`, asked for by hand. Moves no cursor."""
    resultado = guardar(db, await _leer(db, {"fromCustID": desde, "toCustID": hasta}))
    _exigir_guardados(resultado)
    return resultado


async def sincronizar_completo(db: Session, lote: int = LOTE_COMPLETO) -> dict[str, Any]:
    """Every GBP customer, by blocks of numbers: GBP's read by date has no "until", so a long range by date cannot be
    split and gets near the time limit. A block that fails is reported and the others go on.

    Customers missing since before `ARREGLO_DESDE` are only counted."""
    total = Resultado()
    faltan = reconocidas = 0
    a_revisar: list[int] = []
    fallidos: list[str] = []
    ultimo_nuestro = db.scalar(select(func.max(_T.c.cust_id))) or 0
    desde = 1
    while True:
        hasta = desde + lote - 1
        try:
            filas = await _leer_tramo(db, desde, hasta)
        except Exception as error:  # noqa: BLE001 - whatever failed, the other blocks are still read
            logger.error("clientes GBP: falló el tramo %s-%s (%s)", desde, hasta, type(error).__name__)
            fallidos.append(f"{desde}-{hasta}")
            filas = []
        if not filas and hasta >= ultimo_nuestro:
            break
        nuestros = {
            (comp_id, cust_id): cambio
            for comp_id, cust_id, cambio in db.execute(
                select(_T.c.comp_id, _T.c.cust_id, _T.c.cust_lastupdate).where(_T.c.cust_id.between(desde, hasta))
            )
        }
        a_guardar = []
        for cust_id, fila in filas:
            clave = (int(fila.get("comp_id") or 1), cust_id)
            cambio = parse_datetime(fila.get("cust_LastUpdate")) or parse_datetime(fila.get("cust_cd"))
            falta = clave not in nuestros
            if not falta and (cambio is None or (nuestros[clave] is not None and nuestros[clave] >= cambio)):
                continue
            if falta and (cambio is None or cambio < ARREGLO_DESDE):
                faltan += 1
            else:
                a_guardar.append((cust_id, fila))
        de_gbp = {v["cust_id"]: v for v in (_valores(i, f) for i, f in filas)}
        agregadas, dudosos = clientes_correcciones.reconocer(db, de_gbp, leer_corte(db))
        reconocidas += agregadas
        a_revisar += dudosos
        resultado = guardar(db, a_guardar)
        total.nuevos += resultado.nuevos
        total.actualizados += resultado.actualizados
        total.rechazados += resultado.rechazados
        desde = hasta + 1
    errores = []
    if fallidos:
        errores.append("tramos sin leer: " + ", ".join(fallidos))
    else:
        _anotar(db, AL_DIA)
    if total.rechazados:
        errores.append(f"{len(total.rechazados)} clientes sin guardar")
    return {
        "nuevos": total.nuevos,
        "actualizados": total.actualizados,
        "viejos_que_faltan": faltan,
        "correcciones_reconocidas": reconocidas,
        "clientes_a_revisar": a_revisar,
        "error": "; ".join(errores) or None,
    }
