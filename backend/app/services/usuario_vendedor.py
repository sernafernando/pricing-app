"""Pricing user <-> GBP vendedor (usuario-vendedor S1): which company 1 `tb_salesman` a Pricing user is, so "mis
clientes" and the WhatsApp "Míos" know the logged user's effective vendedor. At most one per user, chosen among the
same enabled people a customer can be assigned (never a generic placeholder). Every change is audited in `auditoria`
(`entidad_id` = the user's id, previous and new `sm_id`). GBP is never written."""

from __future__ import annotations

from typing import Dict, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.auditoria import Auditoria, TipoAccion, de_entidad
from app.models.tb_salesman import TBSalesman
from app.models.usuario import Usuario
from app.services import cliente_contacto


class VinculoError(ValueError):
    """A link the rules refuse; `status` is the HTTP status the router answers with."""

    def __init__(self, mensaje: str, status: int = 422) -> None:
        super().__init__(mensaje)
        self.status = status


def nombres(db: Session, sm_ids: Iterable[Optional[int]]) -> Dict[int, str]:
    """The company 1 name of each vendedor (`Vendedor <id>` when GBP has none)."""
    ids = {i for i in sm_ids if i}
    if not ids:
        return {}
    rows = db.execute(
        select(TBSalesman.sm_id, TBSalesman.sm_name).where(
            TBSalesman.comp_id == cliente_contacto.COMP_ID, TBSalesman.sm_id.in_(ids)
        )
    )
    return {r.sm_id: cliente_contacto.texto(r.sm_name) or f"Vendedor {r.sm_id}" for r in rows}


def vincular(db: Session, usuario_id: int, sm_id: Optional[int], actor: Usuario) -> Usuario:
    """Link the user to the vendedor `sm_id` (None unlinks). 404 for an unknown user, 403 for a SUPERADMIN changed by
    someone who is not one (as every other user edit), 422 for a vendedor that is not a company 1 enabled person. The
    same vendedor again changes nothing. Audited with the previous one. Commits."""
    usuario = db.get(Usuario, usuario_id)
    if usuario is None:
        raise VinculoError("Usuario no encontrado", status=404)
    if aplicar(db, usuario, sm_id, actor):
        db.commit()
        db.refresh(usuario)
    return usuario


def aplicar(db: Session, usuario: Usuario, sm_id: Optional[int], actor: Usuario) -> bool:
    """The rules and the audit of `vincular` without the commit, so a caller saving more (the legajo's links, CRM D4
    §6) commits once. 403 for a SUPERADMIN changed by someone who is not one, 422 for a vendedor that is not a company
    1 enabled person. False when `sm_id` is already the user's (nothing changes)."""
    if usuario.rol_codigo == "SUPERADMIN" and actor.rol_codigo != "SUPERADMIN":
        raise VinculoError("No puedes modificar un superadministrador", status=403)
    if sm_id is not None and sm_id not in dict(cliente_contacto.vendedores_asignables(db)):
        raise VinculoError("Vendedor inexistente, deshabilitado o genérico")
    anterior = usuario.sm_id
    if anterior == sm_id:
        return False
    usuario.sm_id = sm_id
    db.add(
        Auditoria(
            **de_entidad(TipoAccion.USUARIO_VENDEDOR_VINCULADO, usuario.id),
            usuario_id=actor.id,
            tipo_accion=TipoAccion.USUARIO_VENDEDOR_VINCULADO,
            valores_anteriores={"sm_id": anterior},
            valores_nuevos={"sm_id": sm_id},
        )
    )
    return True
