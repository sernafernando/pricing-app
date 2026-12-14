"""Schema of the personal sidebar menu (`routers/menu_personal.py`, ODD menu-personal S4).

Paths are the app's own sidebar paths, query included (`/metricas-ml?canal=fuera`): they start with a single `/`,
hold no whitespace or backslash and fit the 255-char column, so a stored home can never send the browser to another
site (`//host`, `/\\host`, `https://...`). Hidden entries must also be sidebar entries (`RUTAS_SIDEBAR`). At most
200 hidden entries, repeated ones kept once in their first position. Unknown fields are refused. Every violation is a 422 before anything is written.
"""

from __future__ import annotations

from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

RutaMenu = Annotated[str, StringConstraints(pattern=r"^/([^/\s\\][^\s\\]{0,253})?$")]

# Every entry `Sidebar.jsx` shows (its `path:` values): only these can be hidden. Kept equal to the sidebar by
# tests/unit/test_menu_catalogo_sidebar.py, so a new sidebar entry fails CI until it is added here.
RUTAS_SIDEBAR: frozenset[str] = frozenset(
    {
        "/ml-publicaciones",
        "/abm-productos",
        "/tienda",
        "/precios-listas",
        "/mla-banlist",
        "/items-sin-mla",
        "/prearmadas-disponibles",
        "/sell-in",
        "/ml-repair-control",
        "/pedidos-preparacion",
        "/produccion",
        "/prearmado",
        "/turbo-routing",
        "/clientes",
        "/tareas",
        "/whatsapp",
        "/mail",
        "/whatsapp/estado",
        "/whatsapp/numeros",
        "/crm/oportunidades",
        "/crm/pipeline/metricas",
        "/crm/etapas",
        "/calendario",
        "/crm/mi-dia",
        "/crm/equipo",
        "/config-operaciones",
        "/etiquetas/reescribir-lh",
        "/gestion-full",
        "/traza",
        "/seguimiento-envios",
        "/inicio",
        "/rma",
        "/control-deposito",
        "/claims",
        "/ml-preguntas",
        "/consultas/ranking",
        "/metricas-ml",
        "/ml-ads-aportes",
        "/ml-ventas-listado",
        "/dashboard-tplink",
        "/ventas-fuera-listado",
        "/dashboard-ventas-fuera",
        "/metricas-ml/cargas",
        "/dashboard-tienda-nube",
        "/mercado",
        "/calculos",
        "/ultimos-cambios",
        "/cuentas-corrientes",
        "/rrhh/empleados",
        "/rrhh/presentismo",
        "/rrhh/sanciones",
        "/rrhh/vacaciones",
        "/rrhh/cuenta-corriente",
        "/rrhh/horarios",
        "/rrhh/horas-extras",
        "/rrhh/sueldos",
        "/rrhh/reportes",
        "/administracion/proveedores",
        "/administracion/compras",
        "/administracion/bancos",
        "/administracion/impuestos",
        "/administracion/caja",
        "/tickets",
        "/tickets/admin",
        "/tickets/triage/ejemplos",
        "/document-designer",
        "/gestion-pm",
        "/mis-sub-pms",
        "/admin",
        "/api-docs",
        "/acciones-ia",
        "/gestion/alertas",
        "/free-shipping-alerts",
        "/novedades",
        "/ayuda",
    }
)


# Entries that left the sidebar: someone may still have one stored as hidden, so a save drops it instead of a 422.
# '/cumpleanos': the birthdays are events of the calendar now (L-cumple).
RUTAS_RETIRADAS: frozenset[str] = frozenset({"/cumpleanos"})


class MenuPersonal(BaseModel):
    """The caller's hidden sidebar entries and chosen home page (`None` = the first permitted page)."""

    model_config = ConfigDict(extra="forbid")

    ocultos: list[RutaMenu] = Field(max_length=200)
    inicio: Optional[RutaMenu] = None

    @field_validator("ocultos")
    @classmethod
    def _del_sidebar_sin_repetidos(cls, ocultos: list[str]) -> list[str]:
        vigentes = [ruta for ruta in dict.fromkeys(ocultos) if ruta not in RUTAS_RETIRADAS]
        desconocidas = [ruta for ruta in vigentes if ruta not in RUTAS_SIDEBAR]
        if desconocidas:
            raise ValueError(f"not sidebar entries: {', '.join(desconocidas)}")
        return vigentes
