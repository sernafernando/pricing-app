"""A seller's identity hangs from their legajo (CRM D4 §6, owner L-owner 09/12 15:20): the GBP vendedor, the company
WhatsApp numbers and the Anura extension, assigned in one place. Each link keeps ONE source of truth, so whatever
already reads it is unchanged:
- GBP vendedor: `usuarios.sm_id` of the legajo's user, written with `usuario_vendedor.aplicar` (validated, audited);
- WhatsApp numbers: `whatsapp_phones.sm_id`, a line is the legajo's when it carries the legajo user's vendedor; NULL is
  a shared line;
- Anura extension: `rrhh_empleados.anura_cuenta_id`.

An extension, a number or a vendedor belongs to at most one legajo: taking one from another legajo needs `mover`.
One save writes the three in one transaction; every change goes to the legajo history (and the vendedor also to the
usuario-vendedor audit)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.orm import Session

from app.models.anura import AnuraLlamada
from app.models.rrhh_empleado import RRHHEmpleado
from app.models.rrhh_legajo_historial import RRHHLegajoHistorial
from app.models.usuario import Usuario
from app.models.whatsapp import WhatsappPhone
from app.services import cliente_contacto, usuario_vendedor

# How far back an Anura account counts as in use (bounded aggregate over the indexed `fecha`).
DIAS_ANURA = 90
SIN_USUARIO = "El legajo no tiene usuario: creale uno para asignarle vendedor o números"
SIN_VENDEDOR = "El legajo no tiene vendedor: asignale uno para asignarle números"
CONCURRENTE = "Otro cambio asignó lo mismo recién: recargá el legajo y volvé a guardar"


class UnificacionError(ValueError):
    """A save the rules refuse; `status` is the HTTP status the router answers with."""

    def __init__(self, mensaje: str, status: int = 422) -> None:
        super().__init__(mensaje)
        self.status = status


def _dueno(empleado: Optional[RRHHEmpleado]) -> Optional[Dict[str, Any]]:
    if empleado is None:
        return None
    return {"empleado_id": empleado.id, "legajo": empleado.legajo, "nombre": empleado.nombre_completo}


def _texto_dueno(empleado: RRHHEmpleado) -> str:
    return f"legajo {empleado.legajo} ({empleado.nombre_completo})"


def _legajos_de_usuarios(db: Session, usuario_ids: Iterable[int]) -> Dict[int, RRHHEmpleado]:
    """The legajo of each user that has one."""
    ids = set(usuario_ids)
    if not ids:
        return {}
    return {e.usuario_id: e for e in db.scalars(select(RRHHEmpleado).where(RRHHEmpleado.usuario_id.in_(ids)))}


def _legajos_por_vendedor(db: Session, sm_ids: Iterable[Optional[int]]) -> Dict[int, RRHHEmpleado]:
    """The legajo whose user is each vendedor."""
    ids = {i for i in sm_ids if i}
    if not ids:
        return {}
    rows = db.execute(
        select(Usuario.sm_id, RRHHEmpleado)
        .join(RRHHEmpleado, RRHHEmpleado.usuario_id == Usuario.id)
        .where(Usuario.sm_id.in_(ids))
        .order_by(RRHHEmpleado.id)
    ).all()
    out: Dict[int, RRHHEmpleado] = {}
    for sm_id, empleado in rows:
        out.setdefault(sm_id, empleado)
    return out


def _nombres_anura(db: Session, cuenta_ids: Optional[Iterable[int]] = None) -> Dict[int, Optional[str]]:
    """Accounts seen in the last DIAS_ANURA days with their latest name (only `cuenta_ids` when given)."""
    desde = datetime.now(timezone.utc) - timedelta(days=DIAS_ANURA)
    consulta = (
        select(AnuraLlamada.cuenta_id, AnuraLlamada.cuenta_nombre, func.max(AnuraLlamada.fecha).label("ultima"))
        .where(AnuraLlamada.fecha >= desde, AnuraLlamada.cuenta_id.isnot(None))
        .group_by(AnuraLlamada.cuenta_id, AnuraLlamada.cuenta_nombre)
        .order_by(func.max(AnuraLlamada.fecha))
    )
    if cuenta_ids is not None:
        consulta = consulta.where(AnuraLlamada.cuenta_id.in_(set(cuenta_ids)))
    nombres: Dict[int, Optional[str]] = {}
    for cuenta_id, nombre, _ in db.execute(consulta):
        nombres[cuenta_id] = nombre  # ordered by last call: the latest name wins
    return nombres


def _empleado(db: Session, empleado_id: int) -> RRHHEmpleado:
    empleado = db.get(RRHHEmpleado, empleado_id)
    if empleado is None:
        raise UnificacionError("Empleado no encontrado", status=404)
    return empleado


def _historial(db: Session, empleado: RRHHEmpleado, campo: str, antes: Any, despues: Any, actor: Usuario) -> None:
    db.add(
        RRHHLegajoHistorial(
            empleado_id=empleado.id,
            campo=campo,
            valor_anterior=None if antes is None else str(antes),
            valor_nuevo=None if despues is None else str(despues),
            usuario_id=actor.id,
        )
    )


def leer(db: Session, empleado_id: int) -> Dict[str, Any]:
    """The legajo's three links with their names. 404 for an unknown legajo."""
    empleado = _empleado(db, empleado_id)
    sm_id = empleado.usuario.sm_id if empleado.usuario is not None else None
    phones = (
        db.scalars(
            select(WhatsappPhone).where(_activa(), WhatsappPhone.sm_id == sm_id).order_by(WhatsappPhone.label)
        ).all()
        if sm_id
        else []
    )
    anura = None
    if empleado.anura_cuenta_id is not None:
        nombre = _nombres_anura(db, [empleado.anura_cuenta_id]).get(empleado.anura_cuenta_id)
        anura = {"cuenta_id": empleado.anura_cuenta_id, "cuenta_nombre": nombre}
    return {
        "empleado_id": empleado.id,
        "usuario_id": empleado.usuario_id,
        "sm_id": sm_id,
        "vendedor": usuario_vendedor.nombres(db, [sm_id]).get(sm_id) if sm_id else None,
        "whatsapp": [{"phone_id": p.id, "label": p.label, "session": p.session} for p in phones],
        "anura": anura,
    }


def opciones(db: Session) -> Dict[str, List[Dict[str, Any]]]:
    """The choices of the three links, each with the legajo that holds it (None when free)."""
    vendedores = cliente_contacto.vendedores_asignables(db)
    phones = db.scalars(select(WhatsappPhone).where(_activa()).order_by(WhatsappPhone.label)).all()
    por_vendedor = _legajos_por_vendedor(db, [i for i, _ in vendedores] + [p.sm_id for p in phones])
    asignadas = {
        e.anura_cuenta_id: e for e in db.scalars(select(RRHHEmpleado).where(RRHHEmpleado.anura_cuenta_id.isnot(None)))
    }
    nombres = _nombres_anura(db)
    cuentas = sorted(set(nombres) | set(asignadas))
    return {
        "vendedores": [{"sm_id": i, "nombre": n, "legajo": _dueno(por_vendedor.get(i))} for i, n in vendedores],
        "whatsapp": [
            {
                "phone_id": p.id,
                "label": p.label,
                "session": p.session,
                "legajo": _dueno(por_vendedor.get(p.sm_id)) if p.sm_id else None,
            }
            for p in phones
        ],
        "anura": [
            {"cuenta_id": c, "cuenta_nombre": nombres.get(c), "legajo": _dueno(asignadas.get(c))} for c in cuentas
        ],
    }


def guardar(
    db: Session,
    empleado_id: int,
    sm_id: Optional[int],
    phone_ids: List[int],
    anura_cuenta_id: Optional[int],
    mover: bool,
    actor: Usuario,
) -> Dict[str, Any]:
    """Write the legajo's three links in one transaction (one commit) and answer them like `leer`. After the save,
    the numbers carrying the legajo's vendedor are exactly `phone_ids`; a number dropped from the list becomes
    shared, and only if it was this legajo's. 404 unknown legajo; 422 seller or numbers without a user, numbers
    without a seller, an unknown or inactive number, an unknown seller; 409 an extension, number or seller held by
    another legajo while `mover` is false (the detail names the holder); with `mover` the holder loses it. A save that
    loses a race for the extension (its unique index, at any flush or the commit) is a 409 too, never a 500."""
    try:
        return _guardar(db, empleado_id, sm_id, phone_ids, anura_cuenta_id, mover, actor)
    except IntegrityError as error:
        db.rollback()
        raise UnificacionError(CONCURRENTE, status=409) from error


def _guardar(
    db: Session,
    empleado_id: int,
    sm_id: Optional[int],
    phone_ids: List[int],
    anura_cuenta_id: Optional[int],
    mover: bool,
    actor: Usuario,
) -> Dict[str, Any]:
    empleado = _empleado(db, empleado_id)
    usuario = empleado.usuario
    pedidos = list(dict.fromkeys(phone_ids))
    if usuario is None and (sm_id is not None or pedidos):
        raise UnificacionError(SIN_USUARIO)
    if pedidos and sm_id is None:
        raise UnificacionError(SIN_VENDEDOR)
    phones = {p.id: p for p in db.scalars(select(WhatsappPhone).where(WhatsappPhone.id.in_(pedidos)))}
    malos = [i for i in pedidos if i not in phones or phones[i].active is not True]
    if malos:
        raise UnificacionError(f"Número de WhatsApp inexistente o inactivo: {', '.join(map(str, malos))}")

    anterior = usuario.sm_id if usuario is not None else None
    propios = {anterior, sm_id} - {None}
    ajenos_sm = {p.sm_id for p in phones.values() if p.sm_id is not None and p.sm_id not in propios}
    por_vendedor = _legajos_por_vendedor(db, ajenos_sm | {sm_id})
    nombres = usuario_vendedor.nombres(db, ajenos_sm | propios)

    conflictos: List[str] = []
    # Every other user holding the vendedor, with or without a legajo (Admin > Usuarios links users too): never
    # silently shared. Only when the vendedor changes, so a save of the other links never trips on old data.
    titulares_vendedor: List[Usuario] = []
    if sm_id is not None and sm_id != anterior:
        titulares_vendedor = list(
            db.scalars(select(Usuario).where(Usuario.sm_id == sm_id, Usuario.id != empleado.usuario_id))
        )
    legajo_de = _legajos_de_usuarios(db, [u.id for u in titulares_vendedor])
    for u in titulares_vendedor:
        quien = _texto_dueno(legajo_de[u.id]) if u.id in legajo_de else f"usuario {u.username}"
        conflictos.append(f"el vendedor {nombres.get(sm_id, sm_id)} lo tiene el {quien}")
    for p in phones.values():
        if p.sm_id in ajenos_sm:
            titular = por_vendedor.get(p.sm_id)
            quien = _texto_dueno(titular) if titular else f"el vendedor {nombres.get(p.sm_id, p.sm_id)}"
            conflictos.append(f"el número {p.label} lo tiene {quien}")
    titular_anura = None
    if anura_cuenta_id is not None and anura_cuenta_id != empleado.anura_cuenta_id:
        titular_anura = db.scalar(select(RRHHEmpleado).where(RRHHEmpleado.anura_cuenta_id == anura_cuenta_id))
        if titular_anura is not None:
            conflictos.append(f"el interno {anura_cuenta_id} lo tiene el {_texto_dueno(titular_anura)}")
    if conflictos and not mover:
        raise UnificacionError("Ya asignado a otro legajo: " + "; ".join(conflictos) + ".", status=409)

    try:
        _guardar_vendedor(db, empleado, titulares_vendedor, legajo_de, anterior, sm_id, actor)
    except usuario_vendedor.VinculoError as error:
        db.rollback()
        raise UnificacionError(str(error), status=error.status) from error

    if anura_cuenta_id != empleado.anura_cuenta_id:
        if titular_anura is not None:
            titular_anura.anura_cuenta_id = None
            _historial(db, titular_anura, "interno_anura", anura_cuenta_id, None, actor)
            db.flush()  # free the unique extension before this legajo takes it
        _historial(db, empleado, "interno_anura", empleado.anura_cuenta_id, anura_cuenta_id, actor)
        empleado.anura_cuenta_id = anura_cuenta_id

    def previo(phone: WhatsappPhone) -> Optional[RRHHEmpleado]:
        """The legajo the number belonged to before this save."""
        if phone.sm_id is None:
            return None
        if phone.sm_id == anterior:
            return empleado
        if phone.sm_id == sm_id:
            if not titulares_vendedor:
                return empleado
            # The vendedor's previous holder: its legajo, or none when that user has no legajo.
            return next((legajo_de[u.id] for u in titulares_vendedor if u.id in legajo_de), None)
        return por_vendedor.get(phone.sm_id)

    # Inactive lines are never offered nor touched.
    actuales = db.scalars(select(WhatsappPhone).where(_activa(), WhatsappPhone.sm_id.in_(propios))).all()
    for p in actuales:
        if p.id not in phones:
            dueno = previo(p)
            if dueno is not None:
                _historial(db, dueno, "whatsapp", p.label, None, actor)
            p.sm_id = None
    for i in pedidos:
        p = phones[i]
        dueno = previo(p)
        if dueno is not empleado:
            if dueno is not None:
                _historial(db, dueno, "whatsapp", p.label, None, actor)
            _historial(db, empleado, "whatsapp", None, p.label, actor)
        p.sm_id = sm_id

    db.commit()
    return leer(db, empleado.id)


def _activa() -> ColumnElement[bool]:
    return WhatsappPhone.active.is_(True)


def _guardar_vendedor(
    db: Session,
    empleado: RRHHEmpleado,
    titulares: List[Usuario],
    legajo_de: Dict[int, RRHHEmpleado],
    anterior: Optional[int],
    sm_id: Optional[int],
    actor: Usuario,
) -> None:
    """The vendedor through `usuario_vendedor.aplicar` (validated and audited), taking it from every other user that
    held it first (their legajo's history records it, when they have one)."""
    if empleado.usuario is None or anterior == sm_id:
        return
    nombres = usuario_vendedor.nombres(db, [anterior, sm_id])

    def texto(i: Optional[int]) -> Optional[str]:
        return None if i is None else f"{nombres.get(i, f'Vendedor {i}')} ({i})"

    for usuario in titulares:
        usuario_vendedor.aplicar(db, usuario, None, actor)
        if usuario.id in legajo_de:
            _historial(db, legajo_de[usuario.id], "vendedor", texto(sm_id), None, actor)
    usuario_vendedor.aplicar(db, empleado.usuario, sm_id, actor)
    _historial(db, empleado, "vendedor", texto(anterior), texto(sm_id), actor)
