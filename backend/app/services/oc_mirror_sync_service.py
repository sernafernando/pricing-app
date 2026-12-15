"""On-demand OC sync into tb_purchase_order_* via gbp-parser (braID+pohID): the "Actualizar OC" button.

Owner rules (Compras, 14/12 and revision 2 of 15/12):
- on a controlled pedido (``controlado`` / ``con_faltantes``) it needs ``administracion.actualizar_oc_controlada``;
  without it the refresh stays blocked (403), as before. Other pedidos refresh with "gestionar órdenes de compra";
- only lines that changed in GBP are written and audited; an unchanged line keeps its control untouched;
- a quantity raised in GBP is taken and the extra units become pending: a ``controlado`` pedido goes back to the
  receiving flow (``recalcular_estado``) so Depósito receives them normally. Receipts and the control are never
  lowered or undone (ingresos and arribos are append-only);
- a quantity lowered in GBP is taken; below what was received, the excess becomes SOBRANTE on the line
  (``oc_recibido``, shared with the cron). A line deleted in GBP without receipts leaves the OC; with receipts it
  stays at 0, closed (processed), and everything received is sobrante;
- lines added in GBP are added, the other fetched fields follow GBP;
- every change is returned as a summary and audited in ``compras_eventos``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx
from dateutil import parser as dateutil_parser
from fastapi import HTTPException, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.compra_evento import CompraEvento
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import triples_for_pedido
from app.models.purchase_order_detail import PurchaseOrderDetail
from app.models.purchase_order_header import PurchaseOrderHeader
from app.models.usuario import Usuario
from app.services.oc_recibido import (
    PERMISO_ACTUALIZAR_OC_CONTROLADA,
    bloquear_pedidos_de_ocs,
    fijar_sobrante,
    fmt,
    recibido,
    recibido_en_pricing_por_pod,
    sobrante,
)
from app.services.permisos_service import PermisosService

logger = logging.getLogger(__name__)

EVENTO_OC_ACTUALIZADA = "oc_actualizada_desde_gbp"
# Pedidos whose control is closed: refreshing their OC needs PERMISO_ACTUALIZAR_OC_CONTROLADA (the old guard).
ESTADOS_CONTROLADOS = frozenset({"controlado", "con_faltantes"})
_fmt = fmt

# Minimal columns for link validation + detalle/saldos (pod_qty / confirmed / item / stor).
_HEADER_PLAIN = {
    "supp_id": "supp_id",
    "poh_total": "poh_total",
    "poh_ACurrency": "poh_acurrency",
    "user_id": "user_id",
}
_HEADER_DT = {"poh_cd": "poh_cd", "poh_isEditingCd": "poh_iseditingcd"}
_HEADER_BOOL = {"poh_isEditing": "poh_isediting"}
_DETAIL_PLAIN = {
    "item_id": "item_id",
    "stor_id": "stor_id",
    "pod_qty": "pod_qty",
    "pod_price": "pod_price",
    "pod_confirmedQTY": "pod_confirmedqty",
    "pod_initQty": "pod_initqty",
    "pod_obs": "pod_obs",
}
_DETAIL_DT = {"pod_isEditingCd": "pod_iseditingcd"}
_DETAIL_BOOL = {
    "pod_isProcessed": "pod_isprocessed",
    "pod_isEditing": "pod_isediting",
}


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.replace("T", " ").replace("Z", ""))
    except ValueError:
        pass
    try:
        return dateutil_parser.parse(val)
    except (ValueError, TypeError):
        return None


def _parse_bool(val: Any) -> bool | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("true", "1", "t", "y", "yes", "si"):
        return True
    if s in ("false", "0", "f", "n", "no"):
        return False
    return None


def _map_record(
    record: dict[str, Any],
    *,
    pk: dict[str, Any],
    plain: dict[str, str],
    dts: dict[str, str],
    bools: dict[str, str],
) -> dict[str, Any]:
    out = dict(pk)
    for src, dest in plain.items():
        out[dest] = record.get(src)
    for src, dest in dts.items():
        out[dest] = _parse_dt(record.get(src))
    for src, dest in bools.items():
        parsed = _parse_bool(record.get(src))
        # Missing/unparseable flag: leave the stored value alone instead of
        # overwriting e.g. a processed=True with NULL.
        if parsed is not None:
            out[dest] = parsed
    return out


def _fetch_gbp(params: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        with httpx.Client(timeout=60.0) as client:
            resp = client.get(settings.GBP_PARSER_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as exc:
        logger.warning("oc_mirror_sync: GBP fetch failed params=%s err=%s", params, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo sincronizar la OC desde el ERP (gbp-parser).",
        ) from exc
    return data if isinstance(data, list) else []


def _upsert(db: Session, *, model: type, filters: dict[str, Any], datos: dict[str, Any]) -> str:
    existente = db.query(model).filter_by(**filters).first()
    with db.begin_nested():
        if existente:
            for key, value in datos.items():
                setattr(existente, key, value)
        else:
            db.add(model(**datos))
        db.flush()
    return "updated" if existente else "created"


def _pod_ids_with_local_activity(db: Session, *, pk: dict[str, Any], pod_ids: list[int]) -> list[int]:
    """pod_ids that already have local arribos or ingresos (they reference pod_id by value)."""
    found: set[int] = set()
    for model in (PedidoCompraArriboProgreso, PedidoCompraIngreso):
        rows = (
            db.query(model.pod_id)
            .filter(
                model.oc_comp_id == pk["comp_id"],
                model.oc_bra_id == pk["bra_id"],
                model.oc_poh_id == pk["poh_id"],
                model.pod_id.in_(pod_ids),
            )
            .distinct()
            .all()
        )
        found.update(int(r[0]) for r in rows)
    return sorted(found)


def _cambio(accion: str, pod_id: int, item_id: Any, antes: dict[str, Any], despues: dict[str, Any]) -> dict[str, Any]:
    return {
        "accion": accion,
        "pod_id": int(pod_id),
        "item_id": int(item_id) if item_id is not None else None,
        "antes": antes,
        "despues": despues,
    }


def _resolve_stale_pods(
    db: Session,
    *,
    pk: dict[str, Any],
    seen_pod_ids: set[int],
    ingresos: dict[tuple[int, int, int, int], Decimal],
    detail_counts: dict[str, int],
    cambios: list[dict[str, Any]],
    usuario_id: int | None,
) -> tuple[list[int], list[int]]:
    """Lines GBP no longer returns: removed when nothing was received; otherwise kept at 0, closed (processed), with
    everything received as sobrante. Receipts stay linked by pod_id."""
    stale = (
        db.query(PurchaseOrderDetail)
        .filter_by(**pk)
        .filter(PurchaseOrderDetail.pod_id.notin_(seen_pod_ids))
        .order_by(PurchaseOrderDetail.pod_id)
        .all()
    )
    removed: list[PurchaseOrderDetail] = []
    for row in stale:
        key = (pk["comp_id"], pk["bra_id"], pk["poh_id"], int(row.pod_id))
        en_pricing = ingresos.get(key, Decimal("0"))
        if recibido(row.pod_confirmedqty, en_pricing) <= 0:
            removed.append(row)
            continue
        antes_qty = _fmt(row.pod_qty)
        if antes_qty == "0" and row.pod_isprocessed is True:
            continue  # already resolved: unchanged, untouched
        row.pod_qty = Decimal("0")
        row.pod_isprocessed = True
        cambios.append(
            _cambio("quitada_con_recepcion", row.pod_id, row.item_id, {"pod_qty": antes_qty}, {"pod_qty": "0"})
        )
        cambio_sobrante = fijar_sobrante(
            db,
            key,
            item_id=row.item_id,
            cantidad=sobrante(0, row.pod_confirmedqty, en_pricing),
            usuario_id=usuario_id,
        )
        if cambio_sobrante:
            cambios.append(cambio_sobrante)
    if not removed:
        db.flush()
        return [], []
    # Arribo rows of a removed line only exist when they add up to 0 (any received unit keeps the line): still
    # reported, so the UI warns if that edge ever happens.
    removed_ids = [int(row.pod_id) for row in removed]
    with_activity = _pod_ids_with_local_activity(db, pk=pk, pod_ids=removed_ids)
    if with_activity:
        logger.warning(
            "oc_mirror_sync: removed pod_ids with local arribos (no receipts) for OC (%s,%s,%s): %s",
            pk["comp_id"],
            pk["bra_id"],
            pk["poh_id"],
            with_activity,
        )
    for row in removed:
        cambios.append(_cambio("quitada", row.pod_id, row.item_id, {"pod_qty": _fmt(row.pod_qty)}, {}))
        db.delete(row)
    db.flush()
    logger.info(
        "oc_mirror_sync: removed %s pod_ids deleted in GBP for OC (%s,%s,%s): %s",
        len(removed_ids),
        pk["comp_id"],
        pk["bra_id"],
        pk["poh_id"],
        removed_ids,
    )
    detail_counts["deleted"] = len(removed_ids)
    return removed_ids, with_activity


def _fetch_oc(oc_comp_id: int, oc_bra_id: int, oc_poh_id: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read one OC's header and detail lines from GBP (no database access, no lock held).

    GBP quirks (verified live):
    - ``scriptPurchaseOrderHeader`` treats ``pohID`` as exclusive lower bound
      (``poh_id > pohID``), so we pass ``poh_id - 1`` and then filter exact.
    - ``scriptPurchaseOrderDetail`` treats ``pohID`` as inclusive
      (``poh_id >= pohID``); exact filter still applied.
    """
    header_poh_floor = max(int(oc_poh_id) - 1, 0)
    raw_headers = _fetch_gbp(
        {
            "strScriptLabel": "scriptPurchaseOrderHeader",
            "braID": int(oc_bra_id),
            "pohID": header_poh_floor,
        }
    )
    raw_details = _fetch_gbp(
        {"strScriptLabel": "scriptPurchaseOrderDetail", "braID": int(oc_bra_id), "pohID": int(oc_poh_id)}
    )

    def _match(r: dict[str, Any]) -> bool:
        return (
            int(r.get("comp_id") or 0) == int(oc_comp_id)
            and int(r.get("bra_id") or 0) == int(oc_bra_id)
            and int(r.get("poh_id") or 0) == int(oc_poh_id)
        )

    headers = [r for r in raw_headers if _match(r)]
    details = [r for r in raw_details if _match(r)]
    if not headers:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"OC ({oc_comp_id},{oc_bra_id},{oc_poh_id}) no encontrada en el ERP para sincronizar.",
        )
    return headers, details


def _aplicar_oc(
    db: Session,
    *,
    oc_comp_id: int,
    oc_bra_id: int,
    oc_poh_id: int,
    headers: list[dict[str, Any]],
    details: list[dict[str, Any]],
    usuario_id: int | None,
) -> dict[str, Any]:
    """Upsert header + the CHANGED detail lines of one OC already read from GBP, under the lock of its pedidos.

    Lines GBP no longer returns are removed when nothing was received, kept at 0 with their receipts as sobrante
    otherwise (``_resolve_stale_pods``); skipped when GBP returned no detail line with a pod_id.
    """
    pk = {"comp_id": oc_comp_id, "bra_id": oc_bra_id, "poh_id": oc_poh_id}
    header_counts = {"created": 0, "updated": 0, "error": 0}
    for record in headers:
        datos = _map_record(record, pk=pk, plain=_HEADER_PLAIN, dts=_HEADER_DT, bools=_HEADER_BOOL)
        key = _upsert(db, model=PurchaseOrderHeader, filters=pk, datos=datos)
        header_counts[key] = header_counts.get(key, 0) + 1

    detail_counts = {"created": 0, "updated": 0, "deleted": 0, "error": 0}
    cambios: list[dict[str, Any]] = []
    # The caller already holds the lock of the OC's pedidos (the row receipt entry locks): read what was received now.
    ingresos = recibido_en_pricing_por_pod(db, [(oc_comp_id, oc_bra_id, oc_poh_id)])
    seen_pod_ids: set[int] = set()
    for record in details:
        pod_id = record.get("pod_id")
        if pod_id is None:
            detail_counts["error"] += 1
            continue
        pod_id_int = int(pod_id)
        seen_pod_ids.add(pod_id_int)
        detail_pk = {**pk, "pod_id": pod_id_int}
        datos = _map_record(record, pk=detail_pk, plain=_DETAIL_PLAIN, dts=_DETAIL_DT, bools=_DETAIL_BOOL)
        key_linea = (int(oc_comp_id), int(oc_bra_id), int(oc_poh_id), pod_id_int)
        existente = db.query(PurchaseOrderDetail).filter_by(**detail_pk).first()
        if existente is not None and "pod_confirmedQTY" not in record:
            # GBP did not send it: keep what is stored rather than reading the line as nothing confirmed.
            datos["pod_confirmedqty"] = existente.pod_confirmedqty
        qty_cambio = existente is None
        if existente is None:
            cambios.append(
                _cambio("agregada", pod_id_int, datos.get("item_id"), {}, {"pod_qty": _fmt(datos.get("pod_qty"))})
            )
        else:
            antes = {k: _fmt(getattr(existente, k)) for k in datos if k not in detail_pk}
            despues = {k: _fmt(v) for k, v in datos.items() if k not in detail_pk}
            changed = [k for k in despues if antes[k] != despues[k]]
            if not changed:
                continue  # unchanged in GBP: no write, no audit, its control stays as it is
            if "pod_qty" in changed:
                changed.remove("pod_qty")
                qty_cambio = True
                subio = Decimal(despues["pod_qty"] or 0) > Decimal(antes["pod_qty"] or 0)
                cambios.append(
                    _cambio(
                        "cantidad_subida" if subio else "cantidad_bajada",
                        pod_id_int,
                        datos.get("item_id"),
                        {"pod_qty": antes["pod_qty"]},
                        {"pod_qty": despues["pod_qty"]},
                    )
                )
            if changed:
                cambios.append(
                    _cambio(
                        "actualizada",
                        pod_id_int,
                        datos.get("item_id"),
                        {k: antes[k] for k in changed},
                        {k: despues[k] for k in changed},
                    )
                )
        key = _upsert(db, model=PurchaseOrderDetail, filters=detail_pk, datos=datos)
        detail_counts[key] = detail_counts.get(key, 0) + 1
        if qty_cambio:
            cambio_sobrante = fijar_sobrante(
                db,
                key_linea,
                item_id=datos.get("item_id"),
                cantidad=sobrante(
                    datos.get("pod_qty"), datos.get("pod_confirmedqty"), ingresos.get(key_linea, Decimal("0"))
                ),
                usuario_id=usuario_id,
            )
            if cambio_sobrante:
                cambios.append(cambio_sobrante)

    deleted_pod_ids: list[int] = []
    with_activity: list[int] = []
    prune_skipped = not seen_pod_ids
    if prune_skipped:
        # Header found but no usable detail lines (empty payload, or lines
        # without pod_id). Resolving stale lines here would wipe the whole OC
        # detail, so keep the mirror as is and flag it for the UI.
        logger.warning(
            "oc_mirror_sync: GBP returned 0 detail lines with pod_id for OC (%s,%s,%s) (raw lines=%s); skipping prune",
            oc_comp_id,
            oc_bra_id,
            oc_poh_id,
            len(details),
        )
    else:
        deleted_pod_ids, with_activity = _resolve_stale_pods(
            db,
            pk=pk,
            seen_pod_ids=seen_pod_ids,
            ingresos=ingresos,
            detail_counts=detail_counts,
            cambios=cambios,
            usuario_id=usuario_id,
        )

    return {
        "oc_comp_id": int(oc_comp_id),
        "oc_bra_id": int(oc_bra_id),
        "oc_poh_id": int(oc_poh_id),
        "header": header_counts,
        "detail": detail_counts,
        "detail_lines": len(details),
        "deleted_pod_ids": deleted_pod_ids,
        "deleted_pod_ids_with_local_activity": with_activity,
        "prune_skipped": prune_skipped,
        "cambios": cambios,
    }


def sync_ocs_for_pedido(
    db: Session,
    *,
    pedido_id: int,
    usuario: Usuario,
    oc_comp_id: int | None = None,
    oc_bra_id: int | None = None,
    oc_poh_id: int | None = None,
) -> list[dict[str, Any]]:
    """Sync all linked OCs for a pedido, or one triple if provided.

    A controlled pedido needs ``administracion.actualizar_oc_controlada`` (403 otherwise). Its control/receipt rows
    are never touched; a ``controlado`` pedido whose OC gained units goes back to receiving (see the module docstring
    for the line rules). Each OC whose lines changed leaves one ``compras_eventos`` row with who, the OC, every changed
    line with its before and after values, and the pedido state change if any.
    """
    pedido = db.get(PedidoCompra, pedido_id)
    if pedido is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado")
    # Early answer for the common case; the check that decides runs again under the pedido lock below.
    _exigir_permiso_si_controlado(db, pedido, usuario)

    triples = triples_for_pedido(db, pedido)
    if not triples:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El pedido no tiene OC vinculada para sincronizar.",
        )

    if oc_comp_id is not None or oc_bra_id is not None or oc_poh_id is not None:
        if oc_comp_id is None or oc_bra_id is None or oc_poh_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="oc_comp_id, oc_bra_id y oc_poh_id deben ir juntos.",
            )
        target = (int(oc_comp_id), int(oc_bra_id), int(oc_poh_id))
        if target not in triples:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Esa OC no está vinculada a este pedido.",
            )
        triples = [target]

    # Every OC is read from GBP first: no pedido lock is held while GBP answers.
    leidas = [((c, b, p), _fetch_oc(c, b, p)) for c, b, p in triples]
    # Then every pedido of those OCs is locked once, in id order, BEFORE reading what was received; held until commit.
    try:
        bloquear_pedidos_de_ocs(db, triples)
    except OperationalError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El pedido está siendo recibido en Depósito. Reintentá en unos segundos.",
        ) from exc
    # Under the lock: the state a receipt may have changed while GBP answered decides the permission and the reopen.
    db.refresh(pedido)
    _exigir_permiso_si_controlado(db, pedido, usuario)
    results = [
        _aplicar_oc(db, oc_comp_id=c, oc_bra_id=b, oc_poh_id=p, headers=headers, details=details, usuario_id=usuario.id)
        for (c, b, p), (headers, details) in leidas
    ]
    estado_cambio = _reabrir_si_sumo_unidades(db, pedido, results)
    for result in results:
        if not result["cambios"]:
            continue
        db.add(
            CompraEvento(
                entidad_tipo=CompraEvento.ENTIDAD_TIPO_PEDIDO,
                entidad_id=pedido.id,
                tipo=EVENTO_OC_ACTUALIZADA,
                usuario_id=usuario.id,
                payload={
                    "oc": {
                        "comp_id": result["oc_comp_id"],
                        "bra_id": result["oc_bra_id"],
                        "poh_id": result["oc_poh_id"],
                    },
                    "cambios": result["cambios"],
                    **({"estado": estado_cambio} if estado_cambio else {}),
                },
            )
        )
    db.flush()
    return results


def _exigir_permiso_si_controlado(db: Session, pedido: PedidoCompra, usuario: Usuario) -> None:
    """403 on a controlled pedido for a user without ``administracion.actualizar_oc_controlada``."""
    if pedido.estado in ESTADOS_CONTROLADOS and not PermisosService(db).tiene_permiso(
        usuario, PERMISO_ACTUALIZAR_OC_CONTROLADA
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El pedido ya fue controlado: actualizar su OC requiere el permiso 'Actualizar OC controlada'.",
        )


def _reabrir_si_sumo_unidades(
    db: Session, pedido: PedidoCompra, results: list[dict[str, Any]]
) -> dict[str, str] | None:
    """A ``controlado`` pedido whose OC gained units goes back to receiving, so Depósito receives the extra units
    through the normal flow. Same transition rule as a receipt (``recalcular_estado``); nothing else is touched.

    Only reopens: a ``con_faltantes`` pedido whose lowered lines leave nothing pending is NOT closed here (the owner
    asked to add units, never to change the control); Depósito closes it as today."""
    if not any(c["accion"] in ("cantidad_subida", "agregada") for r in results for c in r["cambios"]):
        return None
    return reabrir_si_quedo_pendiente(db, pedido)


def recalcular_estado_controlado(db: Session, pedido: PedidoCompra) -> dict[str, str] | None:
    """After a manual sobrante edit: a controlled pedido (controlado / con_faltantes) takes the state its saldos give
    (``recalcular_estado``), so a sobrante put back to the real excess closes it again. Leaving con_faltantes retracts
    its faltantes alert, as a receipt does. Returns the state change for the audit, or None."""
    if pedido.estado not in ESTADOS_CONTROLADOS:
        return None
    from app.services.recepcion_service import (  # recepcion imports the mirror
        _retractar_faltantes_si_ya_no_admite,
        computar_saldos,
        recalcular_estado,
    )

    db.flush()
    saldos = [
        {
            "pod_id": linea.pod_id,
            "saldo": linea.saldo_pendiente,
            "oc_comp_id": linea.oc_comp_id,
            "oc_bra_id": linea.oc_bra_id,
            "oc_poh_id": linea.oc_poh_id,
        }
        for linea in computar_saldos(db, pedido).lineas
    ]
    antes = pedido.estado
    despues = recalcular_estado(db, pedido, saldos)
    if despues == antes:
        return None
    if despues != "con_faltantes":
        _retractar_faltantes_si_ya_no_admite(db, pedido)
    return {"antes": antes, "despues": despues}


def reabrir_si_quedo_pendiente(db: Session, pedido: PedidoCompra) -> dict[str, str] | None:
    """Move a ``controlado`` pedido that has units pending again back to receiving (``recalcular_estado``, the same
    rule a receipt uses). Returns the state change for the audit, or None."""
    if pedido.estado != "controlado":
        return None
    from app.services.recepcion_service import computar_saldos, recalcular_estado  # recepcion imports the mirror

    db.flush()
    saldos = [
        {
            "pod_id": linea.pod_id,
            "saldo": linea.saldo_pendiente,
            "oc_comp_id": linea.oc_comp_id,
            "oc_bra_id": linea.oc_bra_id,
            "oc_poh_id": linea.oc_poh_id,
        }
        for linea in computar_saldos(db, pedido).lineas
    ]
    antes = pedido.estado
    despues = recalcular_estado(db, pedido, saldos)
    return {"antes": antes, "despues": despues} if despues != antes else None
