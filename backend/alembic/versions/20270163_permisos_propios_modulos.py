"""Own permission for seven modules, granted to everyone who sees them today except the TP-Link role

Revision ID: 20270163_permisos_propios_modulos
Revises: 20270162_clasica_auto_delete
Create Date: 2026-12-21

Owner 21/12 (TP-Link role): "Cumpleaños no debería verlo. Calendario no debería verlo. Mis pendientes no debería
verlo. ml Ads no debería verlo y no puedo sacarselo, no entiendo porque no tiene un permiso propio. novedades no
deberían verlo. ayuda no deberían verlo." + "las notificaciones no deberían verlas".

Seeds `cumpleanos.ver`, `calendario.ver`, `pendientes.ver`, `ml_ads.ver`, `novedades.ver`, `ayuda.ver` and
`notificaciones.ver`, and grants each one so that nobody but the TP-Link role loses a module on deploy:
- the six modules every logged-in user saw: to every role except the TP-Link role;
- ML Ads, whose menu entry and endpoints asked for `ml_metricas.ver_ganancia`: to every role that has it, except the
  TP-Link role, plus a per-user grant to every user outside the TP-Link role whose `ml_metricas.ver_ganancia` came from a
  per-user grant.
SUPERADMIN has them all implicitly.

Owner 21/12: "al sacarle dashboard tp no entra a métricas el usuario de tp" + "pero dashboard ml le muestra una ventana
vieja": the TP-Link role opens Métricas with its own `ml_metricas.ver` (granted here) and never with the old Dashboard
ML's `ventas_ml.ver_dashboard`.

Data only and re-runnable, but NOT purely additive: besides the inserts it removes `ventas_ml.ver_dashboard` from the
TP-Link role (`roles_permisos_base`), and it writes per-user denials (`concedido=false`) of the seven modules for every
user with `tplink.solo`. The downgrade drops the seven permissions with every grant and denial; it does not give the
TP-Link role `ventas_ml.ver_dashboard` back and keeps its `ml_metricas.ver`. Merge before the code that requires them
(feat/tplink-permisos-modulos).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270163_permisos_propios_modulos"
down_revision: Union[str, None] = "20270162_clasica_auto_delete"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The role the owner wants these modules hidden from (roles.codigo). Its real code is not in the repo (the role was
# made by hand), so the exception also goes by user: every user with `tplink.solo` (the TP-only lock, granted per
# user or by role) gets a per-user denial of the seven modules, whatever role they sit in (`_DENEGAR_USUARIOS_TP`).
TPLINK_ROLES = ("TPLINK",)
ML_ADS = "ml_ads.ver"
GANANCIA = "ml_metricas.ver_ganancia"

PERMISOS = [
    ("pendientes.ver", "Ver Mis pendientes", "Abrir Mis pendientes (Inicio)", "reportes", 42),
    ("calendario.ver", "Ver el calendario", "Abrir el Calendario y ver su ícono en la barra de arriba", "odoo", 1),
    (
        "cumpleanos.ver",
        "Ver cumpleaños",
        "Abrir Cumpleaños y ver el globo de cumpleaños de la barra de arriba",
        "rrhh",
        1,
    ),
    ("ml_ads.ver", "Ver ML Ads", "Abrir ML Ads (además pide Ver ganancia de Métricas ML)", "ventas_ml", 66),
    ("novedades.ver", "Ver novedades", "Abrir Novedades", "configuracion", 90),
    ("ayuda.ver", "Ver la ayuda", "Abrir la Ayuda", "configuracion", 91),
    (
        "notificaciones.ver",
        "Ver mis notificaciones",
        "La campana, los avisos y lo que muestra Notificaciones",
        "reportes",
        43,
    ),
]
PARA_TODOS = [codigo for codigo, *_ in PERMISOS if codigo != ML_ADS]

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, :nombre, :descripcion, :categoria, :orden, false, NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

_GRANT_TODOS_LOS_ROLES = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE p.codigo = :codigo AND r.codigo NOT IN :tplink
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

_GRANT_ROLES_CON_GANANCIA = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT rp.rol_id, nuevo.id
    FROM roles_permisos_base rp
    JOIN permisos ganancia ON ganancia.id = rp.permiso_id AND ganancia.codigo = :ganancia
    JOIN roles r ON r.id = rp.rol_id
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo AND r.codigo NOT IN :tplink
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

_GRANT_USUARIOS_CON_GANANCIA = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT o.usuario_id, nuevo.id, true, 'Permiso propio de ML Ads (antes venía con ver_ganancia)', NOW()
    FROM usuarios_permisos_override o
    JOIN permisos ganancia ON ganancia.id = o.permiso_id AND ganancia.codigo = :ganancia
    JOIN usuarios u ON u.id = o.usuario_id
    LEFT JOIN roles r ON r.id = u.rol_id
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = :codigo AND o.concedido = true AND (r.codigo IS NULL OR r.codigo NOT IN :tplink)
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

_GRANT_ROL_TPLINK = sa.text("""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, p.id FROM roles r CROSS JOIN permisos p
    WHERE p.codigo = 'ml_metricas.ver' AND r.codigo IN :tplink
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

_QUITAR_DASHBOARD_ML_TPLINK = sa.text("""
    DELETE FROM roles_permisos_base
    WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = 'ventas_ml.ver_dashboard')
      AND rol_id IN (SELECT id FROM roles WHERE codigo IN :tplink)
""").bindparams(sa.bindparam("tplink", expanding=True))

_DENEGAR_USUARIOS_TP = sa.text("""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT u.id, nuevo.id, false, 'Acceso solo TP-Link: sin este módulo (pedido del dueño, 21/12)', NOW()
    FROM usuarios u
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo IN :modulos
      AND (
        EXISTS (
            SELECT 1 FROM usuarios_permisos_override o JOIN permisos s ON s.id = o.permiso_id
            WHERE o.usuario_id = u.id AND s.codigo = 'tplink.solo' AND o.concedido
        )
        OR (
            EXISTS (
                SELECT 1 FROM roles_permisos_base rp JOIN permisos s ON s.id = rp.permiso_id
                WHERE rp.rol_id = u.rol_id AND s.codigo = 'tplink.solo'
            )
            AND NOT EXISTS (
                SELECT 1 FROM usuarios_permisos_override o JOIN permisos s ON s.id = o.permiso_id
                WHERE o.usuario_id = u.id AND s.codigo = 'tplink.solo' AND NOT o.concedido
            )
        )
      )
    ON CONFLICT (usuario_id, permiso_id) DO UPDATE SET concedido = false, motivo = EXCLUDED.motivo
""").bindparams(sa.bindparam("modulos", expanding=True))

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    for codigo, nombre, descripcion, categoria, orden in PERMISOS:
        conn.execute(
            _INSERT_PERMISO,
            {"codigo": codigo, "nombre": nombre, "descripcion": descripcion, "categoria": categoria, "orden": orden},
        )
    for codigo in PARA_TODOS:
        conn.execute(_GRANT_TODOS_LOS_ROLES, {"codigo": codigo, "tplink": list(TPLINK_ROLES)})
    conn.execute(_GRANT_ROLES_CON_GANANCIA, {"codigo": ML_ADS, "ganancia": GANANCIA, "tplink": list(TPLINK_ROLES)})
    conn.execute(_GRANT_ROL_TPLINK, {"tplink": list(TPLINK_ROLES)})
    conn.execute(_QUITAR_DASHBOARD_ML_TPLINK, {"tplink": list(TPLINK_ROLES)})
    conn.execute(_GRANT_USUARIOS_CON_GANANCIA, {"codigo": ML_ADS, "ganancia": GANANCIA, "tplink": list(TPLINK_ROLES)})
    conn.execute(_DENEGAR_USUARIOS_TP, {"modulos": [codigo for codigo, *_ in PERMISOS]})


def downgrade() -> None:
    conn = op.get_bind()
    for codigo, *_ in PERMISOS:
        for statement in _DELETES:
            conn.execute(sa.text(statement), {"codigo": codigo})
