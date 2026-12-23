"""The own permission of each module that every logged-in user used to see (owner 21/12, TP-Link role).

Before, Cumpleaños, Calendario, Mis pendientes, Novedades, Ayuda and Notificaciones were open to any logged-in user and
ML Ads rode on `ml_metricas.ver_ganancia`, so no role could be denied one of them alone. Each now has its own code,
required by the menu entry, the route and (where the module has one) its endpoints. The seed migration grants each one
to every role that saw the module before, except the TP-Link role.
"""

PERMISO_CUMPLEANOS = "cumpleanos.ver"
PERMISO_CALENDARIO = "calendario.ver"
PERMISO_PENDIENTES = "pendientes.ver"
PERMISO_ML_ADS = "ml_ads.ver"
# ML Ads > Cupones alone (owner 21/12, "tp-link no carga nada"): the coupon reads, without the rest of ML Ads nor
# `ml_metricas.ver_ganancia`. Granted to the TP-Link role and to everyone who saw the tab before.
PERMISO_ML_ADS_CUPONES = "ml_ads.ver_cupones"
PERMISO_NOVEDADES = "novedades.ver"
PERMISO_AYUDA = "ayuda.ver"
PERMISO_NOTIFICACIONES = "notificaciones.ver"
