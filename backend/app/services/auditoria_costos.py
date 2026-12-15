"""What the web audit screens hide from a user (handoffs/auditoria-costos-web-bug-tarea.md). Rule: "see exactly what
the web shows". An audit row's values hide the same figures the screen they come from hides, no more and no less:

- A product change: what Productos, Tienda and the product detail blank without `productos.ver_costos`
  (`productos_shared.sin_costos_no_si`, `productos_detail`): the ERP list cost (`costo`, `costo_ars`) and the
  weighted average (`ppp`). Costo SI and every markup go to every user there, so they stay here too.
- A sale cost edit (`VENTA_COSTO_EDITADO`, written by `ventas_costo_manual.auditar`): what the screen of that sale
  hides, told by `venta.origen`. Ventas por fuera (`metrica`, `override`): its own permissions and keys
  (`ml_daily_metrics.visibilidad`: cost, ganancia and markup apart, over the dashboard's keys). A PDF operation line
  (`linea_pdf`, `ventas_fuera_pdf.overrides`): the same permissions over the PDF screen's keys (`visibilidad.CLAVES`,
  which name the line's `precio_costo` too). Tienda Nube (`tn_metrica`, `tn_override`): cost,
  ganancia and markups only with `ventas_tn.ver_ganancia` (`ventas_tienda_nube.COSTO_TN`). Any other origin: every
  one of those figures, whatever the permissions (fail closed).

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
ORIGENES_FUERA: FrozenSet[str] = frozenset({"metrica", "override"})
ORIGENES_TN: FrozenSet[str] = frozenset({"tn_metrica", "tn_override"})
ORIGEN_PDF = "linea_pdf"


def _sin(value: Any, claves: FrozenSet[str]) -> Any:
    if not claves:
        return value
    if isinstance(value, dict):
        return {k: _sin(v, claves) for k, v in value.items() if k not in claves}
    if isinstance(value, list):
        return [_sin(v, claves) for v in value]
    return value


def _origen(valores: Any) -> Any:
    venta = valores.get("venta") if isinstance(valores, dict) else None
    return venta.get("origen") if isinstance(venta, dict) else None


@dataclass(frozen=True)
class Ocultas:
    """The keys one caller may not see: in product changes and in each kind of sale's cost edits."""

    producto: FrozenSet[str]
    venta_fuera: FrozenSet[str]
    venta_pdf: FrozenSet[str]
    venta_tn: FrozenSet[str]
    venta_desconocida: FrozenSet[str]

    def valores(self, tipo_accion: Any, valores: Any) -> Any:
        """An audit row's `valores_anteriores` / `valores_nuevos` as this caller may see them."""
        tipo = getattr(tipo_accion, "value", tipo_accion)
        if tipo not in TIPOS_VENTA:
            return _sin(valores, self.producto)
        origen = _origen(valores)
        if origen in ORIGENES_FUERA:
            return _sin(valores, self.venta_fuera)
        if origen == ORIGEN_PDF:
            return _sin(valores, self.venta_pdf)
        if origen in ORIGENES_TN:
            return _sin(valores, self.venta_tn)
        return _sin(valores, self.venta_desconocida)


def ocultas_para(db: Session, usuario: Usuario) -> Ocultas:
    """What `usuario` may not see in the audit values (one permission read per code, once per request)."""
    permisos = PermisosService(db)

    def tiene(codigo: str) -> bool:
        return permisos.tiene_permiso(usuario, codigo)

    # Imported here: the Tienda Nube endpoint module is the source of its screen's rule (and imports services).
    from app.api.endpoints.ventas_tienda_nube import COSTO_TN, VER_GANANCIA_TN

    faltan = visibilidad.faltantes(tiene)
    todas_fuera = visibilidad.claves_dashboard(visibilidad.FIGURAS) | visibilidad.claves(visibilidad.FIGURAS)
    return Ocultas(
        producto=frozenset() if tiene(VER_COSTOS) else CLAVES_PRODUCTO,
        venta_fuera=visibilidad.claves_dashboard(faltan),
        venta_pdf=visibilidad.claves(faltan),
        venta_tn=frozenset() if tiene(VER_GANANCIA_TN) else COSTO_TN,
        venta_desconocida=todas_fuera | COSTO_TN,
    )
