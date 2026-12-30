"""Keep each Pricing user's Odoo twin in line with Pricing (study §4): create it, key it, disable it.

- `al_cambiar_usuarios` is the hook of every user/permission write: it revokes at once (the stored key is erased in
  the caller's transaction) for a user who must no longer reach Odoo, and enqueues the rest for the worker. It never
  calls Odoo, so a Pricing save never fails because Odoo is down.
- `sincronizar_usuario` is the worker's idempotent unit (`odoo_sync_usuario`): upsert the twin, issue a key when there
  is no usable one, store it encrypted; or disable the twin and erase the key.
- Audit rows record ids, dates and reasons only: never the key.

Grants outside the hooks: a permission given OUTSIDE these hooks (a migration that seeds a `PERMISOS_DEL_GEMELO`
permission to a role, a direct DB edit) does not reach the twins by itself: Odoo keeps the old groups. After such a
deploy run `python -m app.scripts.odoo_resync_gemelos` (`encolar_titulares`): it enqueues every user who must have a
twin, and the worker sets each twin's groups from his current permissions.

Revocation window: a user disabled or stripped of the permission OUTSIDE these hooks (a direct DB edit, a migration
backfill) keeps a live key in Odoo until the nightly reconcile (`odoo_reconcile`) disables the twin. Pricing itself
never uses such a key meanwhile: every call re-checks the permission and the active flag of the session user.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.constants import SYSTEM_USERNAME, get_system_user_id
from app.core.secretos import SecretoIlegible, cifrador_odoo
from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.odoo_credencial import OdooCredencial, OdooSyncPendiente
from app.models.usuario import Usuario
from app.services.odoo import own_key, provision
from app.services.odoo.credenciales import (
    PERMISO_GESTIONAR,
    PERMISO_USAR,
    guardar_credencial,
    revocar_credencial,
    verificar_twin_libre,
)
from app.services.odoo.rpc import Identidad, OdooError, cliente
from app.services.permisos_service import PermisosService

logger = logging.getLogger(__name__)

CANAL = "odoo_sync"
DIAS_CLAVE = 90
DIAS_ROTACION = 15


# Pricing permission -> the Odoo groups its twin gets besides `base.group_user` (which the bridge always gives and
# which is enough for the calendar). Tasks need the project user group, or Odoo refuses `project.task.create`
# (e2e smoke D1). Every group here must be on the bridge's allow-list (`pricing_bridge.allowed_groups`, runbook §5)
# or the upsert is refused. The bridge SETS the twin's groups, so a group whose permission is gone is taken away on
# the next sync (the permission hooks enqueue it), and a group added by hand in Odoo does not survive a sync.
# `odoo.proyectos` (create projects, choose their followers, edit their stages) acts with the person's own key, so his
# twin needs the project manager group.
PERMISO_PROYECTOS = "odoo.proyectos"
GRUPOS_POR_PERMISO: dict[str, tuple[str, ...]] = {
    PERMISO_USAR: ("project.group_project_user",),
    PERMISO_PROYECTOS: ("project.group_project_manager",),
}
# Pricing's purchases (`services/supplier_order_odoo`): this group only lets the person call our addon, and gives no right
# over purchases or invoices. While they are in trial, it goes with the trial's permission, and only with the switch on:
# until the addon is ready there, Odoo would refuse the group, and with it the whole sync of that person.
PERMISO_COMPRAS = "ventas_fuera.use_trial_products"
GRUPO_COMPRAS = "pricing_bridge_purchases.group_purchases"
# The same for what a person asks for in a sale (`own_key`): each group only lets them call our addons.
GRUPOS_VENTAS = {
    "ventas_fuera.issue_invoices": "pricing_bridge_invoice.group_invoices",
    PERMISO_GESTIONAR: "pricing_bridge_invoice.group_invoices",  # they close the ones that got no answer
    "clientes.crear": "pricing_bridge_links.group_new_customers",
}
# And for what they change in a customer (`customer_edits`), with a switch of its own.
GRUPO_EDITAR_CLIENTES = "pricing_bridge_links.group_edit_customers"
PERMISOS_EDITAR_CLIENTES = frozenset({"clientes.editar", "clientes.editar_contacto", "whatsapp.vincular"})
# Every group that Pricing gives, whatever the switches say today (`groups`).
MANAGED_GROUPS: frozenset[str] = frozenset(
    {
        *(g for groups in GRUPOS_POR_PERMISO.values() for g in groups),
        GRUPO_COMPRAS,
        GRUPO_EDITAR_CLIENTES,
        *GRUPOS_VENTAS.values(),
    }
)
# Every permission that changes what a user's twin must be (whether it exists, or its groups): granting or removing
# one of them must enqueue a re-sync (the permission and role hooks).
PERMISOS_DEL_GEMELO: frozenset[str] = frozenset(
    {PERMISO_USAR, PERMISO_COMPRAS, *GRUPOS_POR_PERMISO, *GRUPOS_VENTAS, *PERMISOS_EDITAR_CLIENTES}
)


def _permisos(db: Session, usuario: Usuario) -> set[str]:
    """Computed fresh: never a request's permission cache."""
    return set(PermisosService(db).obtener_permisos_usuario(usuario))


def debe_tener_odoo(db: Session, usuario: Optional[Usuario]) -> bool:
    """Active and holding `odoo.calendario_tareas`. The system user never gets a twin."""
    if usuario is None or not usuario.activo or usuario.username == SYSTEM_USERNAME:
        return False
    return PERMISO_USAR in _permisos(db, usuario)


def grupos_odoo(db: Session, usuario: Usuario) -> list[str]:
    """The Odoo group xmlids the user's twin must have now (sorted, no repeats), from `GRUPOS_POR_PERMISO`."""
    permisos = _permisos(db, usuario)
    grupos = {g for permiso, suyos in GRUPOS_POR_PERMISO.items() if permiso in permisos for g in suyos}
    if settings.ODOO_PURCHASES_ON and PERMISO_COMPRAS in permisos:
        grupos.add(GRUPO_COMPRAS)
    if settings.ODOO_SALES_OWN_KEYS_ON:
        grupos.update(grupo for permiso, grupo in GRUPOS_VENTAS.items() if permiso in permisos)
    if own_key.edits_on() and permisos & PERMISOS_EDITAR_CLIENTES:
        grupos.add(GRUPO_EDITAR_CLIENTES)
    return sorted(grupos)


def _utc(valor: Optional[datetime]) -> Optional[datetime]:
    if valor is None:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def clave_vigente(fila: Optional[OdooCredencial], ahora: Optional[datetime] = None) -> bool:
    """A stored, unrevoked, READABLE key that does not expire within `DIAS_ROTACION` days. A token the configured
    encryption keys cannot read (e.g. its Fernet key was dropped) counts as no key, so it gets re-issued."""
    if fila is None or fila.key_cifrada is None or fila.revocada_el is not None:
        return False
    try:
        cifrador_odoo().descifrar(fila.key_cifrada)
    except SecretoIlegible:
        return False
    vence = _utc(fila.vence_el)
    if vence is None:
        return True
    return vence > (ahora or datetime.now(timezone.utc)) + timedelta(days=DIAS_ROTACION)


def tiene_gemelo(db: Session, usuario_id: int) -> bool:
    """Whether Pricing knows of a twin for this user (a credential row, revoked or not)."""
    return db.get(OdooCredencial, usuario_id) is not None


def encolar(db: Session, usuario_ids: Iterable[int]) -> list[int]:
    """Queue users for `odoo_sync_usuario`, resetting their attempts (idempotent). Does not commit."""
    ids = sorted(set(int(i) for i in usuario_ids))
    if not ids:
        return []
    ahora = datetime.now(timezone.utc)
    postgres = db.get_bind().dialect.name == "postgresql"
    insert = pg_insert if postgres else sqlite_insert
    stmt = insert(OdooSyncPendiente).values(
        [
            {"usuario_id": i, "encolado_el": ahora, "proximo_intento_el": ahora, "intentos": 0, "ultimo_error": None}
            for i in ids
        ]
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[OdooSyncPendiente.usuario_id],
        set_={
            "encolado_el": stmt.excluded.encolado_el,
            "proximo_intento_el": stmt.excluded.proximo_intento_el,
            "intentos": 0,
            "ultimo_error": None,
        },
    )
    db.execute(stmt)
    if postgres:
        db.execute(text("SELECT pg_notify(:canal, '')"), {"canal": CANAL})
    return ids


def encolar_titulares(db: Session) -> list[int]:
    """Enqueue every user who must have a twin now (active, with `odoo.calendario_tareas`), so the worker re-sets each
    twin's groups from his current permissions. For grants that bypassed the hooks (a permission migration seeding a
    role). Idempotent; never calls Odoo; does not commit. Returns the enqueued ids."""
    # One permission read per active user: a one-off for a few dozen users, never a request path.
    ids = [
        u.id for u in db.query(Usuario).filter(Usuario.activo.is_(True)).order_by(Usuario.id) if debe_tener_odoo(db, u)
    ]
    return encolar(db, ids)


def _auditar(db: Session, tipo: TipoAccion, usuario_id: int, actor_id: int, valores: dict[str, Any]) -> None:
    db.add(Auditoria(**de_entidad(tipo, usuario_id), usuario_id=actor_id, tipo_accion=tipo, valores_nuevos=valores))


def al_cambiar_usuarios(db: Session, usuario_ids: Iterable[int], actor_id: int) -> list[int]:
    """The hook of user and permission writes. Revokes now whoever must no longer reach Odoo (missing, inactive, or
    without the permission), then enqueues every user whose twin must change. Never calls Odoo; does not commit.
    Returns the enqueued ids."""
    relevantes: list[int] = []
    for usuario_id in sorted(set(int(i) for i in usuario_ids)):
        usuario = db.get(Usuario, usuario_id)
        if debe_tener_odoo(db, usuario):
            relevantes.append(usuario_id)
            continue
        if usuario is not None and not tiene_gemelo(db, usuario_id):
            continue  # never had a twin: nothing to revoke or disable
        relevantes.append(usuario_id)
        if revocar_credencial(db, usuario_id):
            _auditar(db, TipoAccion.ODOO_ACCESO_REVOCADO, usuario_id, actor_id, {"clave_borrada": True})
    encolar(db, relevantes)
    if relevantes:
        logger.info("odoo sync: %s user(s) enqueued", len(relevantes))
    return relevantes


def vencimiento(valor: Any) -> Optional[datetime]:
    if not valor:
        return None
    if isinstance(valor, datetime):
        return _utc(valor)
    return _utc(datetime.fromisoformat(str(valor)))


def _partner_del_gemelo(uid: int, key: str) -> Optional[int]:
    """The twin's `res.partner`, read with the twin's OWN new key (never with the provisioning one)."""
    filas = cliente().execute_kw(Identidad(uid, key), "res.users", "read", [[uid], ["partner_id"]])
    if not filas:
        return None
    partner = filas[0].get("partner_id")
    if isinstance(partner, (list, tuple)):
        return int(partner[0]) if partner else None
    return int(partner) if partner else None


def sincronizar_usuario(
    db: Session, usuario_id: int, *, forzar_clave: bool = False, actor_id: Optional[int] = None
) -> str:
    """Bring the user's twin in line (idempotent). Flushes; the caller commits. Returns what was done:
    `"clave_emitida"`, `"sincronizado"`, `"deshabilitado"` or `"nada"`. A twin another user holds live raises
    `TwinDeOtroUsuario` before any key is minted (the worker charges it to the queue row and warns the admins)."""
    usuario = db.get(Usuario, usuario_id)
    fila = db.get(OdooCredencial, usuario_id)

    def actor() -> int:
        return actor_id if actor_id is not None else get_system_user_id(db)

    if debe_tener_odoo(db, usuario):
        uid = provision.pricing_upsert_user(
            usuario_id, f"pricing-{usuario_id}", usuario.nombre, usuario.email, grupos_odoo(db, usuario)
        )
        verificar_twin_libre(db, uid, usuario_id)  # another user's live twin: refuse before minting a key for it
        cuenta_nueva = fila is None or fila.odoo_user_id != uid
        if cuenta_nueva:
            _auditar(db, TipoAccion.ODOO_CUENTA_SINCRONIZADA, usuario_id, actor(), {"odoo_user_id": uid})
        if not forzar_clave and not cuenta_nueva and clave_vigente(fila):
            db.flush()
            return "sincronizado"
        motivo = "forzada" if forzar_clave else ("nueva" if fila is None or fila.key_cifrada is None else "rotacion")
        inicio = datetime.now(timezone.utc)
        emitida = provision.pricing_issue_key(usuario_id, DIAS_CLAVE)
        key = emitida["key"]
        vence = vencimiento(emitida.get("expiration"))
        # Odoo already killed the previous key: store the new one FIRST (nothing between issuing and storing may fail
        # and lose it), but only after re-checking, under row locks, that nothing changed while Odoo was called.
        usuario_bloq, fila_bloq = _bloquear(db, usuario_id)
        if not debe_tener_odoo(db, usuario_bloq) or _revocada_desde(fila_bloq, inicio):
            # disabled, deleted, permission removed or revoked meanwhile: the fresh key must not outlive that
            return _deshabilitar(db, usuario_id, fila_bloq, actor())
        if fila_bloq is not None and _utc(fila_bloq.emitida_el) is not None and _utc(fila_bloq.emitida_el) > inicio:
            # a concurrent run stored a key after this one started; keep it (if it is the older, already-killed one,
            # the next refused call re-issues)
            db.flush()
            return "sincronizado"
        guardar_credencial(db, usuario_id, uid, key, vence)
        db.flush()
        try:
            partner_id = _partner_del_gemelo(uid, key)  # best-effort: the key is safe already
        except OdooError as exc:
            partner_id = None
            logger.warning("odoo sync: partner of usuario_id=%s not read: %s", usuario_id, type(exc).__name__)
        if partner_id is not None:
            db.get(OdooCredencial, usuario_id).odoo_partner_id = partner_id
        _auditar(
            db,
            TipoAccion.ODOO_CLAVE_EMITIDA,
            usuario_id,
            actor(),
            {"odoo_user_id": uid, "vence_el": vence.isoformat() if vence else None, "motivo": motivo},
        )
        db.flush()
        logger.info("odoo sync: key issued for usuario_id=%s (%s)", usuario_id, motivo)
        return "clave_emitida"

    # even without a credential row: the twin may exist in Odoo with no stored key (an earlier issue/save failed);
    # the bridge answers False when there is no twin, which is "nada"
    return _deshabilitar(db, usuario_id, fila, actor())


def _bloquear(db: Session, usuario_id: int) -> tuple[Optional[Usuario], Optional[OdooCredencial]]:
    """The user and his credential row re-read under row locks (Postgres `FOR UPDATE`; a no-op on SQLite), so a
    disable or a concurrent store committed meanwhile is seen, and one that comes later waits for this transaction."""
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).populate_existing().with_for_update().one_or_none()
    fila = (
        db.query(OdooCredencial)
        .filter(OdooCredencial.usuario_id == usuario_id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    return usuario, fila


def _revocada_desde(fila: Optional[OdooCredencial], inicio: datetime) -> bool:
    revocada = _utc(fila.revocada_el) if fila is not None else None
    return revocada is not None and revocada >= inicio


def _deshabilitar(db: Session, usuario_id: int, fila: Optional[OdooCredencial], actor_id: int) -> str:
    """Archive the twin in Odoo (which kills every key of it) and erase the stored key."""
    deshabilitado = provision.pricing_disable_user(usuario_id)  # False: Odoo has no twin for this user
    borrada = revocar_credencial(db, usuario_id)
    if not deshabilitado and not borrada:
        return "nada"
    _auditar(
        db,
        TipoAccion.ODOO_ACCESO_REVOCADO,
        usuario_id,
        actor_id,
        {"odoo_user_id": fila.odoo_user_id if fila else None, "gemelo_deshabilitado": deshabilitado},
    )
    db.flush()
    logger.info("odoo sync: twin of usuario_id=%s disabled", usuario_id)
    return "deshabilitado"
