"""API of the "Envío a GBP" panel in the "Pedidos" tab of Vinculaciones TN (tn-pedidos-gbp S1, S2, S7).

- GET  /tn-pedidos-gbp                      switch, channel user present, send counts and latest send rows
- PUT  /tn-pedidos-gbp/config               turn the switch on/off, allowlist, "send from" (own permission, audited)
- GET  /tn-pedidos-gbp/cambios              history of the switch (who, when, before, after)
- GET  /tn-pedidos-gbp/comparacion-backlog  the shadow against what GBP did, since 01/10

Reading needs `tn.vinculaciones.ver` (the tab's permission); changing the switch needs `tienda_nube.enviar_pedidos_gbp`
(owner 22/12: "ponele un switch al p3"). Rows expose TN order ids/numbers and GBP ids only, never buyer data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import require_permiso
from app.core.database import get_async_db
from app.models.gbp_ws_vendedor import CANAL_TIENDANUBE, GbpWsVendedor
from app.models.tn_order import TnOrder
from app.models.tn_order_gbp import SEND_STATES, TnOrderGbpEnvio, TnPedidosGbpConfigHistorial
from app.models.usuario import Usuario
from app.schemas.tn_pedidos_gbp import CambioOut, ComparacionOut, ConfigIn, ConfigOut, EstadoOut
from app.services.permisos_service import PermisosService
from app.services.tn_pedidos_gbp import config, reporte

router = APIRouter(prefix="/tn-pedidos-gbp", tags=["tn-pedidos-gbp"])

VER = "tn.vinculaciones.ver"
ENVIAR = config.PERMISO_ENVIAR
MAX_FILAS = 100


def _nombres(db: Session, ids: set[int | None]) -> dict[int, str]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return dict(db.query(Usuario.id, Usuario.nombre).filter(Usuario.id.in_(ids)).all())


def _config_out(db: Session, cfg: config.Config) -> dict[str, Any]:
    return {
        "enabled": cfg.enabled,
        "only_orders": cfg.only_orders,
        "send_from": cfg.send_from,
        "updated_at": cfg.updated_at,
        "updated_by": _nombres(db, {cfg.updated_by_id}).get(cfg.updated_by_id),
    }


@router.get("", response_model=EstadoOut)
def estado(db: Session = Depends(get_async_db), usuario: Usuario = Depends(require_permiso(VER))) -> dict[str, Any]:
    por_estado = dict(db.query(TnOrderGbpEnvio.state, func.count()).group_by(TnOrderGbpEnvio.state).all())
    filas = (
        db.query(TnOrderGbpEnvio, TnOrder.number)
        .outerjoin(TnOrder, TnOrder.tn_order_id == TnOrderGbpEnvio.tn_order_id)
        .order_by(TnOrderGbpEnvio.claimed_at.desc(), TnOrderGbpEnvio.tn_order_id.desc())
        .limit(MAX_FILAS)
        .all()
    )
    canal = (
        db.query(GbpWsVendedor.id)
        .filter(GbpWsVendedor.canal == CANAL_TIENDANUBE, GbpWsVendedor.activo.is_(True))
        .first()
    )
    return {
        "config": _config_out(db, config.leer(db)),
        "puede_cambiar": PermisosService(db).tiene_permiso(usuario, ENVIAR),
        "canal_configurado": canal is not None,
        "counts": {state: por_estado.get(state, 0) for state in SEND_STATES},
        "filas": [
            {
                "tn_order_id": fila.tn_order_id,
                "number": number,
                "state": fila.state,
                "soh_id": fila.soh_id,
                "ssos_id": fila.ssos_id,
                "annotation_done": fila.annotation_done,
                "attempts": fila.attempts,
                "claimed_at": fila.claimed_at,
                "sent_at": fila.sent_at,
                "next_attempt_at": fila.next_attempt_at,
                "error": fila.error,
            }
            for fila, number in filas
        ],
    }


@router.put("/config", response_model=ConfigOut)
def cambiar(
    datos: ConfigIn,
    db: Session = Depends(get_async_db),
    usuario: Usuario = Depends(require_permiso(ENVIAR)),
) -> dict[str, Any]:
    guardada = config.guardar(
        db,
        usuario_id=usuario.id,
        enabled=datos.enabled,
        only_orders=datos.only_orders,
        send_from=datos.send_from,
        now=datetime.now(UTC),
    )
    return _config_out(db, guardada)


@router.get("/cambios", response_model=list[CambioOut])
def cambios(db: Session = Depends(get_async_db), _: Usuario = Depends(require_permiso(VER))) -> list[dict[str, Any]]:
    filas = (
        db.query(TnPedidosGbpConfigHistorial)
        .order_by(TnPedidosGbpConfigHistorial.cambiado_at.desc(), TnPedidosGbpConfigHistorial.id.desc())
        .limit(MAX_FILAS)
        .all()
    )
    nombres = _nombres(db, {f.usuario_id for f in filas})
    return [
        {
            "id": f.id,
            "usuario": nombres.get(f.usuario_id),
            "cambiado_at": f.cambiado_at,
            "antes": f.antes,
            "despues": f.despues,
        }
        for f in filas
    ]


@router.get("/comparacion-backlog", response_model=ComparacionOut)
def comparacion_backlog(
    db: Session = Depends(get_async_db), _: Usuario = Depends(require_permiso(VER))
) -> dict[str, Any]:
    return reporte.comparacion_backlog(db)
