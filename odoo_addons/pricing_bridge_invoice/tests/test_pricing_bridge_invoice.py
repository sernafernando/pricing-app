"""The addon over BCentral's own code, with ARCA replaced by a stand-in: no test calls ARCA. The rules about lost
answers are covered one by one in Pricing's `backend/tests/services/odoo/test_odoo_arca_addon.py`; here, that Odoo is
wired to them. Every name and document is INVENTED."""

import base64
import json
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.exceptions import UserError
from odoo.tests import tagged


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
