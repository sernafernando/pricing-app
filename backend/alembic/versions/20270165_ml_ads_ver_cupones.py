"""Own permission for ML Ads > Cupones, granted to the TP-Link role and to everyone who sees the tab today

Revision ID: 20270165_ml_ads_ver_cupones
Revises: 20270164_ml_coupon_campaigns_tienda
Create Date: 2026-12-21

Owner 21/12: "tp-link no carga nada". The coupon reads asked for `ml_ads.ver` + `ml_metricas.ver_ganancia`, which the
TP-Link role does not have (and must not: the rest of ML Ads and the profit view stay closed to it). Seeds
`ml_ads.ver_cupones`, the coupon reads' only gate from now on, and grants it so that nobody loses the tab on deploy:
- to every role that has both `ml_ads.ver` and `ml_metricas.ver_ganancia` in its base permissions;
- per user, to every user outside those roles who reaches both through a per-user grant (and is not denied either);
- to the TP-Link role (`roles.codigo` TPLINK).
A user of a role that gets it but who does not see the tab today (denied `ml_ads.ver` or `ml_metricas.ver_ganancia` per
user) gets a per-user denial of it, so the role grant opens nothing new for them.
SUPERADMIN has it implicitly.

Data only and re-runnable; it only adds rows (grants, and the denials above). The downgrade drops the permission with every grant.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20270165_ml_ads_ver_cupones"
down_revision: Union[str, None] = "20270164_ml_coupon_campaigns_tienda"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TPLINK_ROLES = ("TPLINK",)
CUPONES = "ml_ads.ver_cupones"
ML_ADS = "ml_ads.ver"
GANANCIA = "ml_metricas.ver_ganancia"

_INSERT_PERMISO = sa.text("""
    INSERT INTO permisos (codigo, nombre, descripcion, categoria, orden, es_critico, created_at)
    VALUES (:codigo, 'Ver cupones de ML Ads',
            'Abrir ML Ads > Cupones (solo esa pestaña; un acceso solo TP-Link ve su tienda)', 'ventas_ml', 67, false,
            NOW())
    ON CONFLICT (codigo) DO NOTHING
""")

# Whether role `rol` has permission `codigo` in its base permissions.
_ROL_TIENE = """EXISTS (
    SELECT 1 FROM roles_permisos_base x JOIN permisos y ON y.id = x.permiso_id
    WHERE x.rol_id = {rol} AND y.codigo = '{codigo}')"""


def _efectivo(codigo: str) -> str:
    """Whether user `u` has `codigo`: a per-user grant, or its role's base permission without a per-user denial."""
    return f"""(
        EXISTS (
            SELECT 1 FROM usuarios_permisos_override o JOIN permisos p ON p.id = o.permiso_id
            WHERE o.usuario_id = u.id AND p.codigo = '{codigo}' AND o.concedido
        )
        OR (
            {_ROL_TIENE.format(rol="u.rol_id", codigo=codigo)}
            AND NOT EXISTS (
                SELECT 1 FROM usuarios_permisos_override o JOIN permisos p ON p.id = o.permiso_id
                WHERE o.usuario_id = u.id AND p.codigo = '{codigo}' AND NOT o.concedido
            )
        )
    )"""


_GRANT_ROLES = sa.text(f"""
    INSERT INTO roles_permisos_base (rol_id, permiso_id)
    SELECT r.id, nuevo.id FROM roles r CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = '{CUPONES}'
      AND (
        r.codigo IN :tplink
        OR ({_ROL_TIENE.format(rol="r.id", codigo=ML_ADS)} AND {_ROL_TIENE.format(rol="r.id", codigo=GANANCIA)})
      )
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

# Users who see the tab today without their role granting both (else the role grant above already covers them).
_GRANT_USUARIOS = sa.text(f"""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT u.id, nuevo.id, true, 'Permiso propio de ML Ads > Cupones (antes venía con ML Ads y ver_ganancia)', NOW()
    FROM usuarios u CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = '{CUPONES}'
      AND {_efectivo(ML_ADS)}
      AND {_efectivo(GANANCIA)}
      AND NOT ({_ROL_TIENE.format(rol="u.rol_id", codigo=ML_ADS)} AND {_ROL_TIENE.format(rol="u.rol_id", codigo=GANANCIA)})
    ON CONFLICT DO NOTHING
""")

# Users the role grant would open the tab to although they do not see it today (a per-user denial of either one).
_DENEGAR_USUARIOS = sa.text(f"""
    INSERT INTO usuarios_permisos_override (usuario_id, permiso_id, concedido, motivo, created_at)
    SELECT u.id, nuevo.id, false, 'Sin ML Ads > Cupones: no lo veía antes del permiso propio', NOW()
    FROM usuarios u
    JOIN roles r ON r.id = u.rol_id
    CROSS JOIN permisos nuevo
    WHERE nuevo.codigo = '{CUPONES}'
      AND r.codigo NOT IN :tplink
      AND {_ROL_TIENE.format(rol="u.rol_id", codigo=CUPONES)}
      AND NOT ({_efectivo(ML_ADS)} AND {_efectivo(GANANCIA)})
    ON CONFLICT DO NOTHING
""").bindparams(sa.bindparam("tplink", expanding=True))

_DELETES = [
    "DELETE FROM roles_permisos_base WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM usuarios_permisos_override WHERE permiso_id IN (SELECT id FROM permisos WHERE codigo = :codigo)",
    "DELETE FROM permisos WHERE codigo = :codigo",
]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(_INSERT_PERMISO, {"codigo": CUPONES})
    conn.execute(_GRANT_ROLES, {"tplink": list(TPLINK_ROLES)})
    conn.execute(_GRANT_USUARIOS)
    conn.execute(_DENEGAR_USUARIOS, {"tplink": list(TPLINK_ROLES)})


def downgrade() -> None:
    conn = op.get_bind()
    for statement in _DELETES:
        conn.execute(sa.text(statement), {"codigo": CUPONES})
