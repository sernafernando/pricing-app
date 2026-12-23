"""Who may call the Preparación / Envíos routers: the permissions of the screens that call each route (security, same
class as #2742). The caller map is in `tests/routers/test_preparacion_permisos.py`."""

from app.api.endpoints.pedidos_export_simple import PERMISO_PEDIDOS_PENDIENTES

# /pedidos-preparacion (`ordenes.ver_preparacion`) loads the summary, the shipping types, the totals and the banlist on
# mount, whatever tab the user may see; the Preparación tab (`produccion.ver_preparacion`) and /produccion
# (`produccion.ver_combos`) read them too, the components on click.
PERMISOS_PREPARACION_LECTURA = ["ordenes.ver_preparacion", "produccion.ver_preparacion", "produccion.ver_combos"]
# The sync button: the Preparación tab and /produccion. A write with no permission of its own.
PERMISOS_PREPARACION_SYNC = ["produccion.ver_preparacion", "produccion.ver_combos"]
# Marking / unmarking a pre-armed product (the Preparación tab's button).
PERMISO_PREARMADO = "produccion.marcar_prearmado"
# The Códigos postales tab, which also edits the cordón and imports the xlsx (no write permission of its own).
PERMISO_CODIGOS_POSTALES = "envios_flex.ver_codigos_postales"
# The logísticas list: Envíos Flex, Etiquetas ML, Export and Pistoleado tabs, /config-operaciones.
PERMISOS_LOGISTICAS_LECTURA = [
    "envios_flex.ver",
    "envios_flex.pistoleado",
    "pedidos.ver_pendientes",
    "preparacion.etiquetas_ml",
    "envios_flex.config",
    "envios_flex.gestionar_logisticas",
]
# The transportes list: Envíos Flex and Export tabs, /config-operaciones.
PERMISOS_TRANSPORTES_LECTURA = [
    "envios_flex.ver",
    "pedidos.ver_pendientes",
    "envios_flex.config",
    "envios_flex.gestionar_logisticas",
]
# Creating, editing, deactivating logísticas / transportes: Envíos Flex's Logísticas modal
# (`envios_flex.gestionar_logisticas`) and /config-operaciones (`envios_flex.config`).
PERMISOS_LOGISTICAS_ESCRITURA = ["envios_flex.gestionar_logisticas", "envios_flex.config"]
# `/pedidos-export/*` and `/pedidos-export-v2/*`: no screen calls them (MCP excludes them). They are the Export orders,
# so they take the Export tab's permission.
PERMISO_PEDIDOS_EXPORT = PERMISO_PEDIDOS_PENDIENTES
