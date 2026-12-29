"""
Service para el control de bajada a depósito de items RMA.

Maneja la lógica de negocio del escaneo en dos pasos:
1. RMA escanea → pendiente → rma
2. Depósito escanea con operador → rma → deposito

Y la excepción "no baja" para items que no van al depósito.
"""

import logging
from datetime import UTC, datetime, date
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Query, Session

from app.core.constants import BUSINESS_TIMEZONE
from app.models.rma_caso import RmaCaso
from app.models.rma_caso_historial import RmaCasoHistorial
from app.models.rma_caso_item import RmaCasoItem
from app.models.rma_control_deposito_item import ControlDepoItem
from app.models.operador import Operador
from app.models.operador_actividad import OperadorActividad
from app.models.usuario import Usuario
from app.services import sale_units

logger = logging.getLogger(__name__)

# Terminal states — cannot be scanned or changed
_TERMINAL_STATES = {"deposito", "no_baja"}


class ControlDepositoService:
    """Business logic for depósito control checklist."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ── Create entry (idempotent) ─────────────────────────

    def crear_entrada(self, item: RmaCasoItem, caso: RmaCaso, *, user_id: int) -> ControlDepoItem:
        """Create a checklist entry for an RMA item. Idempotent: an existing one is kept as it is, except an old one,
        which being sent again makes current from now. Its previous date stays in the case's history."""
        existing = self.db.query(ControlDepoItem).filter(ControlDepoItem.rma_caso_item_id == item.id).first()
        if existing:
            if existing.viejo:
                enviado = existing.created_at
                if enviado.tzinfo is None:  # SQLite drops the zone; what is stored is UTC
                    enviado = enviado.replace(tzinfo=UTC)
                dia = enviado.astimezone(ZoneInfo(BUSINESS_TIMEZONE)).strftime("%d/%m/%Y")
                self._registrar_viejo(existing, f"sí, enviado el {dia}", "no", user_id)
                existing.marcado_viejo = False
                existing.created_at = datetime.now(UTC)
                self.db.flush()
            return existing

        entry = ControlDepoItem(
            rma_caso_item_id=item.id,
            caso_id=caso.id,
            numero_caso=caso.numero_caso,
            serial_number=item.serial_number,
            ean=item.ean,
            item_id=item.item_id,
            producto_desc=item.producto_desc,
            estado="pendiente",
        )
        self.db.add(entry)
        self.db.flush()

        logger.info(
            "Control depósito: entrada creada para item %d (caso %s, serial=%s)",
            item.id,
            caso.numero_caso,
            item.serial_number,
        )
        return entry

    def _registrar_viejo(self, entry: ControlDepoItem, antes: str, despues: str, user_id: int) -> None:
        self.db.add(
            RmaCasoHistorial(
                caso_id=entry.caso_id,
                caso_item_id=entry.rma_caso_item_id,
                campo="control_deposito_viejo",
                valor_anterior=antes,
                valor_nuevo=despues,
                usuario_id=user_id,
            )
        )

    # ── Scan ──────────────────────────────────────────────

    def _buscar_activo(self, codigo: str) -> Optional[ControlDepoItem]:
        """The active item of a scanned code: by serie, or else by EAN. The current ones go before the old ones."""
        entry = (
            self.db.query(ControlDepoItem)
            .filter(ControlDepoItem.serial_number == codigo, ControlDepoItem.estado.notin_(_TERMINAL_STATES))
            .order_by(ControlDepoItem.viejo, ControlDepoItem.id)
            .first()
        )
        if entry:
            return entry

        matches = (
            self.db.query(ControlDepoItem)
            .filter(ControlDepoItem.ean == codigo, ControlDepoItem.estado.notin_(_TERMINAL_STATES))
            .order_by(ControlDepoItem.id)
            .all()
        )
        # Units of one EAN look the same to the scanner, so with more than one the person says which is in hand,
        # whatever their states: picking one could move a unit nobody scanned. While there is a current one, only the
        # old ones still pending stay out: a unit of the backlog already in RMA is as likely to be the one in hand.
        hay_actual = any(not e.marcado_viejo for e in matches)
        candidatos = [e for e in matches if not e.viejo] if hay_actual else matches
        if len(candidatos) <= 1:
            return candidatos[0] if candidatos else None

        raise HTTPException(
            409,
            detail={
                "message": f"Hay {len(candidatos)} items con EAN {codigo}. Elegí cuál es.",
                "elegir": True,
                "items": [
                    {
                        "id": e.id,
                        "serial_number": e.serial_number,
                        "numero_caso": e.numero_caso,
                        "producto_desc": e.producto_desc,
                        "estado": e.estado,
                        "created_at": e.created_at.isoformat() if e.created_at else None,
                    }
                    for e in candidatos
                ],
            },
        )

    def _elegido(self, codigo: str, item_id: int) -> ControlDepoItem:
        """One item of a scanned code, already chosen: from the list, or by the scan that asked for the PIN."""
        entry = (
            self.db.query(ControlDepoItem)
            .filter(
                ControlDepoItem.id == item_id,
                or_(ControlDepoItem.serial_number == codigo, ControlDepoItem.ean == codigo),
                ControlDepoItem.estado.notin_(_TERMINAL_STATES),
            )
            .first()
        )
        if not entry:
            raise HTTPException(409, "Ese item ya cambió. Volvé a escanear.")
        return entry

    def scan(
        self,
        codigo: str,
        user: Usuario,
        operador_id: Optional[int] = None,
        item_id: Optional[int] = None,
    ) -> dict:
        """Scan a serial or EAN to advance the item state.

        Logic:
        1. Try exact serial_number match (only active items, current before old)
        2. If no serial match, try EAN match, current before old
        3. Several units → 409 with the list to choose from; the scan is sent again with the chosen `item_id`
        4. If item is pendiente → set to rma (RMA scan, no operador needed)
        5. If item is rma → require operador_id, set to deposito (Depósito scan)
        6. If item is terminal → 400

        Returns dict with item data and action taken.
        """
        codigo = codigo.strip()
        if not codigo:
            raise HTTPException(400, "Código vacío")

        entry = self._elegido(codigo, item_id) if item_id else self._buscar_activo(codigo)

        # 3. Not found at all — check if it's already terminal
        if not entry:
            terminal = (
                self.db.query(ControlDepoItem)
                .filter(
                    or_(
                        ControlDepoItem.serial_number == codigo,
                        ControlDepoItem.ean == codigo,
                    ),
                    ControlDepoItem.estado.in_(_TERMINAL_STATES),
                )
                .first()
            )
            if terminal:
                raise HTTPException(
                    400,
                    f"Item ya procesado (estado: {terminal.estado})",
                )
            raise HTTPException(404, f"No se encontró item activo con código '{codigo}'")

        now = datetime.now(UTC)

        # 4. State transition
        if entry.estado == "pendiente":
            # RMA scan — no operador needed
            old_estado = entry.estado
            entry.estado = "rma"
            entry.pistoleado_rma_por = user.id
            entry.pistoleado_rma_fecha = now
            action = "rma_scan"

        elif entry.estado == "rma":
            # Depósito scan — operador required
            if not operador_id:
                # Tell frontend to ask for operador PIN
                return {
                    "requires_operador": True,
                    "item": self._serialize(entry),
                    "message": "Item requiere escaneo de depósito con PIN de operador",
                }

            operador = self.db.query(Operador).filter(Operador.id == operador_id, Operador.activo.is_(True)).first()
            if not operador:
                raise HTTPException(404, "Operador no encontrado o inactivo")

            old_estado = entry.estado
            entry.estado = "deposito"
            entry.pistoleado_depo_por = user.id
            entry.pistoleado_depo_operador_id = operador_id
            entry.pistoleado_depo_fecha = now
            action = "deposito_scan"

            # Log operator activity
            self.db.add(
                OperadorActividad(
                    operador_id=operador_id,
                    usuario_id=user.id,
                    tab_key="control-deposito",
                    accion="scan_deposito",
                    detalle={
                        "control_depo_item_id": entry.id,
                        "codigo": codigo,
                        "numero_caso": entry.numero_caso,
                        "serial_number": entry.serial_number,
                    },
                )
            )
        else:
            raise HTTPException(400, f"Estado '{entry.estado}' no permite escaneo")

        # A unit sold in Pricing: back in the depot, it can be sold again if RMA marked it fit for sale.
        sellable = sale_units.give_back(self.db, entry, user.id)

        # Audit trail in RMA historial
        self.db.add(
            RmaCasoHistorial(
                caso_id=entry.caso_id,
                caso_item_id=entry.rma_caso_item_id,
                campo="control_deposito_estado",
                valor_anterior=old_estado,
                valor_nuevo=entry.estado,
                usuario_id=user.id,
            )
        )

        self.db.flush()

        logger.info(
            "Control depósito scan: item %d (%s) → %s by user %d",
            entry.id,
            codigo,
            entry.estado,
            user.id,
        )

        return {
            "requires_operador": False,
            "item": self._serialize(entry),
            "action": action,
            "message": (
                f"{entry.serial_number or 'Sin serie'} · {entry.numero_caso} → "
                f"{'Depósito' if entry.estado == 'deposito' else 'RMA'}"
                f"{f'. {sellable}' if sellable else ''}"
            ),
        }

    # ── Mark as "no baja" ─────────────────────────────────

    def marcar_no_baja(
        self,
        item_id: int,
        user: Usuario,
        motivo: str,
    ) -> ControlDepoItem:
        """Mark an item as 'no baja a depósito'. Only from pendiente or rma."""
        entry = self.db.query(ControlDepoItem).filter(ControlDepoItem.id == item_id).first()
        if not entry:
            raise HTTPException(404, f"Item de control #{item_id} no encontrado")

        if entry.estado in _TERMINAL_STATES:
            raise HTTPException(
                400,
                f"Item ya está en estado terminal: {entry.estado}",
            )

        old_estado = entry.estado
        now = datetime.now(UTC)

        entry.estado = "no_baja"
        entry.no_baja_confirmado_por = user.id
        entry.no_baja_fecha = now
        entry.no_baja_motivo = motivo.strip()

        # Audit trail
        self.db.add(
            RmaCasoHistorial(
                caso_id=entry.caso_id,
                caso_item_id=entry.rma_caso_item_id,
                campo="control_deposito_estado",
                valor_anterior=old_estado,
                valor_nuevo="no_baja",
                usuario_id=user.id,
            )
        )

        self.db.flush()

        logger.info(
            "Control depósito no_baja: item %d (caso %s) by user %d — motivo: %s",
            entry.id,
            entry.numero_caso,
            user.id,
            motivo[:100],
        )
        return entry

    # ── Mark as old ───────────────────────────────────────

    def marcar_viejos(self, ids: list[int], viejo: bool, user: Usuario) -> dict[str, int]:
        """Mark pending items as old, or take the mark away, with a record in each case's history. Items that are no
        longer pending, or already as asked, are left alone and counted as `omitidos`."""
        pedidos = set(ids)
        entries = (
            self.db.query(ControlDepoItem)
            .filter(
                ControlDepoItem.id.in_(pedidos),
                ControlDepoItem.estado == "pendiente",
                ControlDepoItem.marcado_viejo.is_(not viejo),
            )
            .order_by(ControlDepoItem.id)
            .with_for_update()
            .all()
        )
        for entry in entries:
            entry.marcado_viejo = viejo
            self._registrar_viejo(entry, "no" if viejo else "sí", "sí" if viejo else "no", user.id)
        self.db.flush()
        logger.info("Control depósito: %d items marked viejo=%s by user %d", len(entries), viejo, user.id)
        return {"cambiados": len(entries), "omitidos": len(pedidos) - len(entries)}

    # ── List ──────────────────────────────────────────────

    @staticmethod
    def _filtrar(query: Query, fecha_desde: Optional[date], fecha_hasta: Optional[date], ver_viejos: bool) -> Query:
        """What the list and the counters look at: the current items of those dates and, with `ver_viejos`, every old
        one too, whatever its date (they go back months)."""
        actuales = [ControlDepoItem.viejo.is_(False)]
        if fecha_desde:
            actuales.append(func.date(ControlDepoItem.created_at) >= fecha_desde)
        if fecha_hasta:
            actuales.append(func.date(ControlDepoItem.created_at) <= fecha_hasta)
        if ver_viejos:
            return query.filter(or_(ControlDepoItem.viejo, and_(*actuales)))
        return query.filter(*actuales)

    def listar(
        self,
        fecha_desde: Optional[date] = None,
        fecha_hasta: Optional[date] = None,
        estado: Optional[str] = None,
        search: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
        ver_viejos: bool = False,
    ) -> tuple[list[ControlDepoItem], int]:
        """Paginated list with filters. Returns (items, total_count)."""
        query = self._filtrar(self.db.query(ControlDepoItem), fecha_desde, fecha_hasta, ver_viejos)

        if estado:
            query = query.filter(ControlDepoItem.estado == estado)
        if search:
            search_term = f"%{search.strip()}%"
            query = query.filter(
                or_(
                    ControlDepoItem.serial_number.ilike(search_term),
                    ControlDepoItem.ean.ilike(search_term),
                    ControlDepoItem.numero_caso.ilike(search_term),
                    ControlDepoItem.producto_desc.ilike(search_term),
                )
            )

        total = query.count()

        items = (
            query.order_by(ControlDepoItem.created_at.desc(), ControlDepoItem.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )

        return items, total

    # ── Stats ─────────────────────────────────────────────

    def stats(
        self,
        fecha_desde: Optional[date] = None,
        fecha_hasta: Optional[date] = None,
        ver_viejos: bool = False,
    ) -> dict:
        """Count per estado for the same dates and `ver_viejos` as `listar` (not its state or search), plus how many
        old ones there are in all."""
        query = self.db.query(
            ControlDepoItem.estado,
            func.count(ControlDepoItem.id),
        )
        query = self._filtrar(query, fecha_desde, fecha_hasta, ver_viejos)

        rows = query.group_by(ControlDepoItem.estado).all()

        result = {"pendiente": 0, "rma": 0, "deposito": 0, "no_baja": 0, "total": 0}
        for estado_val, count in rows:
            result[estado_val] = count
            result["total"] += count
        result["viejos"] = self.db.query(ControlDepoItem).filter(ControlDepoItem.viejo).count()

        return result

    # ── Serialization ─────────────────────────────────────

    def _serialize(self, entry: ControlDepoItem) -> dict:
        """Serialize a ControlDepoItem to dict."""
        return {
            "id": entry.id,
            "rma_caso_item_id": entry.rma_caso_item_id,
            "caso_id": entry.caso_id,
            "numero_caso": entry.numero_caso,
            "serial_number": entry.serial_number,
            "ean": entry.ean,
            "item_id": entry.item_id,
            "producto_desc": entry.producto_desc,
            "estado": entry.estado,
            "viejo": entry.viejo,
            "pistoleado_rma_por": entry.pistoleado_rma_por,
            "pistoleado_rma_fecha": entry.pistoleado_rma_fecha.isoformat() if entry.pistoleado_rma_fecha else None,
            "pistoleado_depo_por": entry.pistoleado_depo_por,
            "pistoleado_depo_operador_id": entry.pistoleado_depo_operador_id,
            "pistoleado_depo_fecha": entry.pistoleado_depo_fecha.isoformat() if entry.pistoleado_depo_fecha else None,
            "no_baja_confirmado_por": entry.no_baja_confirmado_por,
            "no_baja_fecha": entry.no_baja_fecha.isoformat() if entry.no_baja_fecha else None,
            "no_baja_motivo": entry.no_baja_motivo,
            "created_at": entry.created_at.isoformat() if entry.created_at else None,
        }
