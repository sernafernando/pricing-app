"""What the web audit screens hide from a user (handoffs/auditoria-costos-web-bug-tarea.md). Rule: "see exactly what
the web shows". An audit row's values hide the same figures the screen they come from hides, no more and no less:

- A product change: what Productos, Tienda and the product detail blank without `productos.ver_costos`
  (`productos_shared.sin_costos_no_si`, `productos_detail`): the ERP list cost (`costo`, `costo_ars`) and the
  weighted average (`ppp`). Costo SI and every markup go to every user there, so they stay here too.
- A sale cost edit (`VENTA_COSTO_EDITADO`, written by `ventas_costo_manual.auditar`): what Ventas por fuera hides,
  through its own permissions and keys (`ml_daily_metrics.visibilidad`: cost, ganancia and markup apart).

The keys are dropped at any depth; the row itself (who, when, what kind of change, comment) stays.
"""

from dataclasses import dataclass
from typing import Any, FrozenSet

from sqlalchemy.orm import Session

from app.models.auditoria import TipoAccion
from app.models.usuario import Usuario
from app.services.ml_daily_metrics import visibilidad
from app.services.permisos_service import PermisosService

VER_COSTOS = "productos.ver_costos"
# The product fields `sin_costos_no_si` and the product detail blank without VER_COSTOS.
CLAVES_PRODUCTO: FrozenSet[str] = frozenset({"costo", "costo_ars", "ppp"})
TIPOS_VENTA: FrozenSet[str] = frozenset({TipoAccion.VENTA_COSTO_EDITADO.value})


def _sin(value: Any, claves: FrozenSet[str]) -> Any:
    if not claves:
        return value
    if isinstance(value, dict):
        return {k: _sin(v, claves) for k, v in value.items() if k not in claves}
    if isinstance(value, list):
        return [_sin(v, claves) for v in value]
    return value


@dataclass(frozen=True)
class Ocultas:
    """The keys one caller may not see: in product changes and in sale cost edits."""

    producto: FrozenSet[str]
    venta: FrozenSet[str]

    def valores(self, tipo_accion: Any, valores: Any) -> Any:
        """An audit row's `valores_anteriores` / `valores_nuevos` as this caller may see them."""
        tipo = getattr(tipo_accion, "value", tipo_accion)
        return _sin(valores, self.venta if tipo in TIPOS_VENTA else self.producto)


def ocultas_para(db: Session, usuario: Usuario) -> Ocultas:
    """What `usuario` may not see in the audit values (one permission read per code, once per request)."""
    permisos = PermisosService(db)

    def tiene(codigo: str) -> bool:
        return permisos.tiene_permiso(usuario, codigo)

    return Ocultas(
        producto=frozenset() if tiene(VER_COSTOS) else CLAVES_PRODUCTO,
        venta=visibilidad.claves_dashboard(visibilidad.faltantes(tiene)),
    )
