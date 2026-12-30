"""Mail bulk actions (handoffs/mail-acciones-masivas-tarea.md S2-S5): read / unread, delete, move and link to a
customer, on the mail selected in the inbox.

- Read / unread changes Pricing at once and the server on the next `mail.sync` pass (the #2718 pending path).
- Delete MOVEs to the server's Trash (found like the Sent folder). Without a Trash, or from inside it, only with
  `para_siempre` (a second confirmation), the mail goes for good: \\Deleted plus a UID EXPUNGE of exactly those UIDs, refused without UIDPLUS.
  Trash is never purged. Every deleted mail is logged in `mail_borrados`.
- Move MOVEs to another folder of the mailbox, INBOX and Sent included (mail-todas-las-carpetas S3), never to the
  Trash (Delete goes there, logged) and never out of it (read-only in Pricing). The row follows the mail: it waits in
  the destination (`UIDVALIDITY_MOVIENDO`) before the server moves it, takes the new UID the server answers (UIDPLUS
  COPYUID), else the destination's next sync takes it over by Message-ID or by its `huella`. Its read state and links
  stay; if that sync stored the mail first, the two rows become one.

Server work goes per mailbox and folder, in batches of `LOTE`, with the DB session released while the server answers.
A failed batch is retried mail by mail; only what the server confirmed is logged and removed here, one commit per
batch, so a failure never loses local state. The open inboxes of the mailboxes' users reload (SSE)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime
from dataclasses import dataclass, field
from typing import Callable, Optional

from sqlalchemy.orm import Session, defer

from app.core.database import SessionLocal
from app.core.secretos import cifrador_mail
from app.models.mail_borrado import MailBorrado
from app.models.mail_buzon import MailBuzon
from app.models.mail_mensaje import MailAdjunto, MailMensaje
from app.models.usuario import Usuario
from app.services.mail import bandeja, sync, vinculos
from app.services.odoo import customer_edits
from app.services.mail.sync import (
    PAPELERAS,
    UIDVALIDITY_LOCAL,
    UIDVALIDITY_MOVIENDO,
    CarpetaRenumerada,
    CopiadoSinQuitar,
    SinUidplus,
    _sin_password,
    papelera,
)

logger = logging.getLogger(__name__)

__all__ = [
    "PAPELERAS",
    "CarpetaRenumerada",
    "CopiadoSinQuitar",
    "SinUidplus",
    "papelera",
    "marcar",
    "vincular",
    "direcciones",
    "borrar",
    "mover",
    "carpetas_de",
]

LOTE = 50  # UIDs per server command
MAX_SELECCION = 1000  # mails per request, and what "select all of this filter" takes
NO_ENCONTRADO = "Mail no encontrado"

conectar: Callable[[str, int, str, str], object] = sync.conectar_imap


@dataclass
class Resultado:
    ok: list[int] = field(default_factory=list)
    fallidos: list[dict] = field(default_factory=list)

    def fallo(self, mensaje_id: int, error: str) -> None:
        self.fallidos.append({"id": mensaje_id, "error": error})


def _destinos(carpetas: list[tuple[str, list[str]]]) -> set[str]:
    """Where mail can be moved: every server folder but the Trash (Delete goes there, logged) and those holding no
    mail."""
    con_correo = {n for n, flags in carpetas if not {f.lower() for f in flags} & sync.SIN_CORREO}
    return con_correo - {papelera(carpetas)}


def _visibles(db: Session, usuario: Usuario, ids: list[int], resultado: Resultado) -> list[MailMensaje]:
    """The selected mail of the user's mailboxes, in the order asked; the rest fails as not found (never 403: a
    mailbox that is not theirs does not exist for them)."""
    propios = set(bandeja.buzon_ids(db, usuario))
    # Up to MAX_SELECCION rows: never their bodies (up to a million characters each), no action needs them.
    consulta = db.query(MailMensaje).options(defer(MailMensaje.texto), defer(MailMensaje.html))
    filas = {m.id: m for m in consulta.filter(MailMensaje.id.in_(ids))} if ids else {}
    visibles = []
    for i in dict.fromkeys(ids):
        m = filas.get(i)
        if m is None or m.buzon_id not in propios:
            resultado.fallo(i, NO_ENCONTRADO)
        else:
            visibles.append(m)
    return visibles


def marcar(db: Session, usuario: Usuario, ids: list[int], leido: bool) -> Resultado:
    resultado = Resultado()
    filas = _visibles(db, usuario, ids, resultado)
    for m in filas:
        (bandeja.marcar_leido if leido else bandeja.marcar_no_leido)(db, m)
        resultado.ok.append(m.id)
    db.commit()
    sync.avisar(SessionLocal, {m.buzon_id for m in filas})
    return resultado


def _direcciones_propias(db: Session) -> set[str]:
    """Every mailbox of ours, whoever reads it."""
    return {d.strip().lower() for (d,) in db.query(MailBuzon.direccion)}


def direcciones(db: Session, usuario: Usuario, ids: list[int]) -> list[dict]:
    """The addresses that linking these mails would link, in the order of the mails, for the user to choose: a whole
    conversation brings mail they have not seen. Suggested: who wrote to us from outside and is linked to nobody."""
    filas = [m for m in _visibles(db, usuario, ids, Resultado()) if m.contraparte]
    propias = _direcciones_propias(db)
    dominios = {d.rpartition("@")[2] for d in propias}
    clientes, proveedores = vinculos.nombres(db, filas)
    por_direccion: dict[str, list[MailMensaje]] = defaultdict(list)
    for m in filas:
        por_direccion[m.contraparte].append(m)
    salida = []
    for direccion, suyos in por_direccion.items():
        vinculo = None
        for m in suyos:
            if m.cliente_cust_id:
                vinculo = {"tipo": "cliente", "id": m.cliente_cust_id, "nombre": clientes.get(m.cliente_cust_id)}
            elif m.proveedor_id:
                vinculo = {"tipo": "proveedor", "id": m.proveedor_id, "nombre": proveedores.get(m.proveedor_id)}
            if vinculo:
                break
        de_afuera = direccion.rpartition("@")[2] not in dominios
        salida.append(
            {
                "direccion": direccion,
                "nombre": next((m.de_nombre for m in suyos if m.entrante and m.de_nombre), None),
                "mails": len(suyos),
                "propia": direccion in propias,
                "sugerida": de_afuera and vinculo is None and any(m.entrante for m in suyos),
                "vinculo": vinculo,
            }
        )
    return salida


def vincular(
    db: Session, usuario: Usuario, ids: list[int], cliente_cust_id: int, solo: Optional[list[str]] = None
) -> Resultado:
    """Each mail through the single-mail link (its address joins the customer's contacts, its mail gets linked).
    `solo`: the addresses the user ticked; the mail of any other, or of a mailbox of ours, is left alone."""
    customer_edits.require(db, usuario)  # before the first one: each mail is saved by itself
    resultado = Resultado()
    filas = _visibles(db, usuario, ids, resultado)
    if solo is not None:
        elegidas = {d.strip().lower() for d in solo} - _direcciones_propias(db)
        filas = [m for m in filas if m.contraparte in elegidas]
    for m in filas:
        try:
            vinculos.vincular_a_cliente(db, m, cliente_cust_id, usuario.id)
            resultado.ok.append(m.id)
        except vinculos.VinculoError as e:
            db.rollback()
            resultado.fallo(m.id, str(e))
    sync.avisar(SessionLocal, {m.buzon_id for m in filas})
    return resultado


@dataclass(frozen=True)
class _Fila:
    id: int
    buzon_id: int
    carpeta: str
    uidvalidity: int
    uid: int
    message_id: Optional[str]
    de: Optional[str]
    para: list
    cc: list
    bcc: Optional[list]
    asunto: Optional[str]
    fecha: object
    entrante: bool


def _fila(m: MailMensaje) -> _Fila:
    return _Fila(m.id, m.buzon_id, m.carpeta, m.uidvalidity, m.uid, m.message_id, m.de, list(m.para or []),
                 list(m.cc or []), m.bcc, m.asunto, m.fecha, m.entrante)  # fmt: skip


def _registrar(db: Session, usuario_id: int, direccion: str, filas: list[_Fila], destino_log: str) -> dict[int, int]:
    """The deletion log, written "pendiente" BEFORE the server acts (verify #2727): a failure after the server deleted
    never loses it; the next `mail.sync` pass settles what was left pending. {mail id: log id}."""
    logs = {
        f.id: MailBorrado(
            usuario_id=usuario_id,
            buzon_id=f.buzon_id,
            buzon_direccion=direccion,
            carpeta=f.carpeta,
            uidvalidity=f.uidvalidity,
            uid=f.uid,
            message_id=f.message_id,
            de=f.de,
            para=f.para,
            cc=f.cc,
            bcc=f.bcc,
            asunto=f.asunto,
            fecha=f.fecha,
            destino=destino_log,
            estado="pendiente",
        )  # fmt: skip
        for f in filas
    }
    db.add_all(logs.values())
    db.flush()
    ids = {i: log.id for i, log in logs.items()}  # read before the commit: after it, a refresh reopens a transaction
    db.commit()  # that would hold a pool connection while the IMAP server answers (GGA #2727)
    return ids


def _soltar(db: Session, log_ids: list[int]) -> None:
    """The pending log of mail the server did not delete."""
    if log_ids:
        db.query(MailBorrado).filter(MailBorrado.id.in_(log_ids)).delete(synchronize_session=False)
        db.commit()


def _quitar(db: Session, filas: list[_Fila], log_ids: list[int]) -> None:
    """What the server confirmed: its log confirmed (a delete) and the mail removed here, in one commit."""
    sync.bloquear_carpeta(db, filas[0].buzon_id, filas[0].carpeta)
    if log_ids:
        db.query(MailBorrado).filter(MailBorrado.id.in_(log_ids)).update(
            {MailBorrado.estado: "confirmado"}, synchronize_session=False
        )
    ids = [f.id for f in filas]
    db.query(MailAdjunto).filter(MailAdjunto.mensaje_id.in_(ids)).delete(synchronize_session=False)
    db.query(MailMensaje).filter(MailMensaje.id.in_(ids)).delete(synchronize_session=False)
    db.commit()


def _a_esperar(db: Session, filas: list[_Fila], destino: str, entrante: bool) -> None:
    """Before the server moves them: the rows wait in the destination, so a failure after the move never leaves them
    pointing at a UID gone from their old folder (the destination's sync takes them over). `movido_desde` keeps where
    each one was, `movido_at` this request's claim (refreshed by `_latido`)."""
    sync.bloquear_carpetas(db, filas[0].buzon_id, filas[0].carpeta, destino)
    ahora = datetime.now(UTC)
    for f in filas:
        db.query(MailMensaje).filter(MailMensaje.id == f.id).update(
            {
                MailMensaje.carpeta: destino,
                MailMensaje.uidvalidity: UIDVALIDITY_MOVIENDO,
                MailMensaje.uid: -f.id,  # unique among the waiting ones
                MailMensaje.entrante: entrante,
                MailMensaje.movido_desde: {
                    "carpeta": f.carpeta,
                    "uidvalidity": f.uidvalidity,
                    "uid": f.uid,
                    "entrante": f.entrante,
                },
                MailMensaje.movido_at: ahora,
            },
            synchronize_session=False,
        )
    db.commit()


def _esperando(f: _Fila, destino: str) -> tuple:
    """The rows this move still owns: waiting in `destino` under the UID it gave them."""
    return (
        MailMensaje.id == f.id,
        MailMensaje.carpeta == destino,
        MailMensaje.uidvalidity == UIDVALIDITY_MOVIENDO,
        MailMensaje.uid == -f.id,
    )


def _latido(db: Session, filas: list[_Fila], destino: str) -> None:
    """Right before each server call: the claim is fresh, so the sync's sweep leaves this in-flight move alone."""
    ahora = datetime.now(UTC)
    for f in filas:
        db.query(MailMensaje).filter(*_esperando(f, destino)).update(
            {MailMensaje.movido_at: ahora}, synchronize_session=False
        )
    db.commit()


def _siguen(conexion, filas: list[_Fila]) -> list[_Fila]:
    """Of the mail the server answered NO to, what is surely still in its old folder (UID SEARCH, the same folder
    the move just SELECTed under its UIDVALIDITY). Gone, or not known: its row waits for the sync's sweep."""
    quedan = []
    for f in filas:
        try:
            if f.uid in conexion.uids(f.carpeta, f.uid, f.uid):
                quedan.append(f)
        except Exception as e:  # noqa: BLE001 - unknown: never reverted, the sweep decides
            logger.warning("mail: no se pudo comprobar el UID %s: %s", f.uid, type(e).__name__)
    return quedan


def _de_vuelta(db: Session, filas: list[_Fila], destino: str) -> None:
    """What the server surely refused goes back to its folder and UID: only rows this move still owns (compare-and-set),
    so a row taken over meanwhile is never reset to a UID that may no longer exist."""
    if not filas:
        return
    sync.bloquear_carpetas(db, filas[0].buzon_id, filas[0].carpeta, destino)
    for f in filas:
        db.query(MailMensaje).filter(*_esperando(f, destino)).update(
            {
                MailMensaje.carpeta: f.carpeta,
                MailMensaje.uidvalidity: f.uidvalidity,
                MailMensaje.uid: f.uid,
                MailMensaje.entrante: f.entrante,
                MailMensaje.movido_desde: None,
                MailMensaje.movido_at: None,
            },
            synchronize_session=False,
        )
    db.commit()


def _reubicar(db: Session, filas: list[_Fila], log_ids: list[int], copias: dict, destino: str) -> None:
    """What the server moved: under the new UID it answered (COPYUID); without one, the row keeps waiting for the
    destination's sync, unless nothing could tell it apart there (no Message-ID nor `huella`): then it goes, and the
    sync stores the server's copy. Only rows this move still owns; one taken over meanwhile is left as it is."""
    sync.bloquear_carpetas(db, filas[0].buzon_id, filas[0].carpeta, destino)
    for f in filas:
        fila = db.query(MailMensaje).filter(*_esperando(f, destino)).with_for_update().one_or_none()
        if fila is None:
            continue  # the destination's sync took it over already
        if f.uid not in copias:
            # Nothing could ever match it (no Message-ID nor huella: mostly mail stored before the huella existed):
            # waiting, the destination's sync would store the server's copy as a second row. It goes now.
            if not fila.message_id and not fila.huella:
                db.query(MailAdjunto).filter(MailAdjunto.mensaje_id == fila.id).delete(synchronize_session=False)
                db.delete(fila)
            continue
        validez, uid = copias[f.uid]
        en_destino = db.query(MailMensaje).filter(
            MailMensaje.buzon_id == fila.buzon_id, MailMensaje.carpeta == destino, MailMensaje.id != fila.id
        )
        otra = en_destino.filter(MailMensaje.uidvalidity == validez, MailMensaje.uid == uid).first()
        if otra is None and fila.message_id:
            otra = en_destino.filter(
                MailMensaje.message_id == fila.message_id, MailMensaje.uidvalidity != UIDVALIDITY_MOVIENDO
            ).first()
        if otra is not None:  # the destination's sync stored it first
            sync.fusionar(db, fila, otra)
        else:
            fila.uidvalidity, fila.uid, fila.movido_desde, fila.movido_at = validez, uid, None, None
    db.commit()


SIN_REINTENTO = (SinUidplus, CopiadoSinQuitar, CarpetaRenumerada)  # the same for every mail, or a retry re-copies
# The server surely did nothing: it said NO, or the folder was renumbered, or nothing was sent (no UIDPLUS). Anything
# else (a dropped connection, a copy not removed) may have been done.
DEFINITIVOS = (sync.Rechazado, CarpetaRenumerada, SinUidplus)


def _en_lotes(
    db: Session,
    accion: Callable[[list[int]], None],
    filas: list[_Fila],
    resultado: Resultado,
    password: str,
    *,
    log: Optional[tuple[int, str, str]],
    al_confirmar: Callable[[list[_Fila], list[int], dict], None],
    sin_registrar: str,
    antes: Optional[Callable[[list[_Fila]], None]] = None,
    latido: Optional[Callable[[list[_Fila]], None]] = None,
    deshacer: Optional[Callable[[list[_Fila], list[_Fila]], None]] = None,
    incierto: Optional[str] = None,
) -> None:
    """`accion` per batch of UIDs; a failed batch is retried mail by mail, so one bad mail does not fail the others.
    With `log` = (user, mailbox address, destination) the deletion log goes "pendiente" before each batch; `antes`
    runs before the server acts, `latido` right before each server call (the move's claim, verify #2732 d) and
    `deshacer` on what the server surely refused (`DEFINITIVOS`): (never sent, answered NO) - a NO may follow a partial
    move, so those are checked on the server first. A dropped connection may have done it: that mail is left as
    `antes` left it, reported with `incierto`. What `accion` answers (the destination's UIDVALIDITY and
    {old UID: new UID}) reaches `al_confirmar` as {old UID: (uidvalidity, new UID)}."""
    for i in range(0, len(filas), LOTE):
        lote = filas[i : i + LOTE]
        logs = _registrar(db, log[0], log[1], lote, log[2]) if log else {}
        if antes is not None:
            antes(lote)
        copias: dict[int, tuple[int, int]] = {}

        def accion_(filas_: list[_Fila]) -> None:
            if latido is not None:
                latido(filas_)
            respuesta = accion([f.uid for f in filas_])
            if respuesta:
                validez, nuevos = respuesta
                copias.update({viejo: (validez, nuevo) for viejo, nuevo in nuevos.items()})

        rechazadas: list[_Fila] = []  # what the server surely did not do: nothing was sent
        con_no: list[_Fila] = []  # what it answered NO to: maybe partly done (verify #2732)

        def fallo(f: _Fila, e: Exception) -> None:
            if isinstance(e, DEFINITIVOS):
                (con_no if isinstance(e, sync.Rechazado) else rechazadas).append(f)
            elif incierto is not None and not isinstance(e, CopiadoSinQuitar):  # that one says where to look
                resultado.fallo(f.id, incierto)
                return
            resultado.fallo(f.id, _sin_password(e, password))

        try:
            accion_(lote)
            confirmadas = lote
        except SIN_REINTENTO as e:
            for f in lote:
                fallo(f, e)
            confirmadas = []
        except Exception:  # noqa: BLE001 - find which mail of the batch the server refuses
            confirmadas = []
            for f in lote:
                try:
                    accion_([f])
                    confirmadas.append(f)
                except Exception as e:  # noqa: BLE001 - reported for that mail, without the password
                    fallo(f, e)
        hechas = {f.id for f in confirmadas}
        _soltar(db, [logs[f.id] for f in lote if f.id in logs and f.id not in hechas])
        if deshacer is not None and (rechazadas or con_no):
            deshacer(rechazadas, con_no)
        if not confirmadas:
            continue
        try:
            al_confirmar(confirmadas, [logs[f.id] for f in confirmadas if f.id in logs], copias)
            resultado.ok.extend(f.id for f in confirmadas)
        except Exception as e:  # noqa: BLE001 - done on the server; the pending log is settled by the next pass
            db.rollback()
            logger.warning("mail: acción hecha en el servidor sin registrar en Pricing: %s", type(e).__name__)
            for f in confirmadas:
                resultado.fallo(f.id, sin_registrar)


def _en_servidor(
    db: Session,
    usuario: Usuario,
    ids: list[int],
    *,
    borrar_: bool,
    destino: Optional[str] = None,
    para_siempre: bool = False,
) -> Resultado:
    resultado = Resultado()
    filas = []
    for m in _visibles(db, usuario, ids, resultado):
        if m.uidvalidity in (UIDVALIDITY_LOCAL, UIDVALIDITY_MOVIENDO):
            resultado.fallo(m.id, "Todavía no está en el servidor de mail: probá en un par de minutos")
        else:
            filas.append(_fila(m))
    por_buzon: dict[int, list[_Fila]] = defaultdict(list)
    for f in filas:
        por_buzon[f.buzon_id].append(f)
    buzones = {
        b.id: (b.imap_host, b.imap_puerto, b.usuario, b.password_cifrada, b.direccion, b.carpeta_enviados)
        for b in db.query(MailBuzon).filter(MailBuzon.id.in_(list(por_buzon)))
    }
    db.commit()  # give the connection back to the pool while the servers answer
    for buzon_id, del_buzon in por_buzon.items():
        host, puerto, login, token, direccion, enviados = buzones[buzon_id]
        password = ""
        try:
            password = cifrador_mail().descifrar(token)
            conexion = conectar(host, puerto, login, password)
        except Exception as e:  # noqa: BLE001 - this mailbox's mail fails; the others go on
            for f in del_buzon:
                resultado.fallo(f.id, f"No se pudo conectar al servidor de mail: {_sin_password(e, password)}")
            continue
        try:
            _en_buzon(
                db, usuario, conexion, direccion, enviados, del_buzon, resultado, borrar_, destino, para_siempre,
                password,
            )  # fmt: skip
        finally:
            conexion.cerrar()
    sync.avisar(SessionLocal, set(por_buzon))
    resultado.ok.sort(key=ids.index)
    resultado.fallidos.sort(key=lambda f: ids.index(f["id"]))
    return resultado


def _en_buzon(
    db, usuario, conexion, direccion, enviados, filas, resultado, borrar_, destino, para_siempre, password
) -> None:
    try:
        carpetas = conexion.carpetas()
    except Exception as e:  # noqa: BLE001
        for f in filas:
            resultado.fallo(f.id, f"El servidor de mail no respondió: {_sin_password(e, password)}")
        return
    nombres = {n for n, _ in carpetas}
    tacho = papelera(carpetas) if borrar_ else None
    if not borrar_:
        motivo = None
        if destino not in nombres:
            motivo = f"El servidor no tiene la carpeta {destino}"
        elif destino == papelera(carpetas):
            motivo = "Para mandarlo a la Papelera usá Borrar: así queda registro de lo borrado"
        if motivo:
            for f in filas:
                resultado.fallo(f.id, motivo)
            return
        en_papelera, ya_ahi = papelera(carpetas), [f for f in filas if f.carpeta == destino]
        for f in ya_ahi:
            resultado.fallo(f.id, f"Ya está en {destino}")
        desde_papelera = [f for f in filas if en_papelera is not None and f.carpeta == en_papelera]
        for f in desde_papelera:
            resultado.fallo(f.id, "Está en la Papelera: en Pricing la Papelera es de solo lectura")
        filas = [f for f in filas if f not in ya_ahi and f not in desde_papelera]
    # The UIDVALIDITY each mail was read under goes with it: the read-write SELECT checks it (verify #2727).
    grupos: dict[tuple[str, int], list[_Fila]] = defaultdict(list)
    for f in filas:
        grupos[(f.carpeta, f.uidvalidity)].append(f)
    for (carpeta, validez), del_grupo in grupos.items():
        log, sin_registrar = None, "Se hizo en el servidor; Pricing lo termina de registrar en el próximo repaso"
        extra: dict = {}
        if not borrar_:
            # The rows wait in the destination before the server moves them: the destination's sync finishes what a
            # failure here leaves (mail-todas-las-carpetas S3).
            entrante = destino != enviados  # the Sent folder holds sent mail; every other, received
            accion = lambda uids, c=carpeta, v=validez: conexion.mover(c, uids, destino, v)  # noqa: E731
            confirmar = lambda hechas, logs, copias: _reubicar(db, hechas, logs, copias, destino)  # noqa: E731
            extra = {
                "antes": lambda lote: _a_esperar(db, lote, destino, entrante),
                "latido": lambda lote: _latido(db, lote, destino),
                "deshacer": lambda seguras, con_no: _de_vuelta(db, seguras + _siguen(conexion, con_no), destino),
                "incierto": "Se cortó la conexión con el servidor: Pricing confirma en el próximo repaso si se movió",
            }
        elif tacho is not None and carpeta != tacho:
            accion = lambda uids, c=carpeta, v=validez: conexion.mover(c, uids, tacho, v)  # noqa: E731
            log, confirmar = (
                (usuario.id, direccion, f"papelera:{tacho}"),
                (lambda hechas, logs, copias: _quitar(db, hechas, logs)),
            )
        elif not para_siempre:  # inside the Trash, or no Trash at all: gone for good, so confirmed twice
            motivo = "Está en la Papelera" if tacho is not None else "El servidor no tiene Papelera"
            for f in del_grupo:
                resultado.fallo(f.id, f"{motivo}: se borra para siempre. Confirmalo para borrarlo")
            continue
        else:  # from the Trash (confirmed), or no Trash at all
            accion = lambda uids, c=carpeta, v=validez: conexion.borrar(c, uids, v)  # noqa: E731
            log, confirmar = (
                (usuario.id, direccion, "expunge"),
                (lambda hechas, logs, copias: _quitar(db, hechas, logs)),
            )
        _en_lotes(
            db, accion, del_grupo, resultado, password, log=log, al_confirmar=confirmar, sin_registrar=sin_registrar,
            **extra,
        )  # fmt: skip


def borrar(db: Session, usuario: Usuario, ids: list[int], para_siempre: bool = False) -> Resultado:
    return _en_servidor(db, usuario, ids, borrar_=True, para_siempre=para_siempre)


def mover(db: Session, usuario: Usuario, ids: list[int], destino: str, dejar_enviados: bool = False) -> Resultado:
    """`dejar_enviados`: our own mail among `ids` is neither moved nor reported (moving a whole conversation). Outside
    Enviados it would become received mail, and the CRM would take it for a customer's."""
    if dejar_enviados:
        enviados = db.query(MailMensaje.id).filter(
            MailMensaje.id.in_(ids),
            MailMensaje.entrante.is_(False),
            MailMensaje.buzon_id.in_(bandeja.buzon_ids(db, usuario)),  # another's mail fails as not found, below
        )
        propios = {i for (i,) in enviados}
        ids = [i for i in ids if i not in propios]
    return _en_servidor(db, usuario, ids, borrar_=False, destino=destino)


def carpetas_de(db: Session, buzon: MailBuzon) -> list[dict]:
    """The mailbox's server folders: the Trash marked, and which ones mail can be moved to. The DB connection goes
    back to the pool before the server is asked."""
    host, puerto, login, token = buzon.imap_host, buzon.imap_puerto, buzon.usuario, buzon.password_cifrada
    db.commit()
    password = cifrador_mail().descifrar(token)
    conexion = conectar(host, puerto, login, password)
    try:
        lista = conexion.carpetas()
    finally:
        conexion.cerrar()
    tacho, destinos = papelera(lista), _destinos(lista)
    return [{"nombre": n, "papelera": n == tacho, "destino": n in destinos} for n, _ in lista]
