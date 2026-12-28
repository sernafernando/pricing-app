"""Migration `20270204_trial_products` on a real Postgres: the eleven products add up, the permission is only ADMIN's,
and out again."""

from __future__ import annotations

import pytest
from sqlalchemy import exc, text

from app.models.trial_product import FIRST_TRIAL_ITEM
from app.services.odoo.productos import es_gtin
from tests.migrations import test_migration_20270187_mail_templates_postgres as base
from tests.migrations.test_migration_20270187_mail_templates_postgres import engine  # noqa: F401 - the fixture

SERIALS = """
SELECT p.code, p.units, count(s.id) FILTER (WHERE NOT s.sold), count(s.id) FILTER (WHERE s.sold)
FROM trial_products p LEFT JOIN product_serials s USING (item_id) WHERE p.needs_serial GROUP BY 1, 2 ORDER BY 1
"""
# A PC costs and is sold for what its parts are.
PCS = """
SELECT pc.code, count(*), sum(x.quantity) FILTER (WHERE p.needs_serial),
       pc.cost = sum(x.quantity * p.cost), pc.price = sum(x.quantity * p.price)
FROM trial_products pc JOIN trial_product_parts x ON x.item_id = pc.item_id
JOIN trial_products p ON p.item_id = x.part_item_id GROUP BY pc.item_id ORDER BY 1
"""


@pytest.mark.postgres
def test_upgrade_and_downgrade(engine, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(base, "_REVISION", "20270204_trial_products")
    base._step(engine, "upgrade")
    with engine.begin() as conn:
        products = conn.execute(text("SELECT item_id, code, ean, units FROM trial_products ORDER BY item_id")).all()
        assert [p.item_id for p in products] == list(range(FIRST_TRIAL_ITEM, FIRST_TRIAL_ITEM + 11))
        assert all(p.code.startswith("PRUEBA-") and es_gtin(p.ean) for p in products)
        assert [p.code for p in products if p.units is None] == [
            "PRUEBA-ILIMITADO",
            "PRUEBA-PC-A",
            "PRUEBA-PC-B",
            "PRUEBA-PC-C-WP",
        ]
        assert [tuple(r) for r in conn.execute(text(SERIALS))] == [
            ("PRUEBA-DISCO-480", 10, 10, 0),
            ("PRUEBA-DISCO-960", 10, 10, 0),
            ("PRUEBA-MEMORIA", 20, 20, 0),
            ("PRUEBA-MOTHER", 10, 10, 0),
            ("PRUEBA-SERIE", 10, 9, 1),  # one unit has no serial yet
        ]
        assert [tuple(r) for r in conn.execute(text(PCS))] == [
            ("PRUEBA-PC-A", 4, 3, True, True),
            ("PRUEBA-PC-B", 4, 4, True, True),
            ("PRUEBA-PC-C-WP", 4, 4, True, True),
        ]
        assert conn.execute(text("SELECT codigo, categoria FROM permisos")).all() == [
            ("ventas_fuera.use_trial_products", "ventas_fuera")
        ]
        granted = "SELECT r.codigo FROM roles_permisos_base rp JOIN roles r ON r.id = rp.rol_id"
        assert conn.execute(text(granted)).scalars().all() == ["ADMIN"]
    for wrong in (
        "INSERT INTO product_serials (item_id, serial) VALUES (1, 'prueba-serie-0001')",  # in another product too
        "INSERT INTO product_serials (item_id, serial) VALUES (1, ' X')",
        "UPDATE trial_products SET item_id = 100 WHERE code = 'PRUEBA-SERIE'",
    ):
        with pytest.raises(exc.IntegrityError), engine.begin() as conn:
            conn.execute(text(wrong))
    base._step(engine, "downgrade")
    with engine.connect() as conn:
        for table in ("trial_products", "trial_product_parts", "product_serials"):
            assert conn.execute(text(f"SELECT to_regclass('{table}')")).scalar() is None
        for table in ("permisos", "roles_permisos_base"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
