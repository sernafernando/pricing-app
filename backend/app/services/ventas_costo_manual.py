"""Manual sale cost edits of ventas por fuera and Tienda Nube: the permission and the audit row.

Owner rule L0212-gbp-13..18 (handoffs/vpf-pdf-metricas-tarea.md): a sale's cost is a snapshot of the sale; L0212-gbp-14:
"manual edit (permission-gated, logged) is the only way to change a stored cost" (por fuera and TN alike). Every
endpoint that types, replaces or removes a manual sale cost (Métricas por fuera `ventas_fuera_ml_metricas` and its
overrides, the PDF lines' fixes, Tienda Nube's metrics and overrides) needs `ventas.editar_costo` (seeded for ADMIN
only) and writes one `auditoria` row in the caller's transaction: who (`usuario_id`), when (`fecha`), the sale (`venta`
inside both value sets), the old and the new cost and the optional reason (`comentario`). The row is only added
here; the caller's commit stores both or none.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.exceptions import ErrorCode, api_error
from app.models.auditoria import Auditoria, TipoAccion
from app.services.permisos_service import PermisosService

PERMISO_EDITAR_COSTO = "ventas.editar_costo"
MOTIVO_MAX = 500  # `auditoria.comentario` is VARCHAR(500)


def puede_editar(db: Session, usuario: Any) -> bool:
    return PermisosService(db).tiene_permiso(usuario, PERMISO_EDITAR_COSTO)


def exigir_permiso(db: Session, usuario: Any) -> None:
    """403 (INSUFFICIENT_PERMISSIONS, like `require_permiso`) without `ventas.editar_costo`."""
    if not puede_editar(db, usuario):
        raise api_error(403, ErrorCode.INSUFFICIENT_PERMISSIONS, f"Permiso requerido: {PERMISO_EDITAR_COSTO}")


def monto(valor: Optional[Decimal | float | int | str]) -> Optional[str]:
    """An amount as plain text for the audit JSON, without trailing zeros: 1000.000000 -> '1000', None stays None."""
    if valor is None:
        return None
    texto = format(Decimal(str(valor)), "f")
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def auditar(
    db: Session,
    *,
    usuario_id: int,
    venta: dict,
    item_id: Optional[int],
    antes: dict,
    despues: dict,
    motivo: Optional[str],
) -> None:
    """Add the audit row of one manual cost change to the session (no commit). Nothing when the cost did not
    change."""
    if antes == despues:
        return
    db.add(
        Auditoria(
            item_id=item_id,
            usuario_id=usuario_id,
            tipo_accion=TipoAccion.VENTA_COSTO_EDITADO,
            valores_anteriores={"venta": venta, **antes},
            valores_nuevos={"venta": venta, **despues},
            comentario=motivo or None,
            fecha=datetime.now(timezone.utc).replace(tzinfo=None),  # naive UTC, like the column's default
        )
    )
