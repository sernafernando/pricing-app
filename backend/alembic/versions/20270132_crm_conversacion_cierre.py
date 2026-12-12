"""CRM: "Contactado por mail" closes an unanswered chat, like "Listo (no requiere respuesta)" (`no_correspondia`).

Owner (2026-12-11): both marks take a chat out of "sin responder" in Mi día, Actividad del equipo and the WhatsApp
inbox. Only the two CHECK constraints of `crm_clasificaciones` change (one more allowed `tipo`, WhatsApp only); no data
is rewritten. The downgrade deletes the `contactado_mail` marks first (the old constraint refuses them).

Revision ID: 20270132_crm_conversacion_cierre
Revises: 20270131_odoo_avisos
"""

from typing import Sequence, Union

from alembic import op

revision: str = "20270132_crm_conversacion_cierre"
down_revision: Union[str, None] = "20270131_odoo_avisos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CLASES = ("contacto_efectivo", "prospecto_nuevo", "cotizacion", "seguimiento", "incidente")
TABLA = "crm_clasificaciones"


def _en(valores) -> str:
    return ", ".join(repr(v) for v in valores)


def upgrade() -> None:
    op.drop_constraint("ck_crm_clasificaciones_tipo", TABLA, type_="check")
    op.create_check_constraint(
        "ck_crm_clasificaciones_tipo", TABLA, f"tipo IN ({_en(CLASES + ('no_correspondia', 'contactado_mail'))})"
    )
    op.drop_constraint("ck_crm_clasificaciones_no_correspondia_whatsapp", TABLA, type_="check")
    op.create_check_constraint(
        "ck_crm_clasificaciones_cierre_whatsapp",
        TABLA,
        "tipo NOT IN ('no_correspondia', 'contactado_mail') OR origen = 'whatsapp'",
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {TABLA} WHERE tipo = 'contactado_mail'")
    op.drop_constraint("ck_crm_clasificaciones_cierre_whatsapp", TABLA, type_="check")
    op.create_check_constraint(
        "ck_crm_clasificaciones_no_correspondia_whatsapp", TABLA, "tipo <> 'no_correspondia' OR origen = 'whatsapp'"
    )
    op.drop_constraint("ck_crm_clasificaciones_tipo", TABLA, type_="check")
    op.create_check_constraint("ck_crm_clasificaciones_tipo", TABLA, f"tipo IN ({_en(CLASES + ('no_correspondia',))})")
