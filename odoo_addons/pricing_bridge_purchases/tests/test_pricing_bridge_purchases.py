"""Pricing's purchases in a branch, over Odoo's own code. Every name and document is INVENTED."""

from odoo.addons.l10n_ar.tests.common import TestArCommon
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

KEY = "TEST-01"
DAY = "2026-12-01"
BRANCH = "pricing_bridge_purchases.company_id"
SUPPLIER, PRODUCT = 999999901, 999999902


@tagged("post_install", "-at_install", "pricing_bridge_purchases")
class TestPricingBridgePurchases(TestArCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.main = cls.company_ri
        # Odoo's preparation copies the 21 % of purchases, and the real companies have one.
        cls.tax_purchase_b.active = False
        cls.branch = cls.env["res.company"].create(
            {
                "name": "Demo branch",
                "parent_id": cls.main.id,
                "country_id": cls.main.country_id.id,
                "l10n_ar_afip_responsibility_type_id": cls.main.l10n_ar_afip_responsibility_type_id.id,
            }
        )
        cls.env.cr.precommit.run()  # its accounts by default, that Odoo loads when a company is saved
        if not cls.env["stock.warehouse"].search([("company_id", "=", cls.branch.id)]):
            cls.env["stock.warehouse"].create({"name": "Demo", "code": "DEMO9", "company_id": cls.branch.id})
        # Numbers of its own: those of Odoo's orders are one series for all the companies, and a test undone doesn't give
        # them back.
        cls.env["ir.sequence"].create(
            {"name": "Demo orders", "code": "purchase.order", "prefix": "DEMO", "company_id": cls.branch.id}
        )
        cls.env["account.journal"].create(
            {
                "name": "Demo purchases",
                "code": "DEMOC",
                "type": "purchase",
                "company_id": cls.branch.id,
                "l10n_latam_use_documents": True,
                "default_account_id": cls.company_data["default_account_expense"].id,
            }
        )
        cls.caja = cls.env["account.journal"].create(
            {"name": "Demo caja", "code": "DEMOK", "type": "cash", "company_id": cls.branch.id}
        )
        cls.caja.outbound_payment_method_line_ids.payment_account_id = cls.caja.default_account_id
        cls.supplier = cls.res_partner_adhoc
        cls.supplier.pricing_supp_id = SUPPLIER
        cls.product = cls.env["product.product"].create(
            {"name": "Demo product", "type": "consu", "pricing_item_id": PRODUCT, "purchase_method": "receive"}
        )
        cls.env["ir.config_parameter"].set_param(BRANCH, str(cls.branch.id))
        cls.user, cls.other = (cls._person(login) for login in ("pbp_user", "pbp_other"))
        # As a call from outside: with no company in it.
        cls.orders = cls.env(user=cls.user, context={})["purchase.order"]

    @classmethod
    def _person(cls, login, groups="base.group_user,pricing_bridge_purchases.group_purchases"):
        """As Pricing makes them: of the main company, and not of the branch."""
        main = cls.main.ids
        return new_test_user(cls.env, login=login, groups=groups, company_id=main[0], company_ids=[(6, 0, main)])

    def _send(self, key=KEY, fingerprint="a", total="121.00", currency="ARS"):
        line = {"item_id": PRODUCT, "name": "Demo", "quantity": 2, "unit_cost": "50", "discount": "0", "vat": "21"}
        content = {"supplier_id": SUPPLIER, "currency": currency, "total": total, "lines": [line]}
        return self.orders.pricing_send(key, fingerprint, content)

    def _pay(self, position=1, amount="121.00", journal=None):
        return self.orders.pricing_pay(KEY, position, (journal or self.caja).id, amount, DAY)

    def _order(self, key=KEY):
        return self.env["purchase.order"].search([("pricing_key", "=", key)])

    def _caja(self):
        return next(s for s in self.orders.pricing_sources() if s["id"] == self.caja.id)["balance"]

    def test_order_invoice_payment(self):
        state = self._send()
        self.assertEqual((state["state"], state["owed"], state["paid"]), ("purchase", "121.00", False))
        order = self._order()
        self.assertEqual((order.company_id, order.picking_type_id.company_id), (self.branch, self.branch))
        self.assertTrue(order.name.startswith("DEMO"))
        state = self.orders.pricing_bill(KEY, "1-23", DAY)
        self.assertEqual([b["number"] for b in state["bills"]], ["00001-00000023"])
        self.assertEqual((state["owed"], state["paid"]), ("121.00", False))
        state = self._pay()
        self.assertEqual((state["owed"], state["paid"], self._caja()), ("0.00", True, "-121.00"))
        bill = order._pricing_bills()
        self.assertEqual((bill.amount_residual, bill.company_id), (0, self.branch))
        self.assertEqual(bill.l10n_latam_document_type_id.code, "1")
        self.assertEqual(order.pricing_payment_ids.move_id.state, "posted")

    def test_a_cost_with_four_decimals_and_a_discount(self):
        line = {"item_id": PRODUCT, "name": "Demo", "quantity": 100, "unit_cost": "10.1234", "discount": "2.5"}
        # 987.03 of net and 207.28 of VAT, as Pricing works them out.
        content = {"supplier_id": SUPPLIER, "currency": "ARS", "total": "1194.31", "lines": [{**line, "vat": "21.00"}]}
        self.assertEqual(self.orders.pricing_send("TEST-04", "a", content)["total"], "1194.31")
        self.assertEqual(self.orders.pricing_bill("TEST-04", "1-31", DAY)["owed"], "1194.31")

    def test_the_payment_may_come_first(self):
        self._send()
        self.assertTrue(self._pay()["paid"])
        state = self.orders.pricing_bill(KEY, "1-24", DAY)
        self.assertEqual((state["owed"], state["bills"][0]["owed"]), ("0.00", "0.00"))

    def test_repeating_makes_nothing_twice(self):
        self.assertEqual(self._send(), self._send())
        self.assertEqual(self.orders.pricing_bill(KEY, "1-25", DAY), self.orders.pricing_bill(KEY, "00001-25", DAY))
        self.assertEqual(self._pay(amount="21"), self._pay(amount="21"))
        order = self._order()
        self.assertEqual((len(order), len(order._pricing_bills()), len(order.pricing_payment_ids)), (1, 1, 1))
        self.assertEqual(self._caja(), "-21.00")

    def test_what_is_refused(self):
        self._send()
        for call in (
            lambda: self._send(fingerprint="b"),
            lambda: self._send(key="TEST-02", total="150"),
            lambda: self._send(key="TEST-02", currency="USD"),
            lambda: self._pay(amount="121.01"),
            lambda: self._pay(position=2),
            lambda: self._pay(journal=self.company_data["default_journal_cash"]),  # the main company's
        ):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                call()
        self.assertFalse(self._order("TEST-02"))
        self.assertEqual(self._caja(), "0.00")

    def test_a_caja_without_its_account_is_refused(self):
        self._send()
        self.caja.outbound_payment_method_line_ids.payment_account_id = False
        self.assertFalse(next(s for s in self.orders.pricing_sources() if s["id"] == self.caja.id)["ready"])
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._pay()

    def test_a_journal_without_documents_is_refused(self):
        self._send()
        self.env["account.journal"].search(
            [("company_id", "=", self.branch.id), ("type", "=", "purchase")]
        ).l10n_latam_use_documents = False
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.orders.pricing_bill(KEY, "1-26", DAY)

    def test_undoing_brings_everything_back(self):
        self._send()
        self.orders.pricing_bill(KEY, "1-27", DAY)
        self._pay(amount="100")
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.orders.pricing_cancel(KEY)
        state = self.orders.pricing_undo_payment(KEY, 1)
        self.assertEqual((state["owed"], state["payments"][0]["undone"], self._caja()), ("121.00", True, "0.00"))
        self.assertEqual(self._pay(position=2)["owed"], "0.00")
        self.orders.pricing_undo_payment(KEY, 2)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.orders.pricing_undo_bill(KEY, "1-72")  # not one of its invoices
        for number in ("1-27", "00001-00000027"):  # as it was typed, and again
            self.assertEqual(self.orders.pricing_undo_bill(KEY, number)["bills"], [])
        self.assertEqual(self.orders.pricing_bill(KEY, "1-27", DAY)["owed"], "121.00")  # the same number again
        self.orders.pricing_undo_bill(KEY, "00001-00000027")
        self.assertEqual(self.orders.pricing_cancel(KEY)["state"], "cancel")
        self.assertEqual(set(self._order().picking_ids.mapped("state")), {"cancel"})

    def test_an_order_cancelled_before_it_arrived_never_enters(self):
        for _again in range(2):
            self.assertEqual(self.orders.pricing_cancel("TEST-LATE"), {"state": "absent"})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._send(key="TEST-LATE")
        self.assertFalse(self._order("TEST-LATE"))

    def test_an_order_deleted_in_odoo_is_not_made_again(self):
        self._send()
        self._order().button_cancel()
        self._order().unlink()
        with self.assertRaisesRegex(UserError, "borró"), self.env.cr.savepoint():
            self._send()

    def test_an_order_forgotten_by_a_reinstall_is_not_made_again(self):
        self._send()
        self._pay()
        order = self._order()
        # What is left after uninstalling and installing again.
        self.env["pricing.purchase.key"].sudo().search([]).unlink()
        order.pricing_payment_ids.write({"pricing_order_id": False, "pricing_position": 0})
        order.write({"pricing_key": False, "pricing_fingerprint": False})
        for call in (self._send, self._pay, lambda: self.orders.pricing_cancel(KEY)):
            with self.assertRaisesRegex(UserError, order.name), self.env.cr.savepoint():
                call()
        self.assertEqual(self.env["purchase.order"].search_count([("origin", "=", KEY)]), 1)

    def test_an_invoice_in_draft_stops_another_one(self):
        self._send()
        self.orders.pricing_bill(KEY, "1-29", DAY)
        self._order()._pricing_bills().button_draft()
        for call in (
            lambda: self.orders.pricing_bill(KEY, "1-30", DAY),
            lambda: self.orders.pricing_undo_bill(KEY, "1-29"),
            lambda: self.orders.pricing_cancel(KEY),
        ):
            with self.assertRaisesRegex(UserError, "borrador"), self.env.cr.savepoint():
                call()

    def test_a_balance_is_in_the_currency_of_its_caja(self):
        usd = self.env.ref("base.USD")
        usd.active = True
        dollars = self.env["account.journal"].create(
            {
                "name": "Demo USD",
                "code": "DEMOU",
                "type": "cash",
                "company_id": self.branch.id,
                "currency_id": usd.id,
            }
        )
        other = self.company_data["default_account_expense"]
        self.env["account.move"].create(
            {
                "journal_id": dollars.id,
                "date": DAY,
                "line_ids": [
                    (0, 0, {"account_id": account.id, "currency_id": usd.id, "amount_currency": amount, "balance": pesos})
                    for account, amount, pesos in ((dollars.default_account_id, 10, 14500), (other, -10, -14500))
                ],
            }
        ).action_post()
        found = next(s for s in self.orders.pricing_sources() if s["id"] == dollars.id)
        self.assertEqual((found["currency"], found["balance"]), ("USD", "10.00"))

    def test_what_is_touched_by_hand_in_odoo(self):
        self._send()
        self._pay(amount="100")
        order = self._order()
        order.pricing_payment_ids.action_draft()
        for position in (1, 2):  # it could be posted again, and be paid twice
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self._pay(position=position, amount="100")
        order.pricing_payment_ids.action_post()
        order.button_cancel()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.orders.pricing_cancel(KEY)  # it has a payment
        self.assertTrue(self.orders.pricing_undo_payment(KEY, 1)["payments"][0]["undone"])
        self.assertEqual((self.orders.pricing_cancel(KEY)["state"], self._caja()), ("cancel", "0.00"))

    def test_each_thing_is_of_the_person_who_did_it(self):
        self._send()
        others = self.orders.with_user(self.other)
        self.assertEqual(others.pricing_send(KEY, "a", {"lines": [1]})["name"], self._order().name)  # it was there
        others.pricing_bill(KEY, "1-32", DAY)
        self._pay()
        order = self._order()
        self.assertEqual(
            [order.create_uid, order._pricing_bills().create_uid, order.pricing_payment_ids.create_uid],
            [self.user, self.other, self.user],
        )

    def test_the_group_gives_no_right_of_its_own(self):
        self._send()
        self.orders.pricing_bill(KEY, "1-33", DAY)
        self._pay()
        without = self._person("pbp_without", "base.group_user")
        with self.assertRaises(AccessError):
            self.orders.with_user(without).pricing_read([KEY])
        self.assertEqual(self.user.company_ids, self.main)
        for model in ("purchase.order", "account.move", "account.payment", "account.journal", "stock.picking"):
            for right in ("read", "write", "create", "unlink"):
                mine, usual = (self.env[model].with_user(who).has_access(right) for who in (self.user, without))
                self.assertEqual(mine, usual, (model, right))
                self.assertFalse(mine and right != "read", (model, right))
        # Not even asking for the branch by hand.
        with self.assertRaises(AccessError):
            self.orders.with_context(allowed_company_ids=self.branch.ids).search([])

    def test_only_in_the_branch_that_is_written(self):
        self._send()
        parameters = self.env["ir.config_parameter"]
        gone = self.env["res.company"].search([], order="id desc", limit=1).id + 1000
        for value in (False, "", "x", "0", "-1", str(self.main.id), str(gone)):
            parameters.set_param(BRANCH, value)
            for call in (self._send, self._pay, self.orders.pricing_sources, lambda: self.orders.pricing_read([KEY])):
                with self.assertRaisesRegex(UserError, "sucursal"), self.env.cr.savepoint():
                    call()
        with self.assertRaises(AccessError):
            parameters.with_user(self.user).set_param(BRANCH, str(self.branch.id))
        sister = self.env["res.company"].create(
            {"name": "Demo sister", "parent_id": self.main.id, "country_id": self.main.country_id.id}
        )
        parameters.set_param(BRANCH, str(sister.id))
        sister.active = False
        # No savepoint: it would save what Odoo has pending of a company this test's user can't touch once archived.
        with self.assertRaisesRegex(UserError, "sucursal"):
            self.orders.pricing_sources()
        sister.active = True
        self.assertEqual(self.orders.pricing_read([KEY]), {})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self._pay()

    def test_the_main_company_does_not_see_it(self):
        self._send()
        self.orders.pricing_bill(KEY, "1-28", DAY)
        self._pay()
        invoicing = new_test_user(
            self.env,
            login="pbp_invoicing",
            groups="base.group_user,account.group_account_invoice",
            company_id=self.main.id,
            company_ids=[(6, 0, self.main.ids)],
        )
        order = self._order()
        for records in (order._pricing_bills(), order.pricing_payment_ids):
            self.assertFalse(records.with_user(invoicing).search([("id", "in", records.ids)]))
