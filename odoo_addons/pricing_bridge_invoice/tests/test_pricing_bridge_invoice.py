"""The addon over BCentral's own code, with ARCA replaced by a stand-in: no test calls ARCA. The rules about lost
answers are covered one by one in Pricing's `backend/tests/services/odoo/test_odoo_arca_addon.py`; here, that Odoo is
wired to them. Every name and document is INVENTED."""

import base64
import json
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged


class FakeWs:
    """pyafipws's `WSFEv1` against a series held in memory."""

    def __init__(self, issued):
        self.issued, self.factura = issued, {}
        self.XmlRequest = self.XmlResponse = ""
        self._clear()

    def _clear(self):
        self.Excepcion = self.ErrMsg = self.Obs = self.CAE = self.Vencimiento = self.Resultado = ""

    def CompUltimoAutorizado(self, doc_type, pos):
        self._clear()
        return str(len(self.issued))

    def CompConsultar(self, doc_type, pos, number):
        self._clear()
        self.factura = self.issued[number - 1]
        self.CAE, self.Vencimiento = f"8600000000{number:04d}", "20270102"

    def CrearFactura(self, *args, **kwargs):
        names = (
            "concepto tipo_doc nro_doc tipo_cbte punto_vta cbt_desde cbt_hasta imp_total imp_tot_conc imp_neto imp_iva "
            "imp_trib imp_op_ex fecha_cbte fecha_venc_pago fecha_serv_desde fecha_serv_hasta moneda_id moneda_ctz"
        ).split()
        self.factura = {**dict(zip(names, args)), **kwargs, "iva": [], "cbtes_asoc": [], "associated": []}
        self.factura["period"] = None

    def AgregarIva(self, *args):
        self.factura["iva"].append(args)

    def AgregarCmpAsoc(self, *args):
        self.factura["associated"].append(args)
        self.factura["cbtes_asoc"].append(dict(zip(("tipo", "pto_vta", "nro", "cuit", "fecha"), args)))

    def AgregarPeriodoComprobantesAsociados(self, *args):
        self.factura["period"] = self.factura["periodo_cbtes_asoc"] = args

    def CAESolicitar(self):
        self._clear()
        self.issued.append(self.factura)
        self.Resultado, self.CAE = "A", f"8600000000{len(self.issued):04d}"
        self.Vencimiento = "20270102"
        return self.CAE


@tagged("post_install", "post_install_l10n", "-at_install", "pricing_bridge_invoice")
class TestPricingBridgeInvoice(TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.issued = []
        cls.journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.env.company.id), ("type", "=", "sale")], limit=1
        )
        cls.journal.write({"l10n_ar_afip_pos_system": "RLI_RLM", "afip_ws": "wsfe"})
        # BCentral refuses to issue without one per document type, and only reads it. They are made by hand in Odoo.
        types = cls.env["l10n_latam.document.type"].search(
            [("code", "in", ["1", "2", "3", "6", "7", "8"]), ("country_id.code", "=", "AR")]
        )
        sequence = {"journal_id": cls.journal.id, "company_id": cls.env.company.id, "implementation": "no_gap"}
        cls.env["ir.sequence"].create(
            [{**sequence, "name": f"Demo {kind.code}", "l10n_latam_document_type_id": kind.id} for kind in types]
        )
        # BCentral's own mark, which Odoo's chart of accounts leaves empty. As in the real company.
        for group in cls.env["account.tax.group"].search([("company_id", "=", cls.env.company.id)]):
            code = group.l10n_ar_vat_afip_code
            group.tax_type = "exempt" if code in ("1", "2") else "vat" if code else "withholdings"
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_param("afip.ws.env.type", "homologation")
        cls.params.search([("key", "=", "pricing_bridge_invoice.environment")]).unlink()
        cls.usd = cls.env.ref("base.USD")
        cls.usd.active = True
        cls.params.set_param("pricing_bridge_invoice.company_id", str(cls.env.company.id))
        cls.person, cls.other = (cls._person(login) for login in ("pbi_person", "pbi_other"))
        cls.res_partner_adhoc.pricing_cust_id = 900001
        # Odoo's own tests leave a copy of the default VAT; a real company has one of each.
        cls.tax_sale_b.active = False
        cls.env["product.product"].create({"name": "Demo product", "type": "consu", "pricing_item_id": 900002})

    @classmethod
    def _person(cls, login, groups="base.group_user,pricing_bridge_invoice.group_invoices"):
        """As Pricing makes them: of the company, and with no right over its accounting."""
        company = cls.env.company.ids
        return new_test_user(cls.env, login=login, groups=groups, company_id=company[0], company_ids=[(6, 0, company)])

    def setUp(self):
        super().setUp()
        self.issued.clear()
        moves = type(self.env["account.move"])

        @contextmanager
        def same_cursor(move):
            yield move.env.cr

        def get_connection(company, afip_ws):
            values = {"afip_ws": afip_ws, "company_id": company.id, "type": company._get_environment_type()}
            return company.env["afipws.connection"].new(values)

        def of_bcentral(model, name):
            return next(c for c in type(model).__mro__ if c.__module__.endswith(f"l10n_ar_afipws.models.{name}"))

        base = of_bcentral(self.env["afipws.connection"], "afipws_connection")
        company = of_bcentral(self.env["res.company"], "res_company")
        for target in (
            patch.object(base, "connect", lambda connection: FakeWs(self.issued)),
            patch.object(company, "get_connection", get_connection),
            patch.object(moves, "_pricing_cursor", same_cursor),
            patch.object(moves, "_compute_validation_type", lambda m: m.update({"validation_type": "homologation"})),
            patch.object(self.env.cr, "commit", lambda: None),
        ):
            target.start()
            self.addCleanup(target.stop)

    def _line(self, tax=None):
        tax = tax or self.env["account.tax"].search(
            [
                ("company_id", "=", self.env.company.id),
                ("type_tax_use", "=", "sale"),
                ("tax_group_id.l10n_ar_vat_afip_code", "=", "5"),
            ],
            limit=1,
        )
        line = {"name": "Demo", "quantity": 1, "price_unit": 100.0, "tax_ids": [(6, 0, tax.ids)]}
        return [(0, 0, line)]

    def _draft(self, key, **values):
        return self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "journal_id": self.journal.id,
                "partner_id": self.res_partner_adhoc.id,
                "pricing_clave": key,
                "invoice_line_ids": self._line(),
                **values,
            }
        )

    def _dollars(self, key):
        return self._draft(key, currency_id=self.usd.id, invoice_currency_rate=1 / 1200, pricing_cotizacion=1200.0)

    def _issue(self, key):
        return self.env["account.move"].pricing_emitir(key, "homologation")

    def test_a_dollar_invoice_reaches_arca_in_dollars_with_pesos_per_dollar(self):
        move = self._dollars("USD-1")
        state = self._issue("USD-1")

        sent = self.issued[0]
        self.assertEqual((sent["moneda_id"], sent["moneda_ctz"]), ("DOL", 1200.0))
        self.assertEqual((sent["imp_total"], sent["imp_neto"], sent["imp_iva"]), ("121.00", "100.00", "21.00"))
        self.assertEqual(sent["iva"], [("5", "100.00", "21.00")])
        # The entry keeps the invoice's rate, and the QR says what ARCA was told.
        self.assertAlmostEqual(move.invoice_currency_rate, 1 / 1200)
        self.assertAlmostEqual(move.amount_total_signed, 145200.0, places=2)
        code = parse_qs(urlsplit(state["qr"]).query)["p"][0]
        self.assertEqual(json.loads(base64.b64decode(code))["ctz"], 1200.0)
        self.assertTrue(move.qr_code)

    def test_a_peso_invoice_is_as_before(self):
        self._draft("ARS-1")
        state = self._issue("ARS-1")
        sent = self.issued[0]
        self.assertEqual((sent["moneda_ctz"], sent["imp_total"], sent["imp_iva"]), (1.0, "121.00", "21.00"))
        self.assertEqual((state["estado"], state["cae"]), ("emitida", "86000000000001"))

    def test_a_blocked_customer_gets_no_invoice_and_keeps_its_credit_notes(self):
        self._draft("ARS-1")
        self._issue("ARS-1")
        self.res_partner_adhoc.sudo().pricing_block = "bad_document"
        move = self._draft("ARS-2")
        for post in (lambda: self._issue("ARS-2"), move.action_post, move._post):
            with self.assertRaisesRegex(UserError, "its document is wrong"):
                post()
        self.assertEqual((len(self.issued), move.state), (1, "draft"))
        self.env["account.move"].pricing_acreditar("NC-1", "ARS-1", "Demo")
        self.assertEqual(self._issue("NC-1")["estado"], "emitida")
        self.res_partner_adhoc.sudo().pricing_block = False
        self.assertEqual(self._issue("ARS-2")["estado"], "emitida")

    def test_a_repeated_call_returns_the_same_invoice(self):
        self._draft("ARS-1")
        self.assertEqual(self._issue("ARS-1"), self._issue("ARS-1"))
        self.assertEqual(len(self.issued), 1)

    def test_a_lost_approval_is_recovered(self):
        self._recover("open")

    def test_an_approval_whose_cae_was_not_saved_is_recovered(self):
        self._recover("issued")

    def _lost(self, key, number=1, total=121.0):
        """ARCA has `number`, for `total`; Odoo only has the draft and its request."""
        move = self._draft(key)
        today = self.env["account.move"]._pricing_today().strftime("%Y%m%d")
        receiver = int(move.commercial_partner_id.vat)
        amounts = {"receiver_type": 80, "receiver": receiver, "date": today, "net": 100.0, "vat": 21.0}
        values = {"move_id": move.id, "environment": "homologation", "number": number, **move._pricing_content()}
        request = self.env["pricing.afip.request"].sudo().create({**values, **amounts})
        voucher = {"cbt_desde": number, "tipo_doc": 80, "nro_doc": receiver, "fecha_cbte": today, "moneda_id": "PES"}
        self.issued.append({**voucher, "imp_total": total, "imp_neto": 100.0, "imp_iva": 21.0})
        return move, request

    def test_what_was_recovered_is_written_down_in_its_own_transaction(self):
        """With the test's cursor everything is saved in the end: here each transaction saves only what is its own."""
        _move, request = self._lost("ARS-1")
        self.env.flush_all()
        self.registry.enter_test_mode(self.env.cr)
        self.addCleanup(self.registry.leave_test_mode)
        moves = self.env["account.move"]
        with patch.object(type(moves), "_pricing_cursor", lambda move: move.env.registry.cursor()):
            state = self._issue("ARS-1")
            self.env.invalidate_all()
            self.assertEqual((state["estado"], state["ambiente"]), ("emitida", "homologation"))
            self.assertEqual((request.state, len(self.issued)), ("issued", 1))
            self.assertTrue(moves.pricing_acreditar("NC-1", "ARS-1", "Demo"))

    def test_one_that_a_person_found_issued_gets_its_cae_and_can_be_credited(self):
        """Cancelled in Odoo meanwhile: the next invoice of the series could not recover it."""
        move, request = self._lost("ARS-1")
        move.button_cancel()
        request.solve("Found in ARCA", True)
        state = self.env["account.move"].pricing_estado("ARS-1")
        self.assertEqual(
            (state["estado"], state["cae"], state["ambiente"]), ("emitida", "86000000000001", "homologation")
        )
        self.assertTrue(state["numero"].endswith("-00000001"))
        self.assertEqual((move.state, request.state, len(self.issued)), ("posted", "issued", 1))
        self.assertEqual(self._close("ARS-1"), "emitida")
        self.env["account.move"].pricing_acreditar("NC-1", "ARS-1", "Demo")
        self.assertEqual(self._issue("NC-1")["estado"], "emitida")

    def test_one_closed_by_mistake_and_found_issued_later_is_issued(self):
        """Pricing keeps looking for the closed ones, and tells it."""
        move, request = self._lost("ARS-1")
        request.solve("Not in ARCA", False)
        self.assertEqual((self._close("ARS-1"), self._state("ARS-1"), move.state), ("cerrada", "cerrada", "cancel"))
        request.solve("It was there", True)
        self.assertEqual((self._state("ARS-1"), self._close("ARS-1")), ("emitida", "emitida"))
        self.assertEqual((move.state, request.state, len(self.issued)), ("posted", "issued", 1))

    def test_a_number_another_invoice_may_have_is_not_given_away(self):
        """The first one was not issued and was closed; the sale's second one took its number, and its answer was lost."""
        first, request = self._lost("ARS-1")
        request.solve("Not in ARCA", False)
        self._close("ARS-1")
        second, other = self._lost("ARS-2")
        self.issued.pop()  # it is one voucher
        with self.assertRaisesRegex(UserError, "ARS-2"):
            request.solve("Found in ARCA", True)
        self.assertEqual((self._state("ARS-1"), first.state, request.state), ("cerrada", "cancel", "solved"))
        other.solve("Found in ARCA", True)
        self.assertEqual((self._state("ARS-2"), second.state, len(self.issued)), ("emitida", "posted", 1))

    def test_the_word_of_a_person_is_checked_in_arca(self):
        move, request = self._lost("ARS-1", total=242.0)
        with self.assertRaisesRegex(UserError, "another voucher"):
            request.solve("Found in ARCA", True)
        self.assertEqual((move.state, request.state, self._state("ARS-1")), ("draft", "open", "incierta"))

    def _recover(self, state):
        """What a lost answer leaves: ARCA has the voucher, Odoo a draft and the request written down."""
        move = self._draft("ARS-1")
        move.invoice_date = self.env["account.move"]._pricing_today()
        self.env["pricing.afip.request"].sudo().create(
            {
                "state": state,
                "move_id": move.id,
                "environment": "homologation",
                **move._pricing_content(),
                "number": 1,
                "receiver_type": 80,
                "receiver": int(move.commercial_partner_id.vat),
                "date": move.invoice_date.strftime("%Y%m%d"),
                "net": 100.0,
                "vat": 21.0,
            }
        )
        self.issued.append(
            {
                "cbt_desde": 1,
                "tipo_doc": 80,
                "nro_doc": int(move.commercial_partner_id.vat),
                "fecha_cbte": move.invoice_date.strftime("%Y%m%d"),
                "moneda_id": "PES",
                "imp_total": 121.0,
                "imp_neto": 100.0,
                "imp_iva": 21.0,
            }
        )
        self.assertEqual(self.env["account.move"].pricing_estado("ARS-1")["estado"], "incierta")
        self._changed_meanwhile(move)

        state = self._issue("ARS-1")

        self.assertEqual((state["estado"], state["cae"]), ("emitida", "86000000000001"))
        self.assertTrue(state["numero"].endswith("-00000001"))
        self.assertEqual((move.state, len(self.issued)), ("posted", 1))

    def _close(self, key, note="Not in ARCA"):
        return self.env["account.move"].pricing_cerrar(key, note)

    def _state(self, key):
        return self.env["account.move"].pricing_estado(key)["estado"]

    def test_a_closed_draft_is_never_posted_nor_sent(self):
        move = self._draft("ARS-1")
        self.assertEqual((self._close("ARS-1"), self._close("ARS-1")), ("cerrada", "cerrada"))
        self.assertEqual((move.state, self._state("ARS-1")), ("cancel", "cerrada"))
        self.assertEqual(self.env["pricing.closed.key"].search([("clave", "=", "ARS-1")]).note, "Not in ARCA")
        move.button_draft()
        for post in (lambda: self._issue("ARS-1"), move.action_post, move._post):
            with self.assertRaisesRegex(UserError, "closed from Pricing"):
                post()
        self.assertEqual((self.issued, move.state), ([], "draft"))
        # The sale goes on with another key.
        self._draft("ARS-2")
        self.assertEqual(self._issue("ARS-2")["estado"], "emitida")

    def test_a_key_closed_before_its_draft_arrives_refuses_it(self):
        self.assertEqual((self._close("ARS-1"), self._state("ARS-1")), ("cerrada", "cerrada"))
        with self.assertRaisesRegex(UserError, "closed from Pricing"):
            self._draft("ARS-1")
        with self.assertRaisesRegex(UserError, "closed from Pricing"):
            self._draft("ARS-2").write({"pricing_clave": "ARS-1"})

    def test_an_uncertain_one_is_closed_only_after_a_person_solved_it(self):
        move = self._draft("ARS-1")
        values = {"move_id": move.id, "environment": "homologation", "number": 1, **move._pricing_content()}
        request = self.env["pricing.afip.request"].sudo().create(values)
        for state in ("open", "absent", "issued"):
            request.state = state
            with self.subTest(state=state):
                self.assertEqual((self._close("ARS-1"), move.state), ("incierta", "draft"))
        self.assertFalse(self.env["pricing.closed.key"].search([]))
        request.solve("Demo", False)
        self.assertEqual((self._close("ARS-1"), self._state("ARS-1")), ("cerrada", "cerrada"))

    def test_an_issued_one_is_not_closed_and_a_note_is_asked(self):
        self._draft("ARS-1")
        with self.assertRaises(UserError):
            self._close("ARS-1", "  ")
        self._issue("ARS-1")
        self.assertEqual((self._close("ARS-1"), self._state("ARS-1")), ("emitida", "emitida"))

    def test_a_closed_credit_note_lets_its_invoice_be_credited_with_another(self):
        self._draft("ARS-1")
        self._issue("ARS-1")
        moves = self.env["account.move"]
        moves.pricing_acreditar("NC-1", "ARS-1", "Demo")
        self.assertEqual(self._close("NC-1"), "cerrada")
        moves.pricing_acreditar("NC-2", "ARS-1", "Demo")
        self.assertEqual(self._issue("NC-2")["estado"], "emitida")

    def _changed_meanwhile(self, move):
        """A B now: neither sent, nor given the A's CAE, nor deleted, until it is an A again."""
        types = self.env["l10n_latam.document.type"]
        kind = move.l10n_latam_document_type_id
        move.l10n_latam_document_type_id = types.search([("code", "=", "6"), ("country_id.code", "=", "AR")], limit=1)
        for call in (lambda: self._issue("ARS-1"), move.unlink):
            with self.assertRaises(UserError):
                call()
        self.assertEqual((move.state, len(self.issued)), ("draft", 1))
        move.l10n_latam_document_type_id = kind

    def test_an_issued_number_without_its_invoice_stops_the_series_until_it_is_solved(self):
        move = self._draft("ARS-1")
        request = (
            self.env["pricing.afip.request"]
            .sudo()
            .create(
                {
                    "state": "issued",
                    "move_id": 2**31 - 1,
                    "environment": "homologation",
                    "journal_id": move.journal_id.id,
                    "doc_type": move.l10n_latam_document_type_id.code,
                    "number": 1,
                }
            )
        )
        self.issued.append(
            {
                **dict.fromkeys(("imp_total", "imp_neto", "imp_iva"), 1.0),
                **{"cbt_desde": 1, "tipo_doc": 80, "nro_doc": 1, "fecha_cbte": "20261223", "moneda_id": "PES"},
            }
        )
        with self.assertRaises(UserError):
            self._issue("ARS-1")
        self.assertEqual(len(self.issued), 1)

        request.solve("Demo", False)

        self.assertEqual(request.state, "solved")
        self.assertTrue(self._issue("ARS-1")["numero"].endswith("-00000002"))

    def test_the_credit_note_names_its_invoice_and_keeps_its_rate(self):
        invoice = self._dollars("USD-1")
        self._issue("USD-1")
        moves = self.env["account.move"]

        credit = moves.browse(moves.pricing_acreditar("NC-1", "USD-1", "Demo"))
        self.assertEqual(moves.pricing_acreditar("NC-1", "USD-1", "Demo"), credit.id)
        self._issue("NC-1")

        self.assertEqual(credit.reversed_entry_id, invoice)
        self.assertAlmostEqual(credit.invoice_currency_rate, 1 / 1200)
        sent = self.issued[1]
        self.assertEqual((sent["moneda_ctz"], sent["imp_total"], sent["period"]), (1200.0, "121.00", None))
        self.assertEqual(sent["associated"][0][0], invoice.l10n_latam_document_type_id.code)
        with self.assertRaises(UserError):
            moves.pricing_acreditar("NC-2", "USD-1", "Demo")

    def test_a_key_that_does_not_exist(self):
        estado = self.env["account.move"].pricing_estado("NADA")
        self.assertEqual(estado, {"estado": "inexistente", "ambiente": "homologation"})

    def test_nothing_is_sent_unless_the_environment_is_exactly_homologation(self):
        """The draft was made in homologation; the parameter changed afterwards."""
        move = self._draft("ARS-1")
        for value in (False, "homologacion", "production"):
            self.params.set_param("afip.ws.env.type", value)
            for call in (lambda: self._issue("ARS-1"), move.action_post, move.do_pyafipws_request_cae):
                with self.subTest(value=value), self.assertRaises(UserError):
                    call()
            self.assertIsNone(self.env["account.move"].pricing_estado("ARS-1")["ambiente"])
        self.params.set_param("afip.ws.env.type", "homologation")
        with self.assertRaises(UserError):
            self.env["account.move"].pricing_emitir("ARS-1", "production")
        self.assertEqual(self.issued, [])
        self.assertEqual(self._issue("ARS-1")["ambiente"], "homologation")

    def test_two_vat_rates_in_one_invoice(self):
        self._draft("ARS-1", invoice_line_ids=[*self._line(), *self._line(self.tax_10_5)])
        self._issue("ARS-1")
        sent = self.issued[0]
        self.assertEqual((sent["imp_total"], sent["imp_neto"], sent["imp_iva"]), ("231.50", "200.00", "31.50"))
        self.assertEqual(sorted(sent["iva"]), [("4", "100.00", "10.50"), ("5", "100.00", "21.00")])

    def test_a_tax_arca_would_get_wrong_stops_the_invoice(self):
        move = self._draft("ARS-1")
        group = move.invoice_line_ids.tax_ids.tax_group_id
        for mark in (False, "withholdings"):
            group.tax_type = mark
            with self.subTest(mark=mark), self.assertRaisesRegex(UserError, "not marked as VAT"):
                self._issue("ARS-1")
        group.tax_type = "vat"
        for tax in (self.tax_no_gravado, self.tax_iva_exento, self.tax_0):
            for name, lines in (("alone", []), ("with 21 %", self._line())):
                key = f"{tax.id}-{name}"
                self._draft(key, invoice_line_ids=[*lines, *self._line(tax)])
                with self.subTest(tax=tax.name, lines=name), self.assertRaisesRegex(UserError, "not enabled yet"):
                    self._issue(key)
        self.assertEqual(self.issued, [])
        self.assertEqual(self._issue("ARS-1")["estado"], "emitida")

    def test_a_cae_is_only_asked_by_posting(self):
        with self.assertRaises(UserError):
            self._draft("ARS-1").do_pyafipws_request_cae()
        self.assertEqual(self.issued, [])

    def test_a_customer_that_changed_does_not_change_the_credit_notes_letter_nor_its_invoice(self):
        ar = "l10n_ar.it_dni", "l10n_ar.res_CF", "l10n_ar.it_cuit", "l10n_ar.res_IVARI"
        dni, final, cuit, registered = (self.env.ref(name) for name in ar)
        person = {
            "l10n_latam_identification_type_id": dni.id,
            "vat": "20000000",
            "l10n_ar_afip_responsibility_type_id": final.id,
        }
        customer = self.env["res.partner"].create({"name": "Demo", "country_id": self.env.ref("base.ar").id, **person})
        invoice = self._draft("ARS-1", partner_id=customer.id)
        qr = self._issue("ARS-1")["qr"]
        self.assertEqual(invoice.l10n_latam_document_type_id.code, "6")
        customer.write(
            {
                "l10n_latam_identification_type_id": cuit.id,
                "vat": "20000000001",
                "l10n_ar_afip_responsibility_type_id": registered.id,
            }
        )
        moves = self.env["account.move"]
        invoice.invalidate_recordset()
        self.assertEqual(moves.pricing_estado("ARS-1")["qr"], qr)

        credit = moves.browse(moves.pricing_acreditar("NC-1", "ARS-1", "Demo"))
        self.assertEqual(credit.l10n_latam_document_type_id.code, "8")
        with self.assertRaises(UserError):  # another receiver than its invoice's
            self._issue("NC-1")
        self.assertEqual(len(self.issued), 1)

        customer.write(person)
        self._issue("NC-1")
        sent = self.issued[1]
        self.assertEqual((sent["tipo_cbte"], sent["period"], sent["associated"][0][0]), ("8", None, "6"))

    def test_credit_notes_made_by_hand_never_add_up_to_more_than_the_invoice(self):
        invoice = self._draft("ARS-1")
        self._issue("ARS-1")
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create({"journal_id": invoice.journal_id.id, "date": invoice.invoice_date, "reason": "Demo"})
        )
        wizard.refund_moves()  # Odoo's own button, which gives it its document type
        by_hand = wizard.new_move_ids
        self.assertEqual((by_hand.l10n_latam_document_type_id.code, by_hand.reversed_entry_id), ("3", invoice))
        with self.assertRaisesRegex(UserError, "already credited"):
            self.env["account.move"].pricing_acreditar("NC-1", "ARS-1", "Demo")
        by_hand.copy({"reversed_entry_id": invoice.id})
        with self.assertRaisesRegex(UserError, "already credited"):
            by_hand.action_post()
        self.assertEqual(len(self.issued), 1)

    def test_an_unknown_key_is_not_issued(self):
        with self.assertRaises(UserError):
            self._issue("NADA")

    # --- Each person with their own user ---------------------------------------------------------------------------

    def _as(self, user):
        """A call from outside: with no company in it."""
        return self.env(user=user, context={})["account.move"]

    def _content(self, print_="a", **values):
        row = {"item_id": 900002, "descripcion": "Demo", "cantidad": 2.0, "precio": 50.0, "iva": 21.0}
        return {
            "huella": print_,
            "pricing_cust_id": 900001,
            "documento_tipo": "80",
            "documento": self.res_partner_adhoc.vat,
            "condicion": "1",
            "punto_venta": self.journal.l10n_ar_afip_pos_number,
            "moneda": "ARS",
            "cotizacion": 1.0,
            "referencia": "Demo sale 1",
            "renglones": [row],
            **values,
        }

    def _move(self, key):
        return self.env["account.move"].search([("pricing_clave", "=", key)])

    def test_a_person_without_rights_invoices_credits_and_prints(self):
        moves = self._as(self.person)
        with self.assertRaises(AccessError):
            moves.create({"move_type": "out_invoice"})
        with self.assertRaises(AccessError):
            moves.search([])
        state = moves.pricing_borrador("ARS-1", self._content())
        self.assertEqual((state["estado"], state["huella"], state["total"]), ("borrador", "a", 121.0))
        self.assertEqual(moves.pricing_emitir("ARS-1", "homologation")["estado"], "emitida")
        moves.pricing_acreditar("NC-1", "ARS-1", "Demo")
        self.assertEqual(moves.pricing_emitir("NC-1", "homologation")["estado"], "emitida")
        self.assertEqual(moves.pricing_cerrar("ARS-1", "Demo"), "emitida")
        self.assertTrue(moves.pricing_pdf("ARS-1"))
        for key in ("ARS-1", "NC-1"):
            move = self._move(key)
            self.assertEqual((move.create_uid, move.company_id), (self.person, self.env.company))
        self.assertEqual(len(self.issued), 2)

    def test_what_a_person_started_another_one_finishes_and_it_is_issued_once(self):
        draft = self._as(self.person).pricing_borrador("ARS-1", self._content())
        again = self._as(self.other).pricing_borrador("ARS-1", self._content())
        self.assertEqual(again["id"], draft["id"])
        issued = self._as(self.other).pricing_emitir("ARS-1", "homologation")
        self.assertEqual(self._as(self.person).pricing_emitir("ARS-1", "homologation"), issued)
        # Pricing's own user, with its rights, sees the same one.
        self.assertEqual(self.env["account.move"].pricing_estado("ARS-1"), issued)
        self.assertEqual((len(self._move("ARS-1")), len(self.issued)), (1, 1))

    def test_an_answer_a_person_lost_is_recovered_by_another(self):
        self._as(self.person).pricing_borrador("ARS-1", self._content())
        move = self._move("ARS-1")
        move.invoice_date = move._pricing_today()
        sent = {"receiver_type": 80, "receiver": int(move.commercial_partner_id.vat), "net": 100.0, "vat": 21.0}
        today = move._pricing_today().strftime("%Y%m%d")
        values = {"move_id": move.id, "environment": "homologation", "number": 1, "date": today, **sent}
        self.env["pricing.afip.request"].sudo().create({**values, **move._pricing_content()})
        voucher = {"cbt_desde": 1, "tipo_doc": 80, "nro_doc": sent["receiver"], "fecha_cbte": today, "moneda_id": "PES"}
        self.issued.append({**voucher, "imp_total": 121.0, "imp_neto": 100.0, "imp_iva": 21.0})
        other = self._as(self.other)
        # It may have been issued: other content does not touch it.
        self.assertEqual(other.pricing_borrador("ARS-1", self._content("b"))["estado"], "incierta")
        self.assertEqual(move.pricing_huella, "a")
        self.assertEqual(other.pricing_emitir("ARS-1", "homologation")["cae"], "86000000000001")
        self.assertEqual(len(self.issued), 1)

    def test_the_draft_takes_the_new_content_until_it_is_issued(self):
        moves = self._as(self.person)
        first = moves.pricing_borrador("USD-1", self._content())
        row = {**self._content()["renglones"][0], "cantidad": 1.0, "descuento": 100.0}
        rows = [*self._content()["renglones"], row]
        state = moves.pricing_borrador("USD-1", self._content("b", moneda="USD", cotizacion=1200.0, renglones=rows))
        self.assertEqual((state["id"], state["huella"], state["moneda"]), (first["id"], "b", "USD"))
        self.assertEqual((state["total"], round(state["cotizacion"], 2)), (121.0, 1200.0))
        self.assertEqual(self._move("USD-1").invoice_line_ids.mapped("discount"), [0.0, 100.0])
        moves.pricing_emitir("USD-1", "homologation")
        self.assertEqual((self.issued[0]["moneda_ctz"], self.issued[0]["imp_total"]), (1200.0, "121.00"))
        self.assertEqual(moves.pricing_borrador("USD-1", self._content("c"))["huella"], "b")

    def test_a_closed_key_gets_no_draft(self):
        moves = self._as(self.person)
        self.assertEqual(moves.pricing_cerrar("ARS-1", "Not in ARCA"), "cerrada")
        self.assertEqual(moves.pricing_borrador("ARS-1", self._content())["estado"], "cerrada")
        self.assertFalse(self._move("ARS-1"))

    def test_the_customers_tax_data_is_brought_up_to_date(self):
        final = self._content(documento_tipo="96", documento="20000000", condicion="5")
        self.assertEqual(self._as(self.person).pricing_borrador("ARS-1", final)["tipo"], "6")
        customer = self.res_partner_adhoc
        self.assertEqual(customer.vat, "20000000")
        self.assertEqual(customer.l10n_ar_afip_responsibility_type_id.code, "5")

    def test_what_is_missing_in_odoo_is_said(self):
        row = self._content()["renglones"][0]
        cases = {
            "Productos que no están en Odoo: 900003": {"renglones": [{**row, "item_id": 900003}]},
            "El IVA de ventas de 5 %: no está": {"renglones": [{**row, "iva": 5.0}]},
            "El cliente 900009: no está": {"pricing_cust_id": 900009},
            "El punto de venta 9876: no está": {"punto_venta": 9876},
        }
        for text, changes in cases.items():
            with self.subTest(text=text), self.assertRaisesRegex(UserError, text):
                self._as(self.person).pricing_borrador("ARS-1", self._content(**changes))
        self.assertFalse(self._move("ARS-1"))

    def test_only_its_group_and_only_with_the_company_written(self):
        self._as(self.person).pricing_borrador("ARS-1", self._content())
        calls = {
            "pricing_estado": ("ARS-1",),
            "pricing_borrador": ("ARS-1", self._content("b")),
            "pricing_emitir": ("ARS-1", "homologation"),
            "pricing_acreditar": ("NC-1", "ARS-1", "Demo"),
            "pricing_cerrar": ("ARS-1", "Demo"),
            "pricing_pdf": ("ARS-1",),
        }
        outsider = self._person("pbi_outsider", groups="base.group_user")
        for name, args in calls.items():
            with self.subTest(outsider=name), self.assertRaises(AccessError):
                getattr(self._as(outsider), name)(*args)
        for value in (False, "x", "999999999"):
            self.params.set_param("pricing_bridge_invoice.company_id", value)
            for name, args in calls.items():
                with self.subTest(value=value, call=name), self.assertRaisesRegex(UserError, "en qué empresa"):
                    getattr(self._as(self.person), name)(*args)
        self.assertEqual((self._move("ARS-1").state, self.issued), ("draft", []))

    def test_another_companys_tax_and_journal_are_not_used(self):
        """With every right, Odoo's own rules by company do not apply: the search has to say it."""
        moves = self._as(self.person)
        moves.pricing_borrador("ARS-1", self._content())
        move = self._move("ARS-1")
        self.assertEqual((move.journal_id, move.invoice_line_ids.tax_ids.company_id), (self.journal, self.env.company))
        self.assertGreater(
            len(self.env["account.tax"].sudo().search([("amount", "=", 21), ("type_tax_use", "=", "sale")])), 1
        )

    def test_what_comes_in_the_context_of_a_call_is_not_used(self):
        """Neither to fill a new record nor to pass for our own sending, that says so in the context."""
        mine = {"default_afip_auth_code": "1", "default_narration": "Demo", "pricing_afip_move": 1}
        mine["allowed_company_ids"] = [self.company_mono.id]
        moves = self.env(user=self.person, context=mine)["account.move"]
        self.assertNotIn("pricing_afip_move", moves._pricing_caller().env.context)
        self.assertEqual(moves.pricing_borrador("ARS-1", self._content())["estado"], "borrador")
        move = self._move("ARS-1")
        self.assertEqual((move.afip_auth_code, move.narration, move.company_id), (False, False, self.env.company))

    def test_an_invoice_of_another_company_is_not_touched(self):
        moves = self._as(self.person)
        for key in ("ARS-1", "ARS-2"):
            moves.pricing_borrador(key, self._content())
        moves.pricing_emitir("ARS-1", "homologation")
        self.params.set_param("pricing_bridge_invoice.company_id", str(self.company_mono.id))
        calls = {
            "pricing_borrador": ("ARS-2", self._content("b")),
            "pricing_emitir": ("ARS-2", "homologation"),
            "pricing_cerrar": ("ARS-2", "Demo"),
            "pricing_acreditar": ("NC-1", "ARS-1", "Demo"),
        }
        for name, args in calls.items():
            with self.subTest(call=name), self.assertRaisesRegex(UserError, "de otra empresa"):
                getattr(moves, name)(*args)
        self.assertEqual((moves.pricing_estado("ARS-2")["estado"], self._move("ARS-2").state), ("borrador", "draft"))
        self.assertEqual((moves.pricing_estado("ARS-1")["estado"], len(self.issued)), ("emitida", 1))
        self.assertFalse(self._move("NC-1"))
