"""whatsapp_envios is looked up by waha_id and mensaje_id (enviado_por, the reconcile and the webhook): both are
indexed, in the model and in the migration alike."""

import importlib.util
from pathlib import Path

from app.models.whatsapp import WhatsappEnvio

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270108_whatsapp_envios.py"
INDEXES = {"ix_whatsapp_envios_waha_id": ["waha_id"], "ix_whatsapp_envios_mensaje_id": ["mensaje_id"]}


def test_the_model_declares_the_lookup_indexes() -> None:
    declared = {ix.name: [c.name for c in ix.columns] for ix in WhatsappEnvio.__table__.indexes}
    for name, columns in INDEXES.items():
        assert declared.get(name) == columns


def test_the_migration_creates_and_drops_the_same_indexes(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("m20270108", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    created, dropped = {}, set()

    class Op:
        def create_table(self, *args, **kwargs):
            pass

        def drop_table(self, *args, **kwargs):
            pass

        def create_index(self, name, table, columns, **kwargs):
            created[name] = list(columns)

        def drop_index(self, name, **kwargs):
            dropped.add(name)

    monkeypatch.setattr(module, "op", Op())
    module.upgrade()
    module.downgrade()
    for name, columns in INDEXES.items():
        assert created.get(name) == columns
        assert name in dropped
