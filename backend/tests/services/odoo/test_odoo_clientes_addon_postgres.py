"""The SQL of `pricing_bridge_links` for the load of customers, on a real Postgres: which contacts are in use, and that
a search over Odoo's five columns reads the text indexes and not the whole table."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg2
import pytest
from sqlalchemy.engine import make_url

from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable
from tests.services.odoo.test_odoo_clientes_addon import customers

pytestmark = pytest.mark.postgres


@pytest.fixture()
def cr() -> Iterator:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    url, schema = make_url(POSTGRES_TEST_URL), f"contacts_{uuid.uuid4().hex[:8]}"
    conn = psycopg2.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        dbname=url.database,
        options=f"-csearch_path={schema},public -clock_timeout=5000",
    )
    try:
        with conn.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA {schema}")
            cursor.execute(
                "CREATE TABLE res_partner (id int PRIMARY KEY, pricing_cust_id int,"
                " parent_id int REFERENCES res_partner, commercial_partner_id int REFERENCES res_partner,"
                " complete_name varchar, email varchar, ref varchar, vat varchar, company_registry varchar)"
            )
            yield cursor
    finally:
        conn.rollback()  # the schema goes with it
        conn.close()


def test_a_contact_anything_points_to_is_in_use(cr) -> None:
    cr.execute('CREATE TABLE "order" (id int, "to" int REFERENCES res_partner)')
    cr.execute("CREATE TABLE mail_message (model varchar, res_id int)")
    cr.execute("CREATE TABLE project_task (id int, pricing_cust_id int)")
    cr.execute(
        "INSERT INTO res_partner (id, pricing_cust_id, parent_id, commercial_partner_id)"
        " VALUES (1, 11, NULL, 1), (2, 12, NULL, 2), (3, 13, NULL, 3), (4, 14, NULL, 4), (5, 15, NULL, 5), (6, NULL, 2, 2),"
        " (7, 17, NULL, 7), (8, 18, NULL, 8)"
    )
    cr.execute('INSERT INTO "order" VALUES (1, 3), (2, NULL)')
    cr.execute("INSERT INTO mail_message VALUES ('res.partner', 4), ('project.task', 1)")
    cr.execute("INSERT INTO project_task VALUES (1, 15), (2, NULL)")
    for table, contact_id in (("mail_activity", 7), ("ir_attachment", 8)):
        cr.execute(f"CREATE TABLE {table} (res_model varchar, res_id int)")
        cr.execute(
            f"INSERT INTO {table} VALUES ('res.partner', {contact_id}), ('project.task', 1), ('res.partner', NULL)"
        )
    # 1: only itself. 2: has a contact under it. 3: an order. 4: a message. 5: a task linked by Pricing's number.
    # 7: an activity to do. 8: a file.
    assert customers.in_use(cr, [1, 2, 3, 4, 5, 7, 8]) == {2, 3, 4, 5, 7, 8}
    assert customers.in_use(cr, [1]) == set()
    assert customers.in_use(cr, []) == set()


def test_searching_a_contact_uses_the_text_indexes(cr) -> None:
    cr.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")
    if not cr.fetchone():
        pytest.skip("pg_trgm is not available in this server")
    cr.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    cr.execute(
        "INSERT INTO res_partner (id, complete_name, email, ref, vat, company_registry)"
        " SELECT n, 'Demo ' || md5(n::text), md5(n::text) || '@example.com', n::text, (20000000000 + n)::text, NULL"
        " FROM generate_series(1, 20000) n"
    )
    for query in customers.text_indexes() * 2:  # an upgrade runs them again
        cr.execute(query)
    cr.execute("ANALYZE res_partner")
    where = " OR ".join(f"{column} ILIKE '%%demo abc%%'" for column in customers.SEARCHED)
    cr.execute(f"EXPLAIN SELECT id FROM res_partner WHERE {where}".replace("%%", "%"))
    plan = "\n".join(row[0] for row in cr.fetchall())
    assert "Seq Scan" not in plan, plan
    assert all(f"res_partner_pricing_{column}_trgm" in plan for column in customers.SEARCHED), plan
