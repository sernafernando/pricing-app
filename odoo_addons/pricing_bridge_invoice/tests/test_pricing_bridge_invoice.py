"""The addon over BCentral's own code, with ARCA replaced by a stand-in: no test calls ARCA. The rules about lost
answers are covered one by one in Pricing's `backend/tests/services/odoo/test_odoo_arca_addon.py`; here, that Odoo is
wired to them. Every name and document is INVENTED."""

import base64
import json
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from odoo.addons.l10n_ar.tests.common import TestAr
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
        self.factura = {**dict(zip(names, args)), "iva": [], "associated": [], "period": None}

    def AgregarIva(self, *args):
        self.factura["iva"].append(args)

    def AgregarCmpAsoc(self, *args):
        self.factura["associated"].append(args)

    def AgregarPeriodoComprobantesAsociados(self, *args):
        self.factura["period"] = args

    def CAESolicitar(self):
        self._clear()
        self.issued.append(self.factura)
        self.Resultado, self.CAE = "A", f"8600000000{len(self.issued):04d}"
        self.Vencimiento = "20270102"
        return self.CAE


@tagged("post_install", "post_install_l10n", "-at_install", "pricing_bridge_invoice")
class TestPricingBridgeInvoice(TestAr):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.issued = []
        cls.journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.env.company.id), ("type", "=", "sale")], limit=1
        )
        cls.journal.write({"l10n_ar_afip_pos_system": "RLI_RLM", "afip_ws": "wsfe"})
        cls.usd = cls.env.ref("base.USD")
        cls.usd.active = True

    def setUp(self):
        super().setUp()
        self.issued.clear()
        connections = type(self.env["afipws.connection"])
        moves = type(self.env["account.move"])

        @contextmanager
        def same_cursor(move):
            yield move.env.cr

        def get_connection(company, afip_ws):
            return company.env["afipws.connection"].new({"afip_ws": afip_ws, "company_id": company.id})

        base = next(c for c in connections.__mro__ if c.__module__.endswith("l10n_ar_afipws.models.afipws_connection"))
        for target in (
            patch.object(base, "connect", lambda connection: FakeWs(self.issued)),
            patch.object(type(self.env["res.company"]), "get_connection", get_connection),
            patch.object(moves, "_pricing_cursor", same_cursor),
            patch.object(moves, "_compute_validation_type", lambda m: m.update({"validation_type": "homologation"})),
            patch.object(self.env.cr, "commit", lambda: None),
        ):
            target.start()
            self.addCleanup(target.stop)

    def _draft(self, key, **values):
        tax = self.env["account.tax"].search(
            [
                ("company_id", "=", self.env.company.id),
                ("type_tax_use", "=", "sale"),
                ("tax_group_id.l10n_ar_vat_afip_code", "=", "5"),
            ],
            limit=1,
        )
        line = {"name": "Demo", "quantity": 1, "price_unit": 100.0, "tax_ids": [(6, 0, tax.ids)]}
        return self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "journal_id": self.journal.id,
                "partner_id": self.res_partner_adhoc.id,
                "pricing_clave": key,
                "invoice_line_ids": [(0, 0, line)],
                **values,
            }
        )

    def _dollars(self, key):
        return self._draft(key, currency_id=self.usd.id, invoice_currency_rate=1 / 1200, pricing_cotizacion=1200.0)

    def _issue(self, key):
        return self.env["account.move"].pricing_emitir(key)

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

    def test_a_repeated_call_returns_the_same_invoice(self):
        self._draft("ARS-1")
        self.assertEqual(self._issue("ARS-1"), self._issue("ARS-1"))
        self.assertEqual(len(self.issued), 1)

    def test_a_lost_approval_is_recovered(self):
        self._recover("open")

    def test_an_approval_whose_cae_was_not_saved_is_recovered(self):
        self._recover("issued")

    def _recover(self, state):
        """What a lost answer leaves: ARCA has the voucher, Odoo a draft and the request written down."""
        move = self._draft("ARS-1")
        move.invoice_date = self.env["account.move"]._pricing_today()
        self.env["pricing.afip.request"].sudo().create(
            {
                "state": state,
                "move_id": move.id,
                "journal_id": move.journal_id.id,
                "doc_type": move.l10n_latam_document_type_id.code,
                "number": 1,
                "receiver_type": 80,
                "receiver": int(move.commercial_partner_id.vat),
                "date": move.invoice_date.strftime("%Y%m%d"),
                "currency": "PES",
                "total": 121.0,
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

        state = self._issue("ARS-1")

        self.assertEqual((state["estado"], state["cae"]), ("emitida", "86000000000001"))
        self.assertTrue(state["numero"].endswith("-00000001"))
        self.assertEqual((move.state, len(self.issued)), ("posted", 1))

    def test_an_issued_number_without_its_invoice_stops_the_series_until_it_is_solved(self):
        move = self._draft("ARS-1")
        request = (
            self.env["pricing.afip.request"]
            .sudo()
            .create(
                {
                    "state": "issued",
                    "move_id": 2**31 - 1,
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

        request.solve("Demo")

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
        self.assertEqual(self.env["account.move"].pricing_estado("NADA"), {"estado": "inexistente"})
        with self.assertRaises(UserError):
            self._issue("NADA")
