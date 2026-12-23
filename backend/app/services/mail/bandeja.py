"""Mail E3 (handoffs/mail-imap-plan.md §2): what a user with `mail.ver` reads. Only the mailboxes assigned to them or
to one of their roles (main or additional); any other mailbox does not exist for them (404, never 403, so its
existence does not leak). Every read is audited. Attachments are fetched from the server on demand, read-only.
"""

from __future__ import annotations

import ssl
from typing import Optional

from email_reply_parser import EmailReplyParser
from imap_tools import AND, MailBox
from sqlalchemy import String, and_, cast, exists, func, or_
from sqlalchemy.orm import Session, defer

from app.core.secretos import cifrador_mail
from app.models.auditoria import (
    ENTIDAD_MAIL_BUZON,
    ENTIDAD_MAIL_MENSAJE,
    ENTIDAD_POR_TIPO,
    Auditoria,
    TipoAccion,
)
from app.models.mail_buzon import MailBuzon, MailBuzonAsignacion
from app.models.mail_mensaje import MailAdjunto, MailMensaje, MailSyncEstado
from app.models.usuario import Usuario
from app.models.usuario_rol_adicional import UsuarioRolAdicional
from app.services.permisos_service import verificar_permiso

TIMEOUT_SEGUNDOS = 30
LARGO_EXTRACTO = 200
# The audit actions about a mailbox or a mail, and those that are only the mailbox's setup (Configuración → Mail).
TIPOS_MAIL = frozenset(t for t, e in ENTIDAD_POR_TIPO.items() if e in (ENTIDAD_MAIL_BUZON, ENTIDAD_MAIL_MENSAJE))
TIPOS_CONFIGURACION = (TipoAccion.MAIL_BUZON_CREADO, TipoAccion.MAIL_BUZON_EDITADO, TipoAccion.MAIL_BUZON_ASIGNADO)


class AdjuntoNoDisponible(LookupError):
    """The server no longer has the message where Pricing read it (renumbered folder, deleted mail)."""


def rol_ids(db: Session, usuario: Usuario) -> list[int]:
    """The user's main role and the additional ones."""
    roles = [usuario.rol_id] if usuario.rol_id else []
    roles += [r for (r,) in db.query(UsuarioRolAdicional.rol_id).filter(UsuarioRolAdicional.usuario_id == usuario.id)]
    return roles


def buzon_ids(db: Session, usuario: Usuario) -> list[int]:
    """The active mailboxes assigned to the user or to any of their roles."""
    roles = rol_ids(db, usuario)
    condicion = MailBuzonAsignacion.usuario_id == usuario.id
    if roles:
        condicion = or_(condicion, MailBuzonAsignacion.rol_id.in_(roles))
    return sorted(
        {
            b
            for (b,) in db.query(MailBuzonAsignacion.buzon_id)
            .join(MailBuzon, MailBuzon.id == MailBuzonAsignacion.buzon_id)
            .filter(condicion, MailBuzon.activo.is_(True))
        }
    )


def auditoria_visible(db: Session, usuario: Usuario):
    """SQL condition on a query over `Auditoria`: a mail row (To, CC, subject, who read what) only shows to who reads
    its mailbox in Mail (`mail.ver` and `buzon_ids`). `mail.administrar` adds the setup rows of every mailbox, as in
    Configuración → Mail, never the mail. A row whose mailbox is not known (a link or close of a deleted mail) shows to
    nobody. Every other action passes."""
    visibles = [Auditoria.tipo_accion.notin_(TIPOS_MAIL)]
    if verificar_permiso(db, usuario, "mail.administrar"):
        visibles.append(Auditoria.tipo_accion.in_(TIPOS_CONFIGURACION))
    ids = buzon_ids(db, usuario) if verificar_permiso(db, usuario, "mail.ver") else []
    if ids:
        # Compared as text: Postgres may read the JSON of other actions before it applies the action filter.
        leido_en = cast(Auditoria.valores_nuevos["buzon_id"].as_string(), String)
        visibles += [
            and_(Auditoria.entidad_tipo == ENTIDAD_MAIL_BUZON, Auditoria.entidad_id.in_(ids)),
            and_(
                Auditoria.entidad_tipo == ENTIDAD_MAIL_MENSAJE,
                exists().where(MailMensaje.id == Auditoria.entidad_id, MailMensaje.buzon_id.in_(ids)),
            ),
            # a read row names its mailbox: it outlives the mail
            and_(Auditoria.tipo_accion == TipoAccion.MAIL_LEIDO, leido_en.in_([str(i) for i in ids])),
        ]
    return or_(*visibles)


def usuarios_del_buzon(db: Session, buzon_id: int) -> set[int]:
    """Who sees an active mailbox: the rule of `buzon_ids` read the other way (assigned directly, or by a main or
    additional role). Only they are told to reload when its mail changes."""
    if not db.query(MailBuzon.id).filter(MailBuzon.id == buzon_id, MailBuzon.activo.is_(True)).first():
        return set()
    asignaciones = db.query(MailBuzonAsignacion.usuario_id, MailBuzonAsignacion.rol_id).filter(
        MailBuzonAsignacion.buzon_id == buzon_id
    )
    usuarios, roles = set(), set()
    for usuario_id, rol_id in asignaciones:
        if usuario_id is not None:
            usuarios.add(usuario_id)
        if rol_id is not None:
            roles.add(rol_id)
    if roles:
        usuarios |= {u for (u,) in db.query(Usuario.id).filter(Usuario.rol_id.in_(roles))}
        usuarios |= {
            u for (u,) in db.query(UsuarioRolAdicional.usuario_id).filter(UsuarioRolAdicional.rol_id.in_(roles))
        }
    return usuarios


def mis_buzones(db: Session, usuario: Usuario) -> list[MailBuzon]:
    ids = buzon_ids(db, usuario)
    if not ids:
        return []
    return db.query(MailBuzon).filter(MailBuzon.id.in_(ids)).order_by(MailBuzon.direccion).all()


def extracto(texto: Optional[str]) -> str:
    return " ".join((visible(texto) or "").split())[:LARGO_EXTRACTO]


def visible(texto: Optional[str]) -> Optional[str]:
    """The new text of a message, without the quoted reply and the signature separator below it."""
    if not texto:
        return texto
    return EmailReplyParser.parse_reply(texto).strip()


SPAM = ("spam", "junk", "correo no deseado")  # a folder's last name, when the server flags none \\Junk


def _apartadas(db: Session, ids: list[int]) -> dict[int, list[str]]:
    """Per mailbox, its Trash and Spam folders (LIST flags \\Trash / \\Junk, else a usual name)."""
    from app.services.mail.sync import papelera  # sync imports this module

    por_buzon: dict[int, list[tuple[str, list[str], Optional[str]]]] = {}
    for e in db.query(MailSyncEstado).filter(MailSyncEstado.buzon_id.in_(ids or [-1])):
        por_buzon.setdefault(e.buzon_id, []).append((e.carpeta, e.atributos or [], e.delimitador))
    apartadas: dict[int, list[str]] = {}
    for buzon_id, carpetas in por_buzon.items():
        tacho = papelera([(n, f) for n, f, _ in carpetas])
        nombres = {tacho} - {None}
        for nombre, flags, delimitador in carpetas:
            ultimo = nombre.split(delimitador)[-1] if delimitador else nombre
            if any(f.lower() == "\\junk" for f in flags) or ultimo.lower() in SPAM:
                nombres.add(nombre)
        if nombres:
            apartadas[buzon_id] = sorted(nombres)
    return apartadas


def _filtrada(
    db: Session,
    usuario: Usuario,
    *,
    buzon_id: Optional[int],
    carpeta: Optional[str],
    q: Optional[str],
    vinculo: Optional[str] = None,
    cliente_cust_id: Optional[int] = None,
    proveedor_id: Optional[int] = None,
    no_leidos: bool = False,
    carpeta_servidor: Optional[str] = None,
):
    """The user's mail under the list's filters; None when `buzon_id` is not one of the user's mailboxes.
    `carpeta_servidor` is one folder of the server, as the folder tree shows it."""
    ids = buzon_ids(db, usuario)
    if buzon_id is not None:
        if buzon_id not in ids:
            return None
        ids = [buzon_id]
    consulta = db.query(MailMensaje).filter(MailMensaje.buzon_id.in_(ids or [-1]))
    if carpeta_servidor is None:  # Trash and Spam show only in their own folder, never in Todos nor a ficha
        for buzon_id_, nombres in _apartadas(db, ids).items():
            consulta = consulta.filter(~and_(MailMensaje.buzon_id == buzon_id_, MailMensaje.carpeta.in_(nombres)))
    # Received and Sin leer stay the INBOX (mail-todas-las-carpetas S2): spam or archived mail is seen in its folder.
    if carpeta == "recibidos":
        consulta = consulta.filter(MailMensaje.carpeta == "INBOX")
    elif carpeta == "enviados":
        consulta = consulta.filter(MailMensaje.entrante.is_(False))
    if carpeta_servidor is not None:
        consulta = consulta.filter(MailMensaje.carpeta == carpeta_servidor)
    if no_leidos:  # Mis pendientes and the inbox's "Sin leer": received mail not read yet, of INBOX or the open folder
        consulta = consulta.filter(MailMensaje.entrante.is_(True), MailMensaje.leido.is_(False))
        if carpeta_servidor is None:
            consulta = consulta.filter(MailMensaje.carpeta == "INBOX")
    if vinculo == "sin_vincular":
        consulta = consulta.filter(MailMensaje.cliente_cust_id.is_(None), MailMensaje.proveedor_id.is_(None))
    if cliente_cust_id is not None:
        consulta = consulta.filter(MailMensaje.cliente_cust_id == cliente_cust_id)
    if proveedor_id is not None:
        consulta = consulta.filter(MailMensaje.proveedor_id == proveedor_id)
    if q:
        literal = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        patron = f"%{literal}%"
        consulta = consulta.filter(
            or_(
                MailMensaje.asunto.ilike(patron, escape="\\"),
                MailMensaje.de.ilike(patron, escape="\\"),
                MailMensaje.de_nombre.ilike(patron, escape="\\"),
            )
        )
    return consulta


NUEVOS_PRIMERO = (MailMensaje.fecha.desc().nulls_last(), MailMensaje.id.desc())


def listar(
    db: Session, usuario: Usuario, *, offset: int, limit: int, **filtros
) -> Optional[tuple[int, list[MailMensaje]]]:
    """(total, page) newest first; None when `buzon_id` is not one of the user's mailboxes."""
    consulta = _filtrada(db, usuario, **filtros)
    if consulta is None:
        return None
    total = consulta.count()
    pagina = (
        consulta.options(defer(MailMensaje.html))  # a page shows an excerpt of the text, never the HTML
        .order_by(*NUEVOS_PRIMERO)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return total, pagina


def seleccion(db: Session, usuario: Usuario, *, tope: int, **filtros) -> Optional[tuple[int, list[int]]]:
    """(total, ids newest first, at most `tope`): "select every mail of this filter" for the bulk actions."""
    consulta = _filtrada(db, usuario, **filtros)
    if consulta is None:
        return None
    ids = [i for (i,) in consulta.with_entities(MailMensaje.id).order_by(*NUEVOS_PRIMERO).limit(tope)]
    return consulta.count(), ids


def no_leidos(db: Session, usuario: Usuario, buzon_id: Optional[int] = None) -> int:
    """Received mail not read yet in the user's mailboxes (or in `buzon_id`, when it is one of theirs)."""
    ids = buzon_ids(db, usuario)
    if buzon_id is not None:
        ids = [buzon_id] if buzon_id in ids else []
    if not ids:
        return 0
    return (
        db.query(MailMensaje)
        .filter(
            MailMensaje.buzon_id.in_(ids),
            MailMensaje.entrante.is_(True),
            MailMensaje.carpeta == "INBOX",
            MailMensaje.leido.is_(False),
        )
        .count()
    )


def carpetas(db: Session, usuario: Usuario) -> list[dict]:
    """The folder tree of the user's mailboxes (mail-todas-las-carpetas S2): the folders the server still has, INBOX
    first, then Sent, then the rest by name, each with its received mail not read yet."""
    from app.services.mail.sync import papelera  # sync imports this module

    ids = buzon_ids(db, usuario)
    if not ids:
        return []
    estados = (
        db.query(MailSyncEstado)
        .filter(MailSyncEstado.buzon_id.in_(ids), MailSyncEstado.en_servidor.is_(True))
        .order_by(MailSyncEstado.buzon_id, MailSyncEstado.carpeta)
        .all()
    )
    sin_leer = dict(
        ((b, c), n)
        for b, c, n in db.query(MailMensaje.buzon_id, MailMensaje.carpeta, func.count(MailMensaje.id))
        .filter(MailMensaje.buzon_id.in_(ids), MailMensaje.entrante.is_(True), MailMensaje.leido.is_(False))
        .group_by(MailMensaje.buzon_id, MailMensaje.carpeta)
    )
    enviados = dict(db.query(MailBuzon.id, MailBuzon.carpeta_enviados).filter(MailBuzon.id.in_(ids)))
    resultado = []
    for buzon_id in sorted({e.buzon_id for e in estados}):
        del_buzon = [e for e in estados if e.buzon_id == buzon_id]
        tacho = papelera([(e.carpeta, e.atributos or []) for e in del_buzon])
        sent = {e.carpeta for e in del_buzon if any(f.lower() == "\\sent" for f in e.atributos or [])}
        sent |= {enviados.get(buzon_id)} - {None}
        orden = sorted(del_buzon, key=lambda e: (e.carpeta != "INBOX", e.carpeta not in sent, e.carpeta.lower()))
        resultado += [
            {
                "buzon_id": buzon_id,
                "nombre": e.carpeta,
                "delimitador": e.delimitador,
                "papelera": e.carpeta == tacho,
                "enviados": e.carpeta in sent,
                "no_leidos": 0 if e.carpeta == tacho else sin_leer.get((buzon_id, e.carpeta), 0),  # no read state
            }
            for e in orden
        ]
    return resultado


def mensaje_visible(db: Session, usuario: Usuario, mensaje_id: int) -> Optional[MailMensaje]:
    m = db.get(MailMensaje, mensaje_id)
    if m is None or m.buzon_id not in buzon_ids(db, usuario):
        return None
    return m


def hilo(db: Session, m: MailMensaje) -> list[MailMensaje]:
    if not m.hilo_id:
        return [m]
    return (
        db.query(MailMensaje)
        .filter(MailMensaje.buzon_id == m.buzon_id, MailMensaje.hilo_id == m.hilo_id)
        .order_by(MailMensaje.fecha.asc().nulls_first(), MailMensaje.id)
        .all()
    )


def adjuntos(db: Session, mensaje_id: int) -> list[MailAdjunto]:
    return db.query(MailAdjunto).filter(MailAdjunto.mensaje_id == mensaje_id).order_by(MailAdjunto.indice).all()


def marcar_leido(db: Session, m: MailMensaje) -> None:
    """Opened in Pricing: read at once, and pending until `mail.sync` flags it \\Seen on the server (never waits for the
    server here). Also when it already read as read: it may have been marked unread in webmail meanwhile. Sent mail is
    always read."""
    if m.entrante and not (m.leido and m.leido_pendiente):
        m.leido, m.leido_pendiente = True, True


def marcar_no_leido(db: Session, m: MailMensaje) -> None:
    """Marked unread in Pricing (bulk action): unread at once, and pending until `mail.sync` clears its \\Seen on the
    server. Sent mail is always read."""
    if m.entrante and (m.leido or not m.leido_pendiente):
        m.leido, m.leido_pendiente = False, True


def auditar_lectura(db: Session, usuario: Usuario, m: MailMensaje) -> None:
    db.add(
        Auditoria(
            usuario_id=usuario.id,
            tipo_accion=TipoAccion.MAIL_LEIDO,
            entidad_tipo=ENTIDAD_MAIL_MENSAJE,
            entidad_id=m.id,
            valores_nuevos={"buzon_id": m.buzon_id},
        )
    )
    db.commit()


def bajar_adjunto(
    host: str, puerto: int, usuario: str, password: str, carpeta: str, uidvalidity: int, uid: int, indice: int
) -> bytes:
    mb = MailBox(host, puerto, timeout=TIMEOUT_SEGUNDOS, ssl_context=ssl.create_default_context())
    try:
        mb.login(usuario, password, initial_folder=None)
        mb.folder.set(carpeta, readonly=True)
        actual = int(mb.folder.status(carpeta, ["UIDVALIDITY"])["UIDVALIDITY"])
        if actual != uidvalidity:
            raise AdjuntoNoDisponible()
        for m in mb.fetch(AND(uid=str(uid)), mark_seen=False):
            if int(m.uid) == uid and indice < len(m.attachments):
                return m.attachments[indice].payload
        raise AdjuntoNoDisponible()
    finally:
        try:
            mb.logout()
        except Exception:  # noqa: BLE001
            pass


def contenido_adjunto(db: Session, m: MailMensaje, indice: int) -> bytes:
    """The attachment's bytes, read from the server now. The DB session is released during the server call."""
    buzon = db.get(MailBuzon, m.buzon_id)
    password = cifrador_mail().descifrar(buzon.password_cifrada)
    login = (buzon.imap_host, buzon.imap_puerto, buzon.usuario)  # plain values: nothing reloads after the commit
    carpeta, uidvalidity, uid = m.carpeta, m.uidvalidity, m.uid
    db.commit()
    return bajar_adjunto(*login, password, carpeta, uidvalidity, uid, indice)
