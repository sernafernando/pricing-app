"""Mail bulk actions (handoffs/mail-acciones-masivas-tarea.md S2-S5): read / unread, delete, move and link to a
customer, on the mail selected in the inbox.

- Read / unread changes Pricing at once and the server on the next `mail.sync` pass (the #2718 pending path).
- Delete MOVEs to the server's Trash (found like the Sent folder). Without a Trash, and from inside the Trash (only with
  `para_siempre`), the mail goes for good: \\Deleted plus a UID EXPUNGE of exactly those UIDs, refused without UIDPLUS.
  Trash is never purged. Every deleted mail is logged in `mail_borrados`.
- Move MOVEs to another folder of the mailbox. The mail leaves Pricing's lists, which only follow INBOX and Sent.

Server work goes per mailbox and folder, in batches of `LOTE`, with the DB session released while the server answers.
A failed batch is retried mail by mail; only what the server confirmed is logged and removed here, one commit per
batch, so a failure never loses local state. The open inboxes of the mailboxes' users reload (SSE)."""

from __future__ import annotations

import logging
from collections import defaultdict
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
from app.services.mail.sync import UIDVALIDITY_LOCAL, CopiadoSinQuitar, SinUidplus, _sin_password

logger = logging.getLogger(__name__)

__all__ = ["CopiadoSinQuitar", "SinUidplus", "papelera", "marcar", "vincular", "borrar", "mover", "carpetas_de"]

LOTE = 50  # UIDs per server command
MAX_SELECCION = 1000  # mails per request, and what "select all of this filter" takes
PAPELERAS = (
    "INBOX.Trash",
    "Trash",
    "INBOX.Papelera",
    "Papelera",
    "INBOX.Deleted Items",
    "Deleted Items",
    "INBOX.Deleted Messages",
    "Deleted Messages",
)
NO_ENCONTRADO = "Mail no encontrado"

conectar: Callable[[str, int, str, str], object] = sync.conectar_imap


@dataclass
class Resultado:
    ok: list[int] = field(default_factory=list)
    fallidos: list[dict] = field(default_factory=list)

    def fallo(self, mensaje_id: int, error: str) -> None:
        self.fallidos.append({"id": mensaje_id, "error": error})


def papelera(carpetas: list[tuple[str, list[str]]]) -> Optional[str]:
    """The Trash: the folder flagged special-use \\Trash, else a usual name."""
    for nombre, flags in carpetas:
        if any(f.lower() == "\\trash" for f in flags):
            return nombre
    nombres = {nombre for nombre, _ in carpetas}
    return next((n for n in PAPELERAS if n in nombres), None)


def _seguidas(carpetas: list[tuple[str, list[str]]], enviados: Optional[str]) -> set[str]:
    """The folders `mail.sync` reads (INBOX and the Sent folder): moving there would come back with the wrong direction
    or under a new UID, so they are no destination."""
    flagged = {n for n, flags in carpetas if any(f.lower() == "\\sent" for f in flags)}
    return {sync.INBOX} | flagged | ({enviados} if enviados else set())


def _destinos(carpetas: list[tuple[str, list[str]]], enviados: Optional[str]) -> set[str]:
    """Where mail can be moved: every server folder but the Trash (Delete goes there, logged) and the followed ones."""
    return {n for n, _ in carpetas} - _seguidas(carpetas, enviados) - {papelera(carpetas)}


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


def vincular(db: Session, usuario: Usuario, ids: list[int], cliente_cust_id: int) -> Resultado:
    """Each mail through the single-mail link (its address joins the customer's contacts, its mail gets linked)."""
    resultado = Resultado()
    filas = _visibles(db, usuario, ids, resultado)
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
    asunto: Optional[str]
    fecha: object


def _fila(m: MailMensaje) -> _Fila:
    return _Fila(m.id, m.buzon_id, m.carpeta, m.uidvalidity, m.uid, m.message_id, m.de, list(m.para or []),
                 list(m.cc or []), m.asunto, m.fecha)  # fmt: skip


def _quitar(db: Session, usuario_id: int, direccion: str, filas: list[_Fila], destino_log: Optional[str]) -> None:
    """What the server confirmed: logged (a delete) and removed here, in one commit."""
    sync.bloquear_carpeta(db, filas[0].buzon_id, filas[0].carpeta)
    if destino_log is not None:
        db.add_all(
            MailBorrado(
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
                asunto=f.asunto,
                fecha=f.fecha,
                destino=destino_log,
            )  # fmt: skip
            for f in filas
        )
    ids = [f.id for f in filas]
    db.query(MailAdjunto).filter(MailAdjunto.mensaje_id.in_(ids)).delete(synchronize_session=False)
    db.query(MailMensaje).filter(MailMensaje.id.in_(ids)).delete(synchronize_session=False)
    db.commit()


def _en_lotes(
    accion: Callable[[list[int]], None],
    filas: list[_Fila],
    resultado: Resultado,
    al_confirmar: Callable[[list[_Fila]], None],
    password: str,
) -> None:
    """`accion` per batch of UIDs; a failed batch is retried mail by mail, so one bad mail does not fail the others."""
    for i in range(0, len(filas), LOTE):
        lote = filas[i : i + LOTE]
        try:
            accion([f.uid for f in lote])
            confirmadas = lote
        except (SinUidplus, CopiadoSinQuitar) as e:  # same for every mail, or a retry would copy them again
            for f in lote:
                resultado.fallo(f.id, str(e))
            continue
        except Exception:  # noqa: BLE001 - find which mail of the batch the server refuses
            confirmadas = []
            for f in lote:
                try:
                    accion([f.uid])
                    confirmadas.append(f)
                except Exception as e:  # noqa: BLE001 - reported for that mail, without the password
                    resultado.fallo(f.id, _sin_password(e, password))
        if confirmadas:
            al_confirmar(confirmadas)
            resultado.ok.extend(f.id for f in confirmadas)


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
        if m.uidvalidity == UIDVALIDITY_LOCAL:
            resultado.fallo(m.id, "Todavía no está en el servidor de mail: probá cuando aparezca en Enviados")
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
                db,
                usuario,
                conexion,
                direccion,
                enviados,
                del_buzon,
                resultado,
                borrar_,
                destino,
                para_siempre,
                password,
            )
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
        elif destino in _seguidas(carpetas, enviados):
            motivo = f"Pricing ya muestra {destino}: elegí otra carpeta"
        if motivo:
            for f in filas:
                resultado.fallo(f.id, motivo)
            return
    por_carpeta: dict[str, list[_Fila]] = defaultdict(list)
    for f in filas:
        por_carpeta[f.carpeta].append(f)
    for carpeta, de_la_carpeta in por_carpeta.items():
        try:
            validez = conexion.uidvalidity(carpeta)
        except Exception as e:  # noqa: BLE001
            for f in de_la_carpeta:
                resultado.fallo(f.id, f"El servidor de mail no respondió: {_sin_password(e, password)}")
            continue
        vigentes = []
        for f in de_la_carpeta:
            if f.uidvalidity != validez:
                resultado.fallo(f.id, "La carpeta cambió en el servidor: esperá la próxima sincronización")
            else:
                vigentes.append(f)
        if not vigentes:
            continue
        if not borrar_:
            accion, log = (lambda uids, c=carpeta: conexion.mover(c, uids, destino)), None
        elif tacho is not None and carpeta != tacho:
            accion, log = (lambda uids, c=carpeta: conexion.mover(c, uids, tacho)), f"papelera:{tacho}"
        elif tacho is not None and not para_siempre:  # inside the Trash: gone for good
            for f in vigentes:
                resultado.fallo(f.id, "Está en la Papelera: se borra para siempre. Confirmalo para borrarlo")
            continue
        else:  # from the Trash (confirmed), or no Trash at all
            accion, log = (lambda uids, c=carpeta: conexion.borrar(c, uids)), "expunge"
        _en_lotes(
            accion,
            vigentes,
            resultado,
            lambda confirmadas, log=log: _quitar(db, usuario.id, direccion, confirmadas, log),
            password,
        )


def borrar(db: Session, usuario: Usuario, ids: list[int], para_siempre: bool = False) -> Resultado:
    return _en_servidor(db, usuario, ids, borrar_=True, para_siempre=para_siempre)


def mover(db: Session, usuario: Usuario, ids: list[int], destino: str) -> Resultado:
    return _en_servidor(db, usuario, ids, borrar_=False, destino=destino)


def carpetas_de(db: Session, buzon: MailBuzon) -> list[dict]:
    """The mailbox's server folders: the Trash marked, and which ones mail can be moved to. The DB connection goes
    back to the pool before the server is asked."""
    host, puerto, login, token, enviados = (
        buzon.imap_host, buzon.imap_puerto, buzon.usuario, buzon.password_cifrada, buzon.carpeta_enviados,
    )  # fmt: skip
    db.commit()
    password = cifrador_mail().descifrar(token)
    conexion = conectar(host, puerto, login, password)
    try:
        lista = conexion.carpetas()
    finally:
        conexion.cerrar()
    tacho, destinos = papelera(lista), _destinos(lista, enviados)
    return [{"nombre": n, "papelera": n == tacho, "destino": n in destinos} for n, _ in lista]
