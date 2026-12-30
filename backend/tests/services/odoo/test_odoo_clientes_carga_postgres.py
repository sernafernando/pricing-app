"""Every customer -> Odoo on Postgres, with the addon's own rules over an in-memory Odoo. `odoo_clientes` comes from its
migrations. Every customer is invented."""

from __future__ import annotations

from array import array
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.cliente_condicion_iva import ClienteCondicionIva
from app.models.cliente_contacto import ClienteContacto
from app.models.configuracion import Configuracion
from app.models.odoo_cliente import ODOO_CREADO, AltaClienteEnCurso, OdooCliente
from app.models.odoo_customer_edit import OdooCustomerEdit
from app.models.partner_tax_status import PartnerTaxConfig
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.scripts import odoo_clientes_carga as script
from app.services.odoo import clientes_carga as load
from app.services.odoo import customer_edits
from app.services.odoo.clientes_carga import Step
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, OdooNoResponde, OdooPermiso
from app.workers.context import WorkerContext
from app.workers.handlers.odoo_clientes_carga import handler
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema
from tests.services.odoo.test_odoo_clientes_addon import Odoo as Contacts
from tests.services.odoo.test_odoo_clientes_addon import customers as addon

pytestmark = pytest.mark.postgres

_VERSIONS = Path(__file__).resolve().parents[3] / "alembic" / "versions"
_LAST = _VERSIONS / "20270193_odoo_clientes_all_customers.py"
SHOP, COMPANY, PERSON, EMPTY, OFF, OWN = 5, 1, 2, 3, 4, 9
CUIT, OTHER_CUIT, OWN_CUIT = "30000000007", "30000000015", "30000000023"


class FakeOdoo(Contacts):
    """The operator's Odoo: the addon's `load` and undo over contacts in memory."""

    def __init__(self) -> None:
        super().__init__()
        self.fail: list[Exception | None] = []
        self.lose_answer = False
        self.addon = True
        self.used: set[int] = set()
        self.signs_in: set[int] = set()
        self.batches: list[int] = []

    def add(self, **values: Any) -> int:
        """A contact that was in Odoo before the load, with every field there."""
        fields = ("vat", "email", "phone", "street", "city", "zip", "ref", "pricing_block", "pricing_cust_id")
        fiscal = ("l10n_latam_identification_type_id", "l10n_ar_afip_responsibility_type_id")
        return self.create([dict.fromkeys((*fields, *fiscal), False) | values])[0]

    def execute_kw(self, _identity, model: str, method: str, args=(), kwargs=None, timeout=None) -> Any:
        return getattr(self, f"_{model.replace('.', '_')}_{method}")(*args)

    def _res_partner_fields_get(self, _names) -> dict:
        return {"name": {}, **({"pricing_load_created": {}} if self.addon else {})}

    def _l10n_latam_identification_type_search_read(self, domain) -> list[dict]:
        return [{"id": int(code), "l10n_ar_afip_code": code} for code in domain[0][2]]

    def _l10n_ar_afip_responsibility_type_search_read(self, domain) -> list[dict]:
        return [{"id": 200 + int(code), "code": code} for code in domain[0][2]]

    def _res_partner_search_read(self, domain) -> list[dict]:
        if domain[0][0] == "vat":
            return [c for c in self.contacts.values() if c["vat"] and not c.get("pricing_cust_id")]
        return list(self.read(domain[0][2]).values())

    def _res_partner_pricing_load_customers(self, batch) -> list[dict]:
        if self.fail and (error := self.fail.pop(0)):
            raise error
        addon.check(batch, [name for name in batch[0]])
        self.batches.append(len(batch))
        answers = self.load(*batch)
        if self.lose_answer:
            self.lose_answer = False
            raise OdooNoResponde("res.partner.pricing_load_customers", "connection error (ReadTimeout)")
        return answers

    def _res_partner_pricing_unload_customers(self, pairs) -> list[dict]:
        results = []
        for number, contact_id in pairs:
            contact = self.contacts.get(contact_id)
            result = "missing"
            if contact and contact["pricing_cust_id"] == number:
                result = "archived" if contact_id in self.used else "deleted"
                if result == "deleted":
                    del self.contacts[contact_id]
                else:
                    contact["active"] = contact_id in self.signs_in
                    result = "kept" if contact["active"] else result
            results.append({"pricing_cust_id": number, "result": result})
        return results


def _customer(cust_id: int, document: str | None, fc_id: int | None, **data: Any) -> TBCustomer:
    data = {"cust_name": f"Cliente Demo {cust_id}", "tnt_id": 1, "cust_inactive": False, **data}
    return TBCustomer(comp_id=1, cust_id=cust_id, cust_taxnumber=document, fc_id=fc_id, **data)


@pytest.fixture()
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def build(eng) -> None:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id int PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE ventas_pedidos (id serial, pricing_cust_id int)"))
            conn.execute(text("CREATE TABLE ventas_fuera_operaciones (tipo text, cliente_codigo text, cliente text)"))
            conn.execute(text("CREATE TABLE ventas_fuera_ml_metricas (signo int, cust_id int, cliente text)"))
            for model in (
                Configuracion,
                TBCustomer,
                TBFiscalClass,
                PartnerTaxConfig,
                ClienteCondicionIva,
                ClienteContacto,
                AltaClienteEnCurso,
            ):
                model.__table__.create(bind=conn)
        run_migration(eng, "upgrade", _VERSIONS / "20270141_odoo_clientes.py")
        for _ in range(2):  # it can be run again
            run_migration(eng, "upgrade", _LAST)
        for way in ("upgrade", "downgrade", "upgrade"):
            run_migration(eng, way, _VERSIONS / "20270225_odoo_customer_edits.py")

    with throwaway_schema(build) as eng:
        factory = sessionmaker(bind=eng)

        @contextmanager
        def open_session() -> Iterator[Session]:
            with factory() as db, db.begin():
                yield db

        for module in ("app.services.odoo.clientes_carga", "app.workers.handlers.odoo_clientes_carga"):
            monkeypatch.setattr(f"{module}.get_background_db", open_session)
        monkeypatch.setattr(script, "get_background_db", open_session)
        monkeypatch.setattr(load, "PAUSE", 0)
        monkeypatch.setattr(load.settings, "AFIP_CUIT", OWN_CUIT)
        with open_session() as db:
            db.add_all([TBFiscalClass(fc_id=1, fc_desc="IVA Responsable Inscripto")])
            db.add_all([TBFiscalClass(fc_id=5, fc_desc="Consumidor Final")])
            db.add_all(
                [
                    _customer(COMPANY, "30-00000000-7", 1, cust_email="demo@example.com"),
                    _customer(PERSON, "12.345.678", 5, tnt_id=5, cust_phone1="11 0000-0000"),
                    _customer(EMPTY, "00000000", 5),
                    _customer(OFF, "23.456.789", 1, tnt_id=5, cust_inactive=True),
                    _customer(SHOP, "34.567.890", 5, tnt_id=5),
                    _customer(OWN, OWN_CUIT, 1),
                    TBCustomer(comp_id=2, cust_id=77, cust_name="Otra empresa"),
                ]
            )
            db.execute(text("INSERT INTO ventas_fuera_operaciones VALUES ('Fc', '5', 'X'), ('Nc', '2', 'X')"))
        yield open_session


@pytest.fixture()
def odoo(monkeypatch: pytest.MonkeyPatch) -> FakeOdoo:
    fake = FakeOdoo()
    monkeypatch.setattr(load, "cliente", lambda: fake)
    monkeypatch.setattr(load, "identidad_sistema", lambda: None)
    return fake


def _row(opened, cust_id: int) -> OdooCliente:
    with opened() as db:
        row = db.get(OdooCliente, cust_id)
        db.expunge(row)
        return row


def _rows(opened) -> int:
    with opened() as db:
        return db.query(OdooCliente).count()


def _edit(opened, cust_id: int, **data: Any) -> None:
    with opened() as db:
        db.query(TBCustomer).filter_by(comp_id=1, cust_id=cust_id).update(data)


def test_without_apply_nothing_is_written(opened, odoo) -> None:
    summary = load.run()
    assert (summary.customers, summary.to_create, summary.to_update, summary.inactive) == (5, 5, 0, 1)
    assert summary.blocked == {EMPTY: "no_document", OFF: "needs_cuit"}
    assert summary.counts()["by_step"] == {"por_fuera": 1, "eleven_digits": 1, "rest": 3}
    assert not odoo.contacts and _rows(opened) == 0
    with opened() as db:
        assert not load.is_on(db)


def test_only_data_does_not_need_odoo(opened, monkeypatch) -> None:
    monkeypatch.setattr(load, "cliente", lambda: pytest.fail("Odoo was called"))
    assert load.run(only_data=True).counts()["blocked"] == {"no_document": 1, "needs_cuit": 1}
    with pytest.raises(ValueError):
        load.run(only_data=True, apply=True)


def test_everybody_goes_and_again_nothing_does(opened, odoo) -> None:
    summary = load.run(apply=True)
    assert (summary.created, summary.updated, summary.pending, summary.refused) == (5, 0, 0, {})
    contacts = odoo.read([COMPANY, PERSON, EMPTY, OFF, SHOP, OWN])
    assert sorted(contacts) == [COMPANY, PERSON, EMPTY, OFF, SHOP]  # our own company is not a customer
    assert min(contacts, key=lambda n: contacts[n]["id"]) == SHOP  # who bought por fuera goes first
    assert (contacts[COMPANY]["vat"], contacts[COMPANY]["pricing_block"]) == (CUIT, False)
    assert (contacts[EMPTY]["vat"], contacts[EMPTY]["pricing_block"]) == (False, "no_document")
    assert contacts[OFF]["active"] is False
    row = _row(opened, EMPTY)
    assert (row.documento, row.documento_tipo, row.block_reason, row.odoo_estado) == (
        None,
        None,
        "no_document",
        ODOO_CREADO,
    )
    row = _row(opened, COMPANY)
    assert (row.gbp_cust_id, row.documento, row.documento_tipo, row.origen) == (COMPANY, CUIT, "CUIT", "backfill")
    assert (row.odoo_partner_id, row.created_by_load) == (contacts[COMPANY]["id"], True)
    with opened() as db:
        assert load.is_on(db)
    odoo.batches = []
    summary = load.run(apply=True)
    assert (summary.unchanged, summary.to_create, summary.to_update, odoo.batches) == (5, 0, 0, [])


def test_a_change_goes_by_itself_whoever_made_it(opened, odoo) -> None:
    load.run(apply=True)
    _edit(opened, COMPANY, cust_name="Nombre Nuevo")
    _edit(opened, EMPTY, cust_taxnumber="45.678.901", tnt_id=5)  # corrected: no longer blocked
    _edit(opened, OFF, cust_inactive=False)
    with opened() as db:
        db.add(
            ClienteContacto(cust_id=PERSON, tipo="email", valor="a@example.com", valor_normalizado="a", fuente="manual")
        )
        # ARCA corrected it, and GBP still has what it had then.
        db.add(
            ClienteCondicionIva(
                cust_id=SHOP, condicion_fiscal="Responsable Monotributo", condicion_origen="Consumidor Final"
            )
        )
    summary = load.run(apply=True)
    assert (summary.to_update, summary.updated, summary.created) == (5, 5, 0)
    contacts = odoo.read([1, 2, 3, 4, 5])
    assert contacts[COMPANY]["name"] == "Nombre Nuevo" == _row(opened, COMPANY).nombre
    assert (contacts[EMPTY]["vat"], contacts[EMPTY]["pricing_block"]) == ("45678901", False)
    assert contacts[OFF]["active"] is True
    assert contacts[PERSON]["email"] == "a@example.com"
    assert contacts[SHOP]["pricing_block"] == "needs_cuit"  # Monotributo with a DNI
    # GBP changed it afterwards: the newer one enters, although our record has the older.
    _edit(opened, SHOP, fc_id=1)
    load.run(apply=True)
    assert _row(opened, SHOP).condicion_fiscal == "IVA Responsable Inscripto"
    assert load.run(apply=True).unchanged == 5


def test_a_customer_created_from_pricing_is_brought_up_to_date_and_keeps_its_document(opened, odoo) -> None:
    contact = odoo.add(pricing_cust_id=PERSON, name="Viejo")
    with opened() as db:
        db.add(
            OdooCliente.desde_gbp(
                PERSON,
                nombre="Viejo",
                documento_tipo="DNI",
                documento="12345678",
                origen="alta",
                odoo_estado=ODOO_CREADO,
                odoo_partner_id=contact,
            )  # fmt: skip
        )
    _edit(opened, PERSON, cust_taxnumber="1")
    summary = load.run(apply=True)
    assert (summary.to_create, summary.to_update, summary.created, summary.updated) == (4, 1, 4, 1)
    row = _row(opened, PERSON)
    assert (row.nombre, row.documento, row.origen) == ("Cliente Demo 2", "12345678", "alta")
    assert (row.odoo_partner_id, row.created_by_load) == (contact, False)


def test_a_dni_created_here_that_gbp_stored_as_ri_can_be_invoiced(opened, odoo) -> None:
    """GBP stores it as Responsable Inscripto by itself; `cliente_condicion_iva` keeps our Consumidor Final over it."""
    contact = odoo.add(pricing_cust_id=PERSON, name="Demo")
    with opened() as db:
        db.add(
            OdooCliente.desde_gbp(
                PERSON,
                nombre="Demo",
                documento_tipo="DNI",
                documento="12345678",
                origen="alta",
                condicion_fiscal="Consumidor Final",
                odoo_estado=ODOO_CREADO,
                odoo_partner_id=contact,
            )  # fmt: skip
        )
    _edit(opened, PERSON, fc_id=1)
    # GBP was read and the correction is not there yet: what we sent has to stay, the correction is made from it.
    load.run(apply=True)
    assert odoo.contacts[contact]["pricing_block"] == "needs_cuit"
    assert _row(opened, PERSON).condicion_fiscal == "Consumidor Final"
    with opened() as db:
        db.add(
            ClienteCondicionIva(
                cust_id=PERSON, condicion_fiscal="Consumidor Final", condicion_origen="IVA Responsable Inscripto"
            )
        )
    assert load.run(apply=True).updated == 1
    assert odoo.contacts[contact]["pricing_block"] is False
    assert odoo.contacts[contact]["l10n_ar_afip_responsibility_type_id"] == 205
    # Somebody changes it in GBP afterwards: that one enters.
    with opened() as db:
        db.add(TBFiscalClass(fc_id=7, fc_desc="Responsable Monotributo"))
    _edit(opened, PERSON, fc_id=7)
    load.run(apply=True)
    assert odoo.contacts[contact]["pricing_block"] == "needs_cuit"


def test_steps_and_limit(opened, odoo) -> None:
    summary = load.run(apply=True, step=Step.REST, limit=2)
    assert (summary.customers, summary.created, summary.pending) == (3, 2, 1)
    assert sorted(c["pricing_cust_id"] for c in odoo.contacts.values()) == [PERSON, EMPTY]
    assert load.run(apply=True, step=Step.REST).created == 1
    with opened() as db:
        assert not load.is_on(db)  # only a whole load turns the worker on


def test_it_stops_at_the_first_failure_and_goes_on_where_it_was(opened, odoo, monkeypatch) -> None:
    monkeypatch.setattr(load, "BATCH", 2)
    odoo.fail = [None, OdooNoResponde("res.partner.pricing_load_customers", "connection error (ReadTimeout)")]
    with pytest.raises(load.Interrupted) as error:
        load.run(apply=True)
    assert (error.value.summary.created, error.value.summary.pending, _rows(opened)) == (2, 3, 2)
    odoo.lose_answer = True  # it is made, and the answer never arrives
    with pytest.raises(load.Interrupted):
        load.run(apply=True)
    assert (len(odoo.contacts), _rows(opened)) == (4, 2)
    summary = load.run(apply=True)
    assert (summary.created, summary.updated, len(odoo.contacts), _rows(opened)) == (1, 2, 5, 5)
    with opened() as db:  # the two whose answer was lost were made by the load too: undoing it takes them out
        assert [(linked, made) for _, linked, made in load.load_runs(db)] == [(2, 2), (3, 3)]


def test_out_of_time_it_sends_nothing_or_only_whole_batches(opened, odoo, monkeypatch) -> None:
    summary = load.run(apply=True, keep_going=lambda: False)
    assert (summary.unfinished, summary.created, odoo.batches) == (True, 0, [])
    with opened() as db:
        assert not load.is_on(db)
    monkeypatch.setattr(load, "BATCH", 2)
    turns = iter([True] * 3 + [True, False])  # comparing the three steps, one batch, and no more
    summary = load.run(apply=True, keep_going=lambda: next(turns))
    assert (summary.unfinished, summary.created, summary.pending, _rows(opened)) == (False, 2, 3, 2)


def test_a_refused_customer_is_told_and_the_rest_go(opened, odoo, monkeypatch) -> None:
    values = load.odoo_values
    monkeypatch.setattr(
        load, "odoo_values", lambda c, ids: values(c, ids) | ({"vat": "bad"} if c.pricing_cust_id == COMPANY else {})
    )
    summary = load.run(apply=True)
    assert (summary.refused, summary.created, _rows(opened)) == ({COMPANY: "Refused"}, 4, 4)
    assert load.run().to_create == 1  # tried again in the next run


def test_the_email_of_who_signs_in_to_odoo_stays_and_a_person_is_told_once(opened, odoo, monkeypatch, capsys) -> None:
    told: list[str] = []
    monkeypatch.setattr(
        load, "crear_notificaciones_para_permisos", lambda _db, **notice: told.append(notice["mensaje"])
    )
    load.run(apply=True)
    contact = _row(opened, COMPANY).odoo_partner_id
    odoo.accounts = {contact}
    _edit(opened, COMPANY, cust_email="new@example.com", cust_city="Rosario")
    first = _row(opened, COMPANY)

    summary = load.run(apply=True)
    assert (summary.kept_email, summary.refused, summary.counts()["kept_email"]) == ({COMPANY}, {}, 1)
    assert (odoo.contacts[contact]["email"], odoo.contacts[contact]["city"]) == ("demo@example.com", "Rosario")
    row = _row(opened, COMPANY)
    assert row.odoo_ultimo_error == load.KEPT_EMAIL
    assert (row.odoo_estado, row.load_run, row.created_by_load) == (ODOO_CREADO, first.load_run, True)
    assert len(told) == 1 and f": {COMPANY}." in told[0] and "example.com" not in told[0]

    assert script.main(["--aplicar"]) == 0  # it is tried again in each run, and not told again
    out = capsys.readouterr().out
    assert f"el contacto tiene un usuario de Odoo, lo cambia un administrador en Odoo: {COMPANY}" in out
    assert len(told) == 1 and odoo.contacts[contact]["email"] == "demo@example.com"

    odoo.contacts[contact]["email"] = "new@example.com"  # an administrator, in Odoo
    assert load.run(apply=True).kept_email == set()
    assert _row(opened, COMPANY).odoo_ultimo_error is None
    assert load.run().to_update == 0


def test_a_contact_without_its_number_waits_for_a_person(opened, odoo) -> None:
    contact = odoo.add(name="A mano", vat=CUIT)
    summary = load.run(apply=True)
    assert (summary.held, summary.created) == ({COMPANY: contact}, 4)
    odoo.contacts[contact]["pricing_cust_id"] = COMPANY
    summary = load.run(apply=True)
    assert (summary.updated, summary.created, _row(opened, COMPANY).created_by_load) == (1, 0, False)


def _claim(opened, document: str, state: str) -> None:
    with opened() as db:
        db.add(AltaClienteEnCurso(documento=document, estado=state, datos={"sm_id": 7}))


@pytest.mark.parametrize("state", ["en_curso", "incierto"])
def test_a_customer_whose_create_is_not_confirmed_waits_for_it(opened, odoo, state) -> None:
    """GBP made it, its answer was lost and the sync brought it: a row of the load's would make the create a person's
    to solve, and lose its seller."""
    _claim(opened, CUIT, state)
    dry = load.run()
    summary = load.run(apply=True)
    for told in (dry, summary):
        assert (told.waiting, told.counts()["waiting"]) == ({COMPANY}, 1)
    assert (summary.created, summary.pending, _rows(opened)) == (4, 0, 4)

    with opened() as db:  # confirmed: the create saves its own row, and lets the document go
        db.query(AltaClienteEnCurso).delete()
        db.add(
            OdooCliente.desde_gbp(COMPANY, origen="alta", nombre="Empresa Demo", documento_tipo="CUIT", documento=CUIT)
        )
    summary = load.run(apply=True)
    assert (summary.waiting, summary.created, _row(opened, COMPANY).origen) == (set(), 1, "alta")


def _created_in_pricing(opened, cust_id: int, document: str, by: int | None) -> None:
    kind = "CUIT" if len(document) == 11 else "DNI"
    row = OdooCliente.desde_gbp(cust_id, origen="alta", nombre="Demo", documento_tipo=kind, documento=document)
    row.creado_por_usuario_id = by
    with opened() as db:
        db.add(row)


@pytest.fixture()
def own_keys(opened, monkeypatch) -> None:
    with opened() as db:
        db.execute(text("INSERT INTO usuarios VALUES (7)"))
    monkeypatch.setattr(load.settings, "ODOO_SALES_OWN_KEYS_ON", True)


def test_the_load_leaves_the_ones_a_person_created(opened, odoo, own_keys) -> None:
    _created_in_pricing(opened, COMPANY, CUIT, by=7)
    _created_in_pricing(opened, PERSON, "12345678", by=None)  # Tienda Nube: nobody made it
    with opened() as db:  # also one that failed many times
        db.get(OdooCliente, COMPANY).odoo_intentos = 20
    dry = load.run()
    summary = load.run(apply=True)
    for told in (dry, summary):
        assert (told.of_a_person, told.counts()["of_a_person"]) == ({COMPANY}, 1)
    assert (summary.created, summary.pending, sorted(odoo.read([COMPANY, PERSON]))) == (4, 0, [PERSON])
    assert (_row(opened, COMPANY).odoo_partner_id, _row(opened, PERSON).odoo_estado) == (None, ODOO_CREADO)


def test_once_it_is_in_odoo_the_load_keeps_it_up_to_date(opened, odoo, own_keys) -> None:
    _created_in_pricing(opened, COMPANY, CUIT, by=7)
    contact = odoo.add(name="Demo", pricing_cust_id=COMPANY)
    with opened() as db:
        db.get(OdooCliente, COMPANY).marcar_odoo_creado(contact)
    summary = load.run(apply=True)
    assert (summary.of_a_person, summary.updated, summary.created) == (set(), 1, 4)
    assert (_row(opened, COMPANY).odoo_partner_id, _row(opened, COMPANY).creado_por_usuario_id) == (contact, 7)


def test_with_the_switch_off_the_load_takes_them_all(opened, odoo, own_keys, monkeypatch) -> None:
    monkeypatch.setattr(load.settings, "ODOO_SALES_OWN_KEYS_ON", False)
    _created_in_pricing(opened, COMPANY, CUIT, by=7)
    summary = load.run(apply=True)
    assert (summary.of_a_person, summary.created) == (set(), 5)


def test_one_created_in_pricing_after_the_plan_is_left_too(opened, odoo, own_keys, monkeypatch) -> None:
    plan = load._plan

    def and_then_it_is_created(*args: Any) -> Any:
        planned = plan(*args)
        _created_in_pricing(opened, COMPANY, CUIT, by=7)
        return planned

    monkeypatch.setattr(load, "_plan", and_then_it_is_created)
    summary = load.run(apply=True)
    assert (summary.of_a_person, summary.created) == ({COMPANY}, 4)
    assert _row(opened, COMPANY).odoo_partner_id is None


def test_a_create_that_starts_after_the_plan_is_seen_before_sending(opened, odoo, monkeypatch) -> None:
    plan = load._plan

    def and_then_a_create(*args: Any) -> Any:
        planned = plan(*args)
        _claim(opened, CUIT, "en_curso")
        return planned

    monkeypatch.setattr(load, "_plan", and_then_a_create)
    summary = load.run(apply=True)
    assert (summary.waiting, summary.created, summary.pending, _rows(opened)) == ({COMPANY}, 4, 0, 4)


def test_one_the_load_already_has_does_not_wait_for_a_create(opened, odoo) -> None:
    load.run(apply=True)
    _claim(opened, CUIT, "incierto")
    _edit(opened, COMPANY, cust_email="otro@example.com")
    summary = load.run(apply=True)
    assert (summary.waiting, summary.updated) == (set(), 1)


def test_a_batch_where_everybody_waits_sends_nothing(opened, odoo, monkeypatch) -> None:
    monkeypatch.setattr(load, "BATCH", 1)
    _claim(opened, CUIT, "incierto")
    monkeypatch.setattr(load, "_plan", lambda *_: array("i", [COMPANY]))
    monkeypatch.setattr(load._Odoo, "load", lambda *_: _raise(AssertionError("nothing to send")))
    assert load.run(apply=True).waiting == {COMPANY}


def test_repeated_documents_are_only_listed(opened, odoo) -> None:
    _edit(opened, SHOP, cust_taxnumber=CUIT)
    with opened() as db:  # not a document: filler, a wrong CUIT, and our own company
        for number, document in enumerate(["0000000", "0-000-000", "30000000008", "30000000008", OWN_CUIT, None], 20):
            db.add(_customer(number, document, 5))
    summary = load.run(apply=True)
    assert summary.repeated == {CUIT: [COMPANY, SHOP]} and summary.created == 10
    assert COMPANY not in summary.blocked and SHOP not in summary.blocked


def test_what_odoo_lost_is_made_again_when_it_is_verified(opened, odoo) -> None:
    load.run(apply=True)
    lost, last = _row(opened, COMPANY).odoo_partner_id, _row(opened, OFF).odoo_partner_id
    del odoo.contacts[lost]
    odoo.next_id = last - 1  # a restored Odoo gives one customer the id another one had
    del odoo.contacts[last]
    assert load.run().lost == 0
    summary = load.run(apply=True, verify=True)
    assert (summary.lost, summary.created, summary.unchanged) == (2, 2, 3)
    ids = {n: _row(opened, n).odoo_partner_id for n in (COMPANY, OFF)}
    assert ids == {n: odoo.read([n])[n]["id"] for n in ids}
    assert ids[COMPANY] == last
    assert load.run(verify=True).unchanged == 5


def test_too_many_changes_at_once_are_not_sent(opened, odoo, monkeypatch) -> None:
    load.run(apply=True)
    monkeypatch.setattr(load, "JUMP_MIN", 1)
    with opened() as db:
        db.query(TBCustomer).update({"cust_name": "Roto"})
    with pytest.raises(load.SuspiciousChange):
        load.run(apply=True)
    assert odoo.read([COMPANY])[COMPANY]["name"] == "Cliente Demo 1"
    assert load.run(apply=True, accept_changes=True).updated == 5


def test_undoing_a_run(opened, odoo) -> None:
    linked = odoo.add(pricing_cust_id=SHOP, name="Ya estaba")
    load.run(apply=True, step=Step.POR_FUERA)
    load.run(apply=True)
    with opened() as db:
        db.execute(text(f"INSERT INTO ventas_pedidos (pricing_cust_id) VALUES ({COMPANY}), (NULL)"))
        (first, *one), (second, *four) = load.load_runs(db)
    assert (one, four) == ([1, 0], [4, 4])
    odoo.used = {_row(opened, PERSON).odoo_partner_id}
    before = dict(odoo.contacts)
    assert load.undo(second) == Counter(with_sale=1, created=3, only_linked=0)
    assert odoo.contacts == before and _rows(opened) == 5
    result = load.undo(second, apply=True)
    assert (result["deleted"], result["archived"]) == (2, 1)
    assert sorted(c["pricing_cust_id"] for c in odoo.contacts.values()) == [COMPANY, PERSON, SHOP]
    assert odoo.read([PERSON])[PERSON]["active"] is False
    assert _rows(opened) == 2  # the one with a sale, and the other run's
    with opened() as db:
        assert not load.is_on(db)
    assert load.undo(first, apply=True)["only_linked"] == 1
    assert linked in odoo.contacts and _rows(opened) == 1


def test_a_contact_odoo_refuses_to_archive_does_not_stop_the_undo(opened, odoo) -> None:
    load.run(apply=True)
    odoo.used = odoo.signs_in = {_row(opened, SHOP).odoo_partner_id}
    with opened() as db:
        run = load.load_runs(db)[0][0]
    result = load.undo(run, apply=True)
    assert (result["kept"], result["deleted"], _rows(opened)) == (1, 4, 1)
    assert _row(opened, SHOP).sent_hash


def test_only_data_after_a_load_sees_only_what_changed(opened, odoo) -> None:
    load.run(apply=True)
    _edit(opened, COMPANY, cust_name="Nuevo")
    summary = load.run(only_data=True)
    assert (summary.to_update, summary.unchanged) == (1, 4)


def test_a_text_longer_than_our_column_does_not_stop_the_load(opened, odoo) -> None:
    with opened() as db:
        db.execute(text("ALTER TABLE tb_customer ALTER COLUMN cust_zip TYPE text, ALTER COLUMN cust_phone1 TYPE text"))
        db.execute(text("UPDATE tb_customer SET cust_zip = repeat('9', 400), cust_phone1 = repeat('8', 400)"))
    assert load.run(apply=True).created == 5
    assert len(_row(opened, COMPANY).codigo_postal) == 20
    assert load.run(apply=True).unchanged == 5


def test_odoo_has_to_be_ready(opened, odoo) -> None:
    odoo.addon = False
    with pytest.raises(OdooNoConfigurado, match="1.5.0"):
        load.run()


def test_one_run_at_a_time(opened, odoo) -> None:
    with load._lock(), pytest.raises(load.AnotherRun):
        load.run()


# --- What a person changed, with their own key (`customer_edits`) ----------------------------------------------------


@pytest.fixture()
def edits(opened, odoo, own_keys, monkeypatch) -> None:
    """COMPANY and PERSON are in Odoo, and changes go with the key of person 7. Nobody else writes."""
    load.run(apply=True)
    monkeypatch.setattr(load.settings, "ODOO_CUSTOMER_EDITS_OWN_KEYS_ON", True)
    monkeypatch.setattr(customer_edits, "get_background_db", opened)
    monkeypatch.setattr(customer_edits, "cliente", lambda: odoo)
    monkeypatch.setattr(customer_edits, "require", lambda db, user: None)
    monkeypatch.setattr(customer_edits.own_key, "act", lambda session, user_id, do: do(Identidad(user_id, "demo")))

    def edit_customer(number: int, values: dict) -> dict:
        (contact,) = odoo.read([number]).values()
        contact.update(values)
        return {"changed": True, "kept": []}

    monkeypatch.setattr(odoo, "_res_partner_pricing_edit_customer", edit_customer, raising=False)


def _person_changes(opened, cust_id: int, by: int = 7, **data: Any) -> None:
    with opened() as db, customer_edits.recording(db, cust_id, by, waits=True):
        db.query(TBCustomer).filter_by(comp_id=1, cust_id=cust_id).update(data)


def _left(opened) -> dict[str, str]:
    with opened() as db:
        return {e.field: e.value for e in db.query(OdooCustomerEdit)}


def test_the_load_sends_the_rest_and_never_what_a_person_changed(opened, odoo, edits) -> None:
    _person_changes(opened, COMPANY, cust_city="Rosario")
    _edit(opened, COMPANY, cust_zip="2000")  # GBP
    for _ in range(2):  # it is not taken for sent, and does not go again and again
        load.run(apply=True)
        contact = odoo.read([COMPANY])[COMPANY]
        assert (contact["city"], contact["zip"], _left(opened)) == (False, "2000", {"city": "Rosario"})
    customer_edits.send(COMPANY, 7)
    assert (contact["city"], _left(opened)) == ("Rosario", {})
    assert load.run(apply=True).updated == 1
    assert (load.run(apply=True).updated, _row(opened, COMPANY).sent_hash != load.IN_PART) == (0, True)


def test_the_load_takes_what_gbp_changed_afterwards_and_all_with_the_switch_off(
    opened, odoo, edits, monkeypatch
) -> None:
    _person_changes(opened, COMPANY, cust_city="Rosario")
    _person_changes(opened, PERSON, cust_city="Funes")
    _edit(opened, COMPANY, cust_city="De GBP")
    load.run(apply=True)
    assert [odoo.read([c])[c]["city"] for c in (COMPANY, PERSON)] == ["De GBP", False]
    monkeypatch.setattr(load.settings, "ODOO_CUSTOMER_EDITS_OWN_KEYS_ON", False)
    load.run(apply=True)
    assert odoo.read([PERSON])[PERSON]["city"] == "Funes"


def _at_once(first, inside: Event, release: Event, second) -> bool:
    """`first` stops half way; whether `second` waited for it to end. Both finish."""
    failures: list[Exception] = []

    def run(do) -> None:
        try:
            do()
        except Exception as error:  # noqa: BLE001 - told below, in the test's own thread
            failures.append(error)

    threads = [Thread(target=run, args=(do,), daemon=True) for do in (first, second)]
    threads[0].start()
    assert inside.wait(10), failures
    threads[1].start()
    threads[1].join(0.5)
    waited = threads[1].is_alive()
    release.set()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert failures == []
    return waited


def test_an_older_value_of_the_load_never_covers_what_a_person_sent(opened, odoo, edits, monkeypatch) -> None:
    """Two real connections: the load read the customer before the change, and its batch is still on the way."""
    _edit(opened, COMPANY, cust_city="Vieja")
    inside, release, real = Event(), Event(), odoo._res_partner_pricing_load_customers

    def slow(batch) -> list[dict]:
        inside.set()
        assert release.wait(10)
        return real(batch)

    monkeypatch.setattr(odoo, "_res_partner_pricing_load_customers", slow)

    def change_and_send() -> None:
        _person_changes(opened, COMPANY, cust_city="Rosario")
        customer_edits.send(COMPANY, 7)

    assert _at_once(lambda: load.run(apply=True), inside, release, change_and_send)
    assert (odoo.read([COMPANY])[COMPANY]["city"], _left(opened)) == ("Rosario", {})


def test_a_change_does_not_wait_forever_for_the_load(opened, odoo, edits, monkeypatch) -> None:
    """It is not charged as a failure: it goes in the next pass."""
    monkeypatch.setattr(customer_edits, "PATIENCE", 1)
    _person_changes(opened, COMPANY, cust_city="Rosario")
    with load.turn():
        assert customer_edits.drain(datetime.now(UTC), 5, lambda: True) == (0, 0)
    with opened() as db:
        assert db.query(OdooCustomerEdit.attempts, OdooCustomerEdit.last_error).one() == (0, None)
    assert customer_edits.drain(datetime.now(UTC), 5, lambda: True) == (1, 0)
    assert odoo.read([COMPANY])[COMPANY]["city"] == "Rosario"


def test_two_people_at_once_on_a_customer_each_send_their_own(opened, odoo, edits) -> None:
    """Two real connections. The second one waits, or it would take the first one's change for its own."""
    with opened() as db:
        db.execute(text("INSERT INTO usuarios VALUES (8)"))
    inside, release = Event(), Event()

    def first() -> None:
        with opened() as db, customer_edits.recording(db, COMPANY, 7, waits=True):
            db.query(TBCustomer).filter_by(comp_id=1, cust_id=COMPANY).update({"cust_city": "Rosario"})
            inside.set()
            assert release.wait(10)

    assert _at_once(first, inside, release, lambda: _person_changes(opened, COMPANY, by=8, cust_zip="2000"))
    with opened() as db:
        assert {(e.field, e.value, e.sender_id) for e in db.query(OdooCustomerEdit)} == {
            ("city", "Rosario", 7),
            ("zip", "2000", 8),
        }


def _context() -> WorkerContext:
    return WorkerContext(deadline=datetime.now(UTC) + timedelta(minutes=5))


def test_the_worker_waits_for_the_first_load_and_keeps_away_from_the_backups(opened, odoo, monkeypatch) -> None:
    hour = [12]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            real = datetime.now(tz)
            return real if tz is UTC else real.replace(hour=hour[0], minute=0)

    monkeypatch.setattr("app.workers.handlers.odoo_clientes_carga.datetime", Clock)
    assert handler.run(_context()).detail == {"skipped": "first load not done"}
    load.run(apply=True)
    _edit(opened, COMPANY, cust_name="Nuevo")
    hour[0] = 2
    assert handler.run(_context()).detail == {"skipped": "backups"}
    hour[0] = 12
    result = handler.run(_context())
    assert (result.success, result.detail["updated"], result.detail["lost"]) == (True, 1, 0)
    del odoo.contacts[_row(opened, COMPANY).odoo_partner_id]
    assert handler.run(_context()).detail["created"] == 0
    hour[0] = 4
    assert handler.run(_context()).detail["created"] == 1
    _edit(opened, COMPANY, cust_name="Otro")
    odoo.fail = [OdooPermiso("res.partner.pricing_load_customers", "secret")]
    result = handler.run(_context())
    assert not result.success and "secret" not in result.error


def test_turned_off_while_the_worker_runs_it_stays_off(opened, odoo, monkeypatch) -> None:
    load.run(apply=True)
    monkeypatch.setattr("app.workers.handlers.odoo_clientes_carga.BACKUPS", (time(0), time(0)))
    monkeypatch.setattr(load, "BATCH", 1)
    with opened() as db:
        db.query(TBCustomer).update({"cust_name": "Otro"})
    send = odoo.load

    def turned_off_meanwhile(*batch):
        load._set_switch("apagada")
        return send(*batch)

    monkeypatch.setattr(odoo, "load", turned_off_meanwhile)
    assert handler.run(_context()).detail["updated"] == 1
    with opened() as db:
        assert not load.is_on(db)


def test_a_customer_odoo_keeps_refusing_fails_the_job_once(opened, odoo, monkeypatch) -> None:
    load.run(apply=True)
    monkeypatch.setattr("app.workers.handlers.odoo_clientes_carga.BACKUPS", (time(0), time(0)))
    values = load.odoo_values
    monkeypatch.setattr(load, "odoo_values", lambda c, ids: values(c, ids) | {"vat": "bad"})
    results = [handler.run(_context()) for _ in range(2)]
    assert [r.success for r in results] == [False, True]
    assert results[1].detail["refused"] == 5


def _raise(error: Exception) -> None:
    raise error


def test_the_script_tells_numbers_and_never_data(opened, odoo, capsys, monkeypatch) -> None:
    _claim(opened, "34567890", "incierto")
    assert script.main([]) == 0
    assert "tienen un alta sin confirmar en GBP, van solos cuando se resuelva: 5" in capsys.readouterr().out
    with opened() as db:
        db.query(AltaClienteEnCurso).delete()
    assert not odoo.contacts
    assert script.main(["--aplicar"]) == 0
    assert script.main(["--corridas"]) == 0
    out = capsys.readouterr().out
    assert "sin documento: 3" in out and "5 clientes, 5 contactos creados" in out
    assert "Demo" not in out and CUIT not in out and "12345678" not in out
    run = next(line for line in out.splitlines() if "5 clientes" in line).split(": ")[0]
    assert script.main(["--deshacer", run]) == 0 and len(odoo.contacts) == 5
    assert script.main(["--deshacer", run, "--aplicar"]) == 0 and not odoo.contacts
    odoo.addon = False
    assert script.main([]) == 1
    monkeypatch.setattr(load._Odoo, "unlinked", lambda _self: _raise(OdooPermiso("x", "secret")))
    odoo.addon = True
    assert script.main([]) == 1 and "secret" not in capsys.readouterr().out
    for wrong in (["--limite", "5"], ["--aplicar", "--solo-datos"], ["--deshacer", "2026-01-01"]):
        with pytest.raises(SystemExit):
            script.main(wrong)


def test_the_database_keeps_the_rules_and_the_downgrade_waits_for_the_undo(opened, odoo) -> None:
    for values in (
        "(1, 'A', NULL, NULL, 'alta', NULL)",
        "(1, 'A', 'DNI', NULL, 'backfill', NULL)",
        "(1, 'A', NULL, NULL, 'backfill', 'other')",
    ):
        with pytest.raises(IntegrityError), opened() as db:
            db.execute(
                text(
                    "INSERT INTO odoo_clientes (pricing_cust_id, nombre, documento_tipo, documento, origen, block_reason)"
                    f" VALUES {values}"
                )
            )
    load.run(apply=True)
    with opened() as db:
        engine = db.get_bind()
        run = load.load_runs(db)[0][0]
    with pytest.raises(RuntimeError, match="undo the load"):
        run_migration(engine, "downgrade", _LAST)
    load.undo(run, apply=True)
    run_migration(engine, "downgrade", _LAST)
    with engine.connect() as conn:
        assert "sent_hash" not in conn.execute(text("SELECT * FROM odoo_clientes")).keys()
