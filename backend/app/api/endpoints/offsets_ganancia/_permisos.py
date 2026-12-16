"""Who may read offsets: any screen that calls the read (security, same class as #2742; callers in
`tests/routers/test_offsets_permisos.py`). Writes keep `config.editar_constantes` inside each handler."""

PERMISOS_LECTURA = [
    "productos.ver",  # Productos, Publicaciones ML: offsets vigentes, tipo de cambio, filtros of a group
    "ml_ops.ver",  # Publicaciones ML
    "ventas_fuera.ver_dashboard",  # Gestionar Offsets (ModalOffset)
    "ventas_tn.ver_dashboard",  # Gestionar Offsets (ModalOffset)
    "sell_in.ver",  # Sell in: Grupos tab, Sell out campaigns, tacticals
    "grupos.ver",  # Grupos tab
    "config.editar_constantes",  # edits the groups and offsets
]

# The catalog search: Gestionar Offsets and the Sell in / Sell out / tactical pickers (all inside /sell-in).
PERMISOS_BUSCAR_CATALOGO = ["ventas_fuera.ver_dashboard", "ventas_tn.ver_dashboard", "sell_in.ver"]
