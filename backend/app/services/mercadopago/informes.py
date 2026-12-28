"""Reports of transfers sent: which days we hold, asking for the missing ones, and making them (worker).

A day is served by the newest finished report that covers it, so overlapping reports never count a transfer twice."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import takewhile
from typing import Any, NoReturn
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import BUSINESS_TIMEZONE
from app.models.mercadopago import EN_CURSO, FALLO, GENERANDO, LISTO, PENDIENTE, MpInforme, MpTransferencia
from app.services.mercadopago import archivo
from app.services.mercadopago.columnas import DESTINO, EXTRAS, PAGADOR
from app.services.mercadopago.cliente import MpCliente, MpError, MpEspera, MpNoEsta, MpSinRespuesta, estado_tarea

logger = logging.getLogger(__name__)

AR = ZoneInfo(BUSINESS_TIMEZONE)
MAX_TRAMO = 31  # days per report
# A report Mercado Pago has not made by then failed. The only one measured took 3 hours (gbs, 28/12): 8 times that. If
# Mercado Pago itself says it will not make it, it fails at once.
VENCE = timedelta(hours=24)
SIN_PEDIR = timedelta(hours=2)  # one Mercado Pago has not even taken fails with its reason much sooner
TARDIOS = timedelta(days=7)  # a report given up is still looked for, every TARDIOS_CADA minutes, and read if it appears
TARDIOS_CADA = 10
REINTENTO = timedelta(minutes=30)  # a failed stretch is not asked again before this
# Each failure in a row waits 4 times more: 30 min, 2 h, 8 h, 24 h. So one stretch never spends a person's 5 reports.
REINTENTO_MAXIMO = timedelta(hours=24)
VIGENCIA_HOY = timedelta(hours=1)  # how long a report of an open day serves it
HISTORIA_RECIBIDAS = timedelta(days=365)  # Mercado Pago's own limit for searching payments
ABIERTO, FALTA = "sin cerrar", "falta pedir"
_LOCK = "mercadopago.informes"
_LISTOS_MP = {"enabled", "processed"}
_ABANDONADAS = {"failed", "deleted"}  # tasks Mercado Pago will not finish
Sesion = Callable[[], AbstractContextManager[Session]]


class RangoInvalido(ValueError):
    pass


class SinCupo(Exception):
    pass


def ahora() -> datetime:
    return datetime.now(AR)


def inicio(dia: date) -> datetime:
    return datetime.combine(dia, time.min, AR)


def fin(dia: date) -> datetime:
    return datetime.combine(dia, time(23, 59, 59), AR)


def con_zona(momento: datetime) -> datetime:
    """What is stored is UTC; SQLite drops the zone."""
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def _ya() -> datetime:
    return ahora().astimezone(UTC)


def validar_rango(desde: date, hasta: date) -> None:
    if hasta < desde:
        raise RangoInvalido("La fecha 'hasta' es anterior a 'desde'")
    if desde > ahora().date():
        raise RangoInvalido("Las fechas pedidas todavía no llegaron")
    if (hasta - desde).days + 1 > settings.MP_TRANSFERS_MAX_DAYS:
        raise RangoInvalido(f"Se pueden pedir hasta {settings.MP_TRANSFERS_MAX_DAYS} días por vez")


# ---------------------------------------------------------------- which days we hold


@dataclass(frozen=True)
class Dia:
    fecha: date
    estado: str
    informe: MpInforme | None = None
    completable: bool = False  # held without the columns, and the account's reports have them now
    releer: MpInforme | None = None  # its report is made and could not be read: that one is read, no other is asked
    fallido: MpInforme | None = None  # its last request failed, and until `reintento` no other is asked
    motivo: str | None = None  # why, by the last thing tried
    reintento: datetime | None = None


def _con_columnas(informe: MpInforme | None) -> bool:
    return bool(informe) and DESTINO in (informe.columnas or [])


def dias(db: Session, desde: date, hasta: date) -> list[Dia]:
    momento = ahora()
    informes = (
        db.query(MpInforme)
        .filter(MpInforme.desde <= hasta, MpInforme.hasta >= desde)
        .order_by(MpInforme.id.desc())
        .all()
    )
    ultimo = (
        db.query(MpInforme)
        .filter(MpInforme.estado == LISTO)
        .order_by(MpInforme.terminado_at.desc(), MpInforme.id.desc())
        .first()
    )
    las_trae = _con_columnas(ultimo)
    return [_dia(desde + timedelta(days=n), informes, momento, las_trae) for n in range((hasta - desde).days + 1)]


def _ajeno_sin_leer(informe: MpInforme) -> bool:
    """A report we did not ask for (`_usar_hechos`) and could not read: it says nothing about ours, and never stops
    asking for one."""
    return informe.estado == FALLO and bool(informe.archivo) and not informe.generado_at


def _reintento(propios: list[MpInforme]) -> datetime | None:
    """If the newest report failed, from when another can be asked. Reading again one already made spends nothing."""
    if not propios or propios[0].estado != FALLO:
        return None
    seguidos = 1 if propios[0].archivo else sum(1 for _ in takewhile(lambda i: i.estado == FALLO, propios))
    espera = min(REINTENTO * 4 ** min(seguidos - 1, 5), REINTENTO_MAXIMO)
    return (con_zona(propios[0].terminado_at) + espera).astimezone(AR)


def _dia(fecha: date, informes: list[MpInforme], momento: datetime, las_trae: bool) -> Dia:
    hoy = momento.date()
    if fecha > hoy or (fecha == hoy and not settings.MP_SENT_INCLUDE_TODAY):
        return Dia(fecha, ABIERTO)
    propios = [i for i in informes if i.desde <= fecha <= i.hasta]
    en_curso = next((i for i in propios if i.estado in EN_CURSO), None)
    pedidos = [i for i in propios if not _ajeno_sin_leer(i)]
    reintento = _reintento(pedidos)
    espera = {}
    if reintento and momento < reintento:
        espera = {"fallido": pedidos[0], "motivo": propios[0].error, "reintento": reintento}
    sin_leer = next(
        (i for i in pedidos if i.estado == FALLO and i.archivo and con_zona(i.corte_at) >= fin(fecha)), None
    )
    for informe in propios:
        corte = con_zona(informe.corte_at)
        if informe.estado == LISTO and (corte >= fin(fecha) or (fecha == hoy and momento - corte < VIGENCIA_HOY)):
            completable = las_trae and not _con_columnas(informe) and not en_curso
            if completable and espera:
                return Dia(fecha, LISTO, informe, **espera)
            mejor = sin_leer if completable and sin_leer and sin_leer.id > informe.id else None
            return Dia(fecha, LISTO, informe, completable, mejor)
    if en_curso:
        return Dia(fecha, PENDIENTE, en_curso)
    if espera:
        return Dia(fecha, FALLO, pedidos[0], **espera)
    return Dia(fecha, FALTA, releer=sin_leer)


def tramos(cobertura: list[Dia]) -> list[dict[str, Any]]:
    """The days grouped by what the user needs to know: ready, being made, failed (why) or not asked."""
    grupos: list[dict[str, Any]] = []
    for dia in cobertura:
        estado = "en preparación" if dia.estado == PENDIENTE else dia.estado
        en_curso = dia.informe if dia.estado == PENDIENTE else None
        # With its file already known it is only being read.
        pedido_at = con_zona(en_curso.pedido_at).astimezone(AR) if en_curso and not en_curso.archivo else None
        ultimo = grupos[-1] if grupos else None
        if (
            ultimo
            and (ultimo["estado"], ultimo["motivo"], ultimo["reintentar_desde"])
            == (
                estado,
                dia.motivo,
                dia.reintento,
            )
            and ultimo["pedido_at"] == pedido_at
        ):
            ultimo["hasta"] = dia.fecha
        else:
            grupos.append(
                {
                    "desde": dia.fecha,
                    "hasta": dia.fecha,
                    "estado": estado,
                    "motivo": dia.motivo,
                    "reintentar_desde": dia.reintento,
                    "pedido_at": pedido_at,
                }
            )
    return grupos


def enviadas(db: Session, cobertura: list[Dia]) -> list[tuple[MpTransferencia, MpInforme]]:
    por_informe: dict[int, tuple[MpInforme, set[date]]] = {}
    for dia in cobertura:
        if dia.estado == LISTO:
            por_informe.setdefault(dia.informe.id, (dia.informe, set()))[1].add(dia.fecha)
    if not por_informe:
        return []
    filas = db.query(MpTransferencia).filter(
        MpTransferencia.sentido == "enviada", MpTransferencia.informe_id.in_(sorted(por_informe))
    )
    return [
        (fila, por_informe[fila.informe_id][0])
        for fila in filas
        if con_zona(fila.fecha_at).astimezone(AR).date() in por_informe[fila.informe_id][1]
    ]


# ---------------------------------------------------------------- asking for the missing days


def _por_tramo(fechas: list[date]) -> list[list[date]]:
    """Runs of consecutive days, `[first, last]`, of at most MAX_TRAMO days."""
    corridas: list[list[date]] = []
    for fecha in fechas:
        seguido = corridas and corridas[-1][1] + timedelta(days=1) == fecha
        if seguido and (fecha - corridas[-1][0]).days < MAX_TRAMO:
            corridas[-1][1] = fecha
        else:
            corridas.append([fecha, fecha])
    return corridas


def _no_sirven(db: Session) -> set[str]:
    """The files already tried that could not be used."""
    filas = db.query(MpInforme.archivo).filter(MpInforme.estado == FALLO, MpInforme.archivo.isnot(None))
    return {nombre for (nombre,) in filas}


def _ya_hechos(db: Session, desde: date, hasta: date) -> list[dict[str, Any]]:
    """Mercado Pago's finished reports, only if there are days waiting after a failure: one of them may serve."""
    esperan = any(d.fallido for d in dias(db, desde, hasta))
    db.commit()  # no transaction is open while Mercado Pago answers
    if not esperan:
        return []
    try:
        with MpCliente() as cliente:
            return [informe for informe in cliente.informes() if _hecho(informe)]
    except MpError as exc:
        logger.warning("mercadopago.informes: finished reports not looked at: %s", exc)
        return []


def _usar_hechos(db: Session, cobertura: list[Dia], hechos: list[dict[str, Any]], usuario_id: int) -> bool:
    """The days that wait are read from a report made after their failure (on the website, or ours that came late): it
    asks Mercado Pago for nothing, so it neither waits nor counts. True: days already held will be completed."""
    ya_leidos = _no_sirven(db)
    por_archivo: dict[str, list[Dia]] = {}
    for dia in cobertura:
        if not dia.fallido:
            continue
        # An older one was already looked at before asking for the one that failed; one that could not be read is not tried again.
        nuevos = [
            i
            for i in hechos
            if i["file_name"] not in ya_leidos
            and (creado := _momento(i.get("date_created")))
            and creado > con_zona(dia.fallido.pedido_at)
        ]
        informe = _que_cubre(nuevos, inicio(dia.fecha), fin(dia.fecha))
        if informe:
            por_archivo.setdefault(informe["file_name"], []).append(dia)
    for nombre, propios in por_archivo.items():
        for primero, ultimo in _por_tramo([d.fecha for d in propios]):
            db.add(
                MpInforme(
                    desde=primero,
                    hasta=ultimo,
                    corte_at=fin(ultimo).astimezone(UTC),
                    estado=GENERANDO,
                    archivo=nombre,
                    pedido_por_id=usuario_id,
                    pedido_at=_ya(),
                )
            )
    db.flush()
    return any(d.estado == LISTO for propios in por_archivo.values() for d in propios)


def pedir(db: Session, desde: date, hasta: date, usuario_id: int) -> bool:
    """Queues the days nobody asked for yet, all or none; then, with what is left of the limits, the ones held
    without columns we can get now. A report already made that could not be read is read again: it spends nothing.
    After a failure only a new request waits: a report made since then is used (`_usar_hechos`).
    Commits. True: days already held will be completed."""
    validar_rango(desde, hasta)
    hechos = _ya_hechos(db, desde, hasta)
    if db.get_bind().dialect.name == "postgresql":
        # One request at a time: two users asking the same dates share the report, and the limits hold.
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:clave))"), {"clave": _LOCK})
    cobertura = dias(db, desde, hasta)
    de_hechos = _usar_hechos(db, cobertura, hechos, usuario_id)
    nuevos = _por_tramo([d.fecha for d in cobertura if d.estado == FALTA and not d.releer])
    completar = _por_tramo([d.fecha for d in cobertura if d.completable and not d.releer])
    momento = ahora()
    for informe in {d.releer.id: d.releer for d in cobertura if d.releer}.values():
        informe.estado, informe.generado_at = GENERANDO, momento.astimezone(UTC)
    if nuevos or completar:
        hoy = db.query(func.count(MpInforme.id)).filter(
            MpInforme.pedido_at >= inicio(momento.date()).astimezone(UTC),
            # Asked to Mercado Pago, or about to be: reading one already made is not a request.
            or_(MpInforme.generado_at.isnot(None), MpInforme.estado == PENDIENTE),
        )
        propios = hoy.filter(MpInforme.pedido_por_id == usuario_id).scalar()
        cupos = (
            (propios, settings.MP_REPORTS_PER_USER_PER_DAY, "por usuario"),
            (hoy.scalar(), settings.MP_REPORTS_PER_DAY, "en total"),
        )
        necesarios = len(nuevos) or 1
        for usados, limite, quien in cupos:
            if usados + necesarios > limite:
                db.commit()  # what is only read again does not wait for the limits
                raise SinCupo(
                    f"Hacen falta {necesarios} informes nuevos y hoy quedan {max(limite - usados, 0)} "
                    f"de {limite} {quien}"
                )
        completar = completar[: min(limite - usados for usados, limite, _ in cupos) - len(nuevos)]
    for primero, ultimo in nuevos + completar:
        db.add(
            MpInforme(
                desde=primero,
                hasta=ultimo,
                corte_at=min(fin(ultimo), momento).astimezone(UTC),
                estado=PENDIENTE,
                pedido_por_id=usuario_id,
                pedido_at=momento.astimezone(UTC),
            )
        )
    db.commit()
    return bool(completar) or de_hechos or any(d.completable and d.releer for d in cobertura)


# ---------------------------------------------------------------- the worker


@dataclass(frozen=True)
class _Pedido:
    id: int
    estado: str
    desde: datetime
    corte: datetime
    generado_at: datetime | None
    pedido_at: datetime
    archivo: str | None
    tarea_id: int | None
    tarea_estado: str | None

    @property
    def vencido(self) -> bool:
        return ahora() - (self.generado_at or self.pedido_at) > (VENCE if self.generado_at else SIN_PEDIR)


def _momento(valor: Any) -> datetime | None:
    try:
        return con_zona(datetime.fromisoformat(str(valor).replace("Z", "+00:00")))
    except ValueError:
        return None


def _hecho(informe: dict[str, Any]) -> bool:
    return bool(informe.get("file_name")) and str(informe.get("status")).lower() in _LISTOS_MP


def _que_cubre(lista: list[dict[str, Any]], primero: datetime, ultimo: datetime) -> dict[str, Any] | None:
    """The newest finished report with all those instants."""
    sirven = []
    for informe in lista:
        desde, hasta = _momento(informe.get("begin_date")), _momento(informe.get("end_date"))
        if _hecho(informe) and desde and hasta and desde <= primero and hasta >= ultimo:
            sirven.append(informe)
    return max(sirven, key=lambda i: str(i.get("date_created") or ""), default=None)


def _el_pedido(lista: list[dict[str, Any]], pedido: _Pedido) -> dict[str, Any] | None:
    """The report made for this request: its exact dates, and not one from before asking."""
    for informe in lista:
        desde, hasta = _momento(informe.get("begin_date")), _momento(informe.get("end_date"))
        creado = _momento(informe.get("date_created"))
        if (
            not desde
            or not hasta
            or (creado and pedido.generado_at and creado < pedido.generado_at - timedelta(minutes=5))
        ):
            continue
        if abs(desde - pedido.desde) < timedelta(seconds=2) and abs(hasta - pedido.corte) < timedelta(seconds=2):
            return informe
    return None


def _de_la_tarea(
    sesion: Sesion, cliente: MpCliente, pedido: _Pedido, hace_falta: bool
) -> tuple[dict[str, Any] | None, str | None]:
    """Mercado Pago's own task for this request, and its last known state. Unread, the list still decides; if it
    `hace_falta` (the list does not have the file), a passing failure waits for the next pass."""
    if not pedido.tarea_id:
        return None, None
    try:
        tarea = cliente.tarea(pedido.tarea_id)
    except MpError as exc:
        if hace_falta and isinstance(exc, MpSinRespuesta):
            raise
        logger.warning("mercadopago.informes: task of report %s not read: %s", pedido.id, exc)
        return None, pedido.tarea_estado
    estado = estado_tarea(tarea)
    if estado and estado != pedido.tarea_estado:
        logger.info("mercadopago.informes: task of report %s is %s", pedido.id, estado)
        with sesion() as db:
            db.query(MpInforme).filter(MpInforme.id == pedido.id).update({"mp_task_status": estado})
    return tarea, estado or pedido.tarea_estado


def _cerrar(sesion: Sesion, pedido: _Pedido, error: str) -> None:
    with sesion() as db:
        db.query(MpInforme).filter(MpInforme.id == pedido.id).update(
            {"estado": FALLO, "error": error[:300], "terminado_at": _ya()}
        )


def _olvidar(sesion: Sesion, pedido: _Pedido) -> NoReturn:
    with sesion() as db:
        db.query(MpInforme).filter(MpInforme.id == pedido.id).update({"archivo": None})
    raise MpError("Mercado Pago ya no tiene el informe que hizo: hay que pedir otro")


def _guardar(
    sesion: Sesion, cliente: MpCliente, pedido: _Pedido, informe: dict[str, Any], columnas: list[str], filas: list
) -> None:
    del_pedido = [f for f in filas if pedido.desde <= f.fecha < pedido.corte + timedelta(seconds=1)]
    comunes = {"informe_id": pedido.id, "moneda": informe.get("currency_id")}
    nuevas = [
        MpTransferencia(
            **comunes,
            sentido="enviada",
            mp_id=f.mp_id,
            fecha_at=f.fecha.astimezone(UTC),
            importe=f.debito or f.credito,
            devuelta=not f.debito,
            referencia=f.referencia,
            destino=f.destino,
            otros=f.otros,
        )
        for f in del_pedido
        if f.descripcion == archivo.ENVIO
    ]
    if {PAGADOR, *EXTRAS} & set(columnas):
        # Only what is said of a transfer sent to us is kept: the file also names people who paid a sale.
        try:
            recibidas = {str(p["id"]) for p in cliente.recibidas(pedido.desde, pedido.corte)}
        except MpSinRespuesta:
            raise
        except MpError as exc:
            logger.warning("mercadopago.informes: names of report %s not read: %s", pedido.id, exc)
            recibidas = set()
        propias = {}
        for f in del_pedido:  # an operation can have several rows: the one with the name wins
            if f.mp_id in recibidas and (f.pagador or (f.otros and f.mp_id not in propias)):
                propias[f.mp_id] = f
        nuevas += [
            MpTransferencia(
                **comunes,
                sentido="recibida",
                mp_id=f.mp_id,
                fecha_at=f.fecha.astimezone(UTC),
                importe=f.credito,
                contraparte=f.pagador,
                otros=f.otros,
            )
            for f in propias.values()
        ]
    with sesion() as db:
        db.add_all(nuevas)
        db.query(MpInforme).filter(MpInforme.id == pedido.id).update(
            {"estado": LISTO, "error": None, "columnas": columnas, "terminado_at": _ya()}
        )


def _leer_otro(sesion: Sesion, cliente: MpCliente, informe: dict[str, Any], pedido: _Pedido) -> bool:
    """Serves the request from that report. One of no use is noted, so that it is not read on every pass."""
    try:
        columnas, filas = archivo.leer(cliente.bajar(informe["file_name"]))
        if DESTINO not in columnas:
            raise MpError("No trae la cuenta de destino")
        _guardar(sesion, cliente, pedido, informe, columnas, filas)
    except MpSinRespuesta:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever is wrong with it, the request itself goes on
        motivo = str(exc) if isinstance(exc, MpError) else "Error interno al leerlo"
        logger.warning(
            "mercadopago.informes: another report for %s is of no use: %s",
            pedido.id,
            exc if isinstance(exc, MpError) else type(exc).__name__,
        )
        with sesion() as db:
            db.add(
                MpInforme(
                    desde=pedido.desde.date(),
                    hasta=pedido.corte.astimezone(AR).date(),
                    corte_at=pedido.corte.astimezone(UTC),
                    estado=FALLO,
                    error=f"Hay un informe hecho en Mercado Pago, pero no se pudo leer. {motivo}"[:300],
                    archivo=informe["file_name"],
                    pedido_at=_ya(),
                    terminado_at=_ya(),
                )
            )
        return False
    return True


def _de_otro(sesion: Sesion, cliente: MpCliente, lista: list[dict[str, Any]], pedido: _Pedido) -> bool:
    """While ours is being made, another recent report with all its days serves it: one made on the website, or an
    earlier request of ours that came late."""
    with sesion() as db:
        descartados = _no_sirven(db)
    recientes = [
        i
        for i in lista
        if (creado := _momento(i.get("date_created")))
        and creado > pedido.pedido_at - VENCE
        and i.get("file_name") not in descartados
    ]
    otro = _que_cubre(recientes, pedido.desde, pedido.corte)
    return bool(otro) and _leer_otro(sesion, cliente, otro, pedido)


def _ya_estan(db: Session, pedido: _Pedido) -> bool:
    """All its days are already held, with their columns: from a later request, or from another report."""
    cobertura = dias(db, pedido.desde.date(), pedido.corte.astimezone(AR).date())
    return all(d.estado == LISTO and not d.completable for d in cobertura)


def _recuperar(sesion: Sesion, cliente: MpCliente, lista: list[dict[str, Any]], pedido: _Pedido) -> None:
    """A report given up that did appear is read. Otherwise nothing changes: neither its reason nor its wait."""
    with sesion() as db:
        if _ya_estan(db, pedido):  # perhaps since this same pass
            return
    tarea, _ = _de_la_tarea(sesion, cliente, pedido, hace_falta=False)
    informe = tarea if tarea and _hecho(tarea) else _el_pedido(lista, pedido)
    if not informe or not _hecho(informe):
        return
    with sesion() as db:
        descartado = informe["file_name"] in _no_sirven(db)
    if not descartado:
        _leer_otro(sesion, cliente, informe, pedido)


def _avanzar(sesion: Sesion, cliente: MpCliente, lista: list[dict[str, Any]], pedido: _Pedido) -> None:
    if pedido.estado == PENDIENTE:
        existente = _que_cubre(lista, pedido.desde, pedido.corte)
        if existente:
            try:
                columnas, filas = archivo.leer(cliente.bajar(existente["file_name"]))
            except MpSinRespuesta:
                raise
            except MpError:
                columnas, filas = [], []
            if DESTINO in columnas:  # an older one, without the destination, is not worth reusing
                _guardar(sesion, cliente, pedido, existente, columnas, filas)
                return
        # Marked BEFORE asking: if the answer or this process is lost, the report is looked for, never asked twice.
        with sesion() as db:
            db.query(MpInforme).filter(MpInforme.id == pedido.id).update({"estado": GENERANDO, "generado_at": _ya()})
        try:
            tarea_id, estado = cliente.crear_informe(pedido.desde, pedido.corte)
            with sesion() as db:
                db.query(MpInforme).filter(MpInforme.id == pedido.id).update(
                    {"mp_task_id": tarea_id, "mp_task_status": estado}
                )
        except MpEspera:  # not created: the next pass asks again
            with sesion() as db:
                db.query(MpInforme).filter(MpInforme.id == pedido.id).update({"estado": PENDIENTE, "generado_at": None})
            raise
        except MpSinRespuesta:
            pass  # it may have been created
        return
    informe = next((i for i in lista if i.get("file_name") == pedido.archivo), None) if pedido.archivo else None
    tarea, estado = _de_la_tarea(sesion, cliente, pedido, hace_falta=bool(pedido.archivo) and not informe)
    if pedido.archivo:
        if not informe and tarea and tarea.get("file_name") == pedido.archivo:
            informe = tarea
        if not informe:
            _olvidar(sesion, pedido)
    else:
        informe = tarea if tarea and _hecho(tarea) else _el_pedido(lista, pedido)
        listo = bool(informe and _hecho(informe))
        if not listo and _de_otro(sesion, cliente, lista, pedido):
            return
        if estado in _ABANDONADAS and not listo:
            raise MpError(f"Mercado Pago no hizo el informe: dejó el pedido en «{estado}»")
    if informe and _hecho(informe):
        with sesion() as db:
            db.query(MpInforme).filter(MpInforme.id == pedido.id).update({"archivo": informe["file_name"]})
        try:
            columnas, filas = archivo.leer(cliente.bajar(informe["file_name"]))
        except MpSinRespuesta:
            raise
        except MpError as exc:
            if isinstance(exc, MpNoEsta) and not any(i.get("file_name") == informe["file_name"] for i in lista):
                _olvidar(sesion, pedido)
            if not pedido.generado_at:
                raise MpError(f"Hay un informe hecho en Mercado Pago, pero no se pudo leer. {exc}") from exc
            raise MpError(
                f"Mercado Pago ya hizo el informe, pero no se pudo leer. Se vuelve a leer ese, sin pedir otro. {exc}"
            ) from exc
        _guardar(sesion, cliente, pedido, informe, columnas, filas)
    elif pedido.vencido:
        dejo = f": dejó el pedido en «{estado}»" if estado else ""
        _cerrar(sesion, pedido, f"Mercado Pago no terminó el informe en {VENCE // timedelta(hours=1)} horas{dejo}")


def _pedido(i: MpInforme) -> _Pedido:
    return _Pedido(
        i.id,
        i.estado,
        inicio(i.desde),
        con_zona(i.corte_at),
        con_zona(i.generado_at) if i.generado_at else None,
        con_zona(i.pedido_at),
        i.archivo,
        i.mp_task_id,
        i.mp_task_status,
    )


def _tardios(db: Session) -> list[_Pedido]:
    """The ones asked to Mercado Pago and given up, that may still appear. Looked for only every few minutes."""
    if ahora().minute % TARDIOS_CADA:
        return []
    filas = db.query(MpInforme).filter(
        MpInforme.estado == FALLO,
        MpInforme.archivo.is_(None),
        MpInforme.generado_at.isnot(None),
        MpInforme.pedido_at > _ya() - TARDIOS,
        func.coalesce(MpInforme.mp_task_status, "").notin_(_ABANDONADAS),
    )
    return [p for p in map(_pedido, filas.order_by(MpInforme.id).all()) if not _ya_estan(db, p)]


def procesar(
    sesion: Sesion, parar: Callable[[], bool] = lambda: False, crear_cliente: Callable[[], MpCliente] = MpCliente
) -> dict[str, int]:
    """One pass over what is being made. No database session is open while Mercado Pago is called."""
    with sesion() as db:
        vencidos = _ya() - timedelta(days=settings.MP_TRANSFERS_RETENTION_DAYS)
        viejos = db.query(MpInforme.id).filter(MpInforme.pedido_at < vencidos).limit(200)
        for (informe_id,) in viejos.all():
            db.delete(db.get(MpInforme, informe_id))
        pedidos = [
            _pedido(i) for i in db.query(MpInforme).filter(MpInforme.estado.in_(EN_CURSO)).order_by(MpInforme.id)
        ]
        tardios = _tardios(db)
    if not pedidos and not tardios:
        return {"pedidos": 0, "fallos": 0}
    fallos = 0
    with crear_cliente() as cliente:
        try:
            lista = cliente.informes()
        except MpError as exc:
            logger.warning("mercadopago.informes: %s", exc)
            for pedido in pedidos:
                if pedido.vencido:
                    _cerrar(sesion, pedido, str(exc))
            return {"pedidos": len(pedidos), "fallos": 1}
        for pedido in pedidos:
            if parar():
                break
            try:
                _avanzar(sesion, cliente, lista, pedido)
            except MpSinRespuesta as exc:
                logger.warning("mercadopago.informes: report %s waits: %s", pedido.id, exc)
                if pedido.vencido:
                    _cerrar(sesion, pedido, str(exc))
            except MpError as exc:
                fallos += 1
                logger.warning("mercadopago.informes: report %s failed: %s", pedido.id, exc)
                _cerrar(sesion, pedido, str(exc))
            except Exception as exc:  # noqa: BLE001 - its text may carry names or accounts: only the type is logged
                fallos += 1
                logger.error("mercadopago.informes: report %s failed: %s", pedido.id, type(exc).__name__)
                _cerrar(sesion, pedido, "Error interno al leer el informe")
        for pedido in tardios:
            if parar():
                break
            try:
                _recuperar(sesion, cliente, lista, pedido)
            except Exception as exc:  # noqa: BLE001 - its text may carry names or accounts: only the type is logged
                logger.warning("mercadopago.informes: late report %s not read: %s", pedido.id, type(exc).__name__)
    return {"pedidos": len(pedidos), "fallos": fallos}
