"""The GBP web-service user of each seller (handoffs/odd/tasks/gbp-ws-vendedores.md S2-S7): the admin panel's
create, edit and "Probar conexión", and the credential the customer create uses.

GBP gives each new customer the seller of the cliente base of the WS user that creates it. So a customer is created
with the WS user of its seller, and with nothing else: a seller without an active user has no credential
(`VendedorSinCredencial`), never another seller's or the general one.

The password is encrypted on the way in (`cifrador_gbp_ws`) and decrypted only by `credencial_de_vendedor` and
`probar`, right before a GBP login. No message raised, logged or stored here carries it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.endpoints import gbp_parser
from app.core.secretos import cifrador_gbp_ws
from app.models.auditoria import ENTIDAD_GBP_WS_VENDEDOR, Auditoria, TipoAccion
from app.models.gbp_ws_vendedor import CANALES, GbpWsVendedor
from app.models.tb_salesman import TBSalesman
from app.services.gbp.credencial import CredencialGbp

logger = logging.getLogger(__name__)

# Company 1 is the one GBP's customers and sellers belong to (as `usuarios.sm_id`).
EMPRESA = 1
LARGO_ERROR = 300
# What the audit records for a changed password: never the password itself.
MARCA_PASSWORD_CAMBIADA = "cambiada"
CAMPOS_PUBLICOS = ("sm_id", "usuario", "activo")


class VendedorDesconocido(ValueError):
    """No company-1 seller has this sm_id."""


class Duplicado(ValueError):
    """The seller or the WS user is already loaded (two saves crossed past the checks)."""


class VendedorYaCargado(Duplicado):
    """This seller already has a WS user."""


class UsuarioYaCargado(Duplicado):
    """This WS user already stands for another seller."""


class CanalYaCargado(Duplicado):
    """This sales channel already has its WS user (tn-pedidos-gbp S6)."""


class CanalDesconocido(ValueError):
    """Not one of `CANALES`."""


class FaltaPassword(ValueError):
    """The WS user changes without its password being typed again."""


class VendedorSinCredencial(LookupError):
    """The seller has no active WS user: a customer cannot be created for them."""


class CanalSinCredencial(LookupError):
    """The sales channel has no active WS user: Pricing cannot create its orders in GBP."""


def nombres_vendedores(db: Session, sm_ids: list[int]) -> dict[int, Optional[str]]:
    """The company-1 seller names of these sm_ids, in one query."""
    if not sm_ids:
        return {}
    filas = (
        db.query(TBSalesman.sm_id, TBSalesman.sm_name)
        .filter(TBSalesman.comp_id == EMPRESA, TBSalesman.sm_id.in_(sm_ids))
        .all()
    )
    return {f.sm_id: f.sm_name for f in filas}


def _verificar_vendedor(db: Session, sm_id: int) -> None:
    if sm_id not in nombres_vendedores(db, [sm_id]):
        raise VendedorDesconocido(sm_id)


def _verificar_unicos(
    db: Session, sm_id: Optional[int], usuario: Optional[str], propio_id: Optional[int], canal: Optional[str] = None
) -> None:
    """A seller is unique among seller rows and a channel has one row; a channel row may share a seller's sm_id."""
    if canal is not None:
        otro = db.query(GbpWsVendedor.id).filter(GbpWsVendedor.canal == canal).first()
        if otro is not None and otro.id != propio_id:
            raise CanalYaCargado(canal)
    elif sm_id is not None:
        otro = db.query(GbpWsVendedor.id).filter(GbpWsVendedor.sm_id == sm_id, GbpWsVendedor.canal.is_(None)).first()
        if otro is not None and otro.id != propio_id:
            raise VendedorYaCargado(sm_id)
    if usuario is not None:
        otro = db.query(GbpWsVendedor.id).filter(GbpWsVendedor.usuario == usuario).first()
        if otro is not None and otro.id != propio_id:
            raise UsuarioYaCargado()


def _commit(db: Session) -> None:
    """Commit; two saves racing past `_verificar_unicos` end as a 409, not a 500."""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Duplicado() from None


def _auditar(db: Session, quien: int, tipo: TipoAccion, fila_id: int, antes: Optional[dict], despues: dict) -> None:
    db.add(
        Auditoria(
            usuario_id=quien,
            tipo_accion=tipo,
            entidad_tipo=ENTIDAD_GBP_WS_VENDEDOR,
            entidad_id=fila_id,
            valores_anteriores=antes,
            valores_nuevos=despues,
        )
    )


def crear(
    db: Session, sm_id: int, usuario: str, password: str, quien: int, canal: Optional[str] = None
) -> GbpWsVendedor:
    """A seller's WS user, or with `canal` a sales channel's (its `sm_id` is the channel's seller)."""
    if canal is not None and canal not in CANALES:
        raise CanalDesconocido(canal)
    _verificar_vendedor(db, sm_id)
    _verificar_unicos(db, sm_id, usuario, None, canal)
    token = cifrador_gbp_ws().cifrar(password)  # SecretosNoConfigurados before anything is stored
    fila = GbpWsVendedor(
        sm_id=sm_id, usuario=usuario, password_cifrada=token, activo=True, creado_por=quien, canal=canal
    )
    db.add(fila)
    db.flush()
    publicos = {c: getattr(fila, c) for c in CAMPOS_PUBLICOS}
    if canal is not None:
        publicos["canal"] = canal
    _auditar(db, quien, TipoAccion.GBP_WS_VENDEDOR_CREADO, fila.id, None, publicos)
    _commit(db)
    db.refresh(fila)
    return fila


def editar(db: Session, fila: GbpWsVendedor, cambios: dict, quien: int) -> GbpWsVendedor:
    """Fields left out stay as they are; a password left out keeps the stored one. A new WS user needs its password:
    otherwise one user's password would be sent as another's."""
    cambios = dict(cambios)
    password = cambios.pop("password", None)
    if "usuario" in cambios and cambios["usuario"] != fila.usuario and password is None:
        raise FaltaPassword()
    if "sm_id" in cambios and cambios["sm_id"] != fila.sm_id:
        _verificar_vendedor(db, cambios["sm_id"])
    # A channel's row may share its seller with a seller's own row (and with other channels): only a seller's row
    # checks that the seller is not taken. The seller itself is still checked against GBP below.
    sm_id_unico = cambios.get("sm_id") if fila.canal is None else None
    _verificar_unicos(db, sm_id_unico, cambios.get("usuario"), fila.id)
    token = cifrador_gbp_ws().cifrar(password) if password is not None else None  # 503 before touching the row
    antes, despues = {}, {}
    for campo, valor in cambios.items():
        if getattr(fila, campo) != valor:
            antes[campo], despues[campo] = getattr(fila, campo), valor
            setattr(fila, campo, valor)
    if token is not None:
        fila.password_cifrada = token
        despues["password"] = MARCA_PASSWORD_CAMBIADA
    if despues:
        _auditar(db, quien, TipoAccion.GBP_WS_VENDEDOR_EDITADO, fila.id, antes, despues)
    _commit(db)
    db.refresh(fila)
    return fila


def _credencial(fila: GbpWsVendedor) -> CredencialGbp:
    return CredencialGbp(usuario=fila.usuario, password=cifrador_gbp_ws().descifrar(fila.password_cifrada))


def credencial_de_vendedor(db: Session, sm_id: int) -> CredencialGbp:
    """The active WS user of exactly this seller. Raises `VendedorSinCredencial` without one (never a fallback),
    `SecretosNoConfigurados` without keys and `SecretoIlegible` when the stored password cannot be read."""
    fila = (
        db.query(GbpWsVendedor)
        .filter(GbpWsVendedor.sm_id == sm_id, GbpWsVendedor.canal.is_(None), GbpWsVendedor.activo.is_(True))
        .first()
    )
    if fila is None:
        raise VendedorSinCredencial(sm_id)
    return _credencial(fila)


def credencial_de_canal(db: Session, canal: str) -> tuple[CredencialGbp, int]:
    """The active WS user of this sales channel and the channel's seller. Raises `CanalSinCredencial` without one
    (never a seller's or the general user), `SecretosNoConfigurados` / `SecretoIlegible` as `credencial_de_vendedor`."""
    fila = db.query(GbpWsVendedor).filter(GbpWsVendedor.canal == canal, GbpWsVendedor.activo.is_(True)).first()
    if fila is None:
        raise CanalSinCredencial(canal)
    return _credencial(fila), fila.sm_id


def vendedores_configurados(db: Session) -> set[int]:
    """The sellers a customer can be created for: those with an active WS user."""
    filas = db.query(GbpWsVendedor.sm_id).filter(GbpWsVendedor.activo.is_(True), GbpWsVendedor.canal.is_(None)).all()
    return {f.sm_id for f in filas}


async def probar(db: Session, fila: GbpWsVendedor) -> dict:
    """A read-only GBP login with this seller's WS user. The answer and the stored error never carry the password."""
    credencial = _credencial(fila)
    db.commit()  # give the connection back to the pool while GBP answers
    error: Optional[str] = None
    try:
        await gbp_parser.authenticate_user(credencial)
    except HTTPException:
        error = "GBP rechazó el usuario o la contraseña"
    except Exception as e:  # noqa: BLE001 - any failure is the answer the admin needs, never a 500
        error = f"No se pudo conectar con GBP ({type(e).__name__})"
    logger.info("gbp.ws_vendedores: probar sm_id %s -> %s", fila.sm_id, "ok" if error is None else "error")
    fila.probado_el = datetime.now(timezone.utc)
    fila.ultimo_error = error[:LARGO_ERROR] if error else None
    db.commit()
    return {"ok": error is None, "error": fila.ultimo_error}
