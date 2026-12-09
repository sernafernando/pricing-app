"""The hand-off migration's place in the orchestrator's chain (0109 -> 0115 familiares -> 0110 odoo_usuarios -> 0111
crm_actividad_diaria -> 0112 whatsapp_derivaciones): it follows the CRM daily activity, never the familiar numbers,
which Odoo's users migration already follows (two migrations on one parent = two alembic heads)."""

import importlib.util
from pathlib import Path

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270112_whatsapp_derivaciones.py"


def test_the_hand_off_migration_follows_the_crm_daily_activity() -> None:
    spec = importlib.util.spec_from_file_location("m20270112", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "20270112_whatsapp_derivaciones"
    assert module.down_revision == "20270111_crm_actividad_diaria"
