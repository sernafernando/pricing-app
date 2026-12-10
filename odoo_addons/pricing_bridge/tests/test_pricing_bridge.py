"""The Pricing bridge (odoo-calendario-tareas L4: "quiero que cada usuario tenga su api key, para que pueda usar todo
lo de odoo a su nombre"; L3: no manual step per user). Every name, login and id here is INVENTED."""

import xmlrpc.client
from datetime import datetime, timedelta

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import HttpCase, TransactionCase
from odoo.tools import mute_logger

LIST_KEYS = {"pricing_user_id", "odoo_user_id", "login", "active", "key_expiration"}


@tagged("post_install", "-at_install", "pricing_bridge")
class TestPricingBridge(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.issuer = new_test_user(cls.env, login="pb_issuer", groups="base.group_user,pricing_bridge.group_key_issuer")
        cls.plain = new_test_user(cls.env, login="pb_plain", groups="base.group_user")
        cls.bridge = cls.env["res.users"].with_user(cls.issuer)
        cls.api_keys = cls.env["res.users.apikeys"]

    def _twin(self, pricing_user_id=41, login="pricing-41", name="Ana Ejemplo"):
        return self.env["res.users"].browse(self.bridge.pricing_upsert_user(pricing_user_id, login, name, "ana@example.com"))

    def _keys(self, user):
        # `_generate` inserts with raw SQL: read the keys from the table, not from a cached one2many.
        return self.api_keys.sudo().search([("user_id", "=", user.id)])

    def _owner_of(self, key):
        return self.api_keys._check_credentials(scope="rpc", key=key)

    def test_only_key_issuers_may_call_the_bridge(self):
        self._twin()
        outsider = self.env["res.users"].with_user(self.plain)
        calls = [
            lambda: outsider.pricing_upsert_user(42, "pricing-42", "Otro"),
            lambda: outsider.pricing_issue_key(41),
            lambda: outsider.pricing_revoke_keys(41),
            lambda: outsider.pricing_disable_user(41),
            lambda: outsider.pricing_list_users(),
        ]
        for call in calls:
            with self.assertRaises(AccessError):
                call()

    def test_upsert_creates_an_internal_user_without_password_and_is_idempotent(self):
        twin = self._twin()
        self.assertEqual(twin.pricing_user_id, 41)
        self.assertEqual((twin.login, twin.name, twin.email), ("pricing-41", "Ana Ejemplo", "ana@example.com"))
        self.assertTrue(twin.has_group("base.group_user"))
        self.assertFalse(twin.share)
        self.assertFalse(twin.has_group("base.group_system"))
        self.env.cr.execute("SELECT COALESCE(password, '') FROM res_users WHERE id = %s", [twin.id])
        self.assertEqual(self.env.cr.fetchone()[0], "")  # no password: cannot log into Odoo's UI or app
        again = self.bridge.pricing_upsert_user(41, "pricing-41", "Ana María Ejemplo")
        self.assertEqual(again, twin.id)
        self.assertEqual(twin.name, "Ana María Ejemplo")

    def test_upsert_refuses_the_login_of_a_user_it_does_not_manage(self):
        with self.assertRaises(UserError):
            self.bridge.pricing_upsert_user(43, "pb_plain", "Usurpador")
        with self.assertRaises(UserError):
            self.bridge.pricing_upsert_user(44, "admin", "Usurpador")
        self.assertFalse(self.plain.pricing_user_id)

    def test_upsert_gives_only_allow_listed_groups_and_never_admin_ones(self):
        with self.assertRaises(AccessError):
            self.bridge.pricing_upsert_user(45, "pricing-45", "Uno", group_xmlids=["base.group_partner_manager"])
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(
            "pricing_bridge.allowed_groups",
            "base.group_user,base.group_partner_manager,base.group_system,base.group_erp_manager,"
            "pricing_bridge.group_key_issuer",
        )
        for forbidden in ("base.group_system", "base.group_erp_manager", "pricing_bridge.group_key_issuer"):
            with self.assertRaises(AccessError):
                self.bridge.pricing_upsert_user(45, "pricing-45", "Uno", group_xmlids=[forbidden])
        twin = self.env["res.users"].browse(
            self.bridge.pricing_upsert_user(45, "pricing-45", "Uno", group_xmlids=["base.group_partner_manager"])
        )
        self.assertTrue(twin.has_group("base.group_partner_manager"))

    def test_the_issued_key_is_the_twin_s_own_not_the_caller_s(self):
        twin = self._twin()
        issued = self.bridge.pricing_issue_key(41)
        self.assertEqual(set(issued), {"key", "expiration"})
        self.assertEqual(self._owner_of(issued["key"]), twin.id)
        self.assertNotEqual(self._owner_of(issued["key"]), self.issuer.id)
        expiration = datetime.fromisoformat(issued["expiration"])
        self.assertAlmostEqual(expiration, datetime.now() + timedelta(days=90), delta=timedelta(hours=1))
        self.assertEqual(self._keys(twin).mapped("name"), ["pricing"])

    def test_reissuing_kills_the_old_key(self):
        twin = self._twin()
        old = self.bridge.pricing_issue_key(41, days=30)["key"]
        new = self.bridge.pricing_issue_key(41, days=30)["key"]
        self.assertFalse(self._owner_of(old))
        self.assertEqual(self._owner_of(new), twin.id)
        self.assertEqual(len(self._keys(twin)), 1)

    def test_the_key_lifetime_must_be_1_to_365_days(self):
        self._twin()
        for days in (0, -5, 366):
            with self.assertRaises(ValidationError):
                self.bridge.pricing_issue_key(41, days=days)
        self.assertTrue(self.bridge.pricing_issue_key(41, days=365)["key"])

    def test_no_key_for_an_inactive_admin_or_issuer_target(self):
        twin = self._twin()
        self.bridge.pricing_disable_user(41)
        with self.assertRaises(UserError):
            self.bridge.pricing_issue_key(41)
        # An admin gave the twin admin rights by hand in Odoo: the bridge refuses to touch it.
        self._twin()
        twin.sudo().write({"groups_id": [(4, self.env.ref("base.group_system").id)]})
        for call in (
            lambda: self.bridge.pricing_issue_key(41),
            lambda: self.bridge.pricing_revoke_keys(41),
            lambda: self.bridge.pricing_disable_user(41),
            lambda: self.bridge.pricing_upsert_user(41, "pricing-41", "Ana"),
        ):
            with self.assertRaises(AccessError):
                call()
        # The issuer itself is never a target, even if marked as a Pricing user.
        self.issuer.sudo().pricing_user_id = 77
        with self.assertRaises(AccessError):
            self.bridge.pricing_issue_key(77)
        with self.assertRaises(UserError):
            self.bridge.pricing_issue_key(9999)  # no such Pricing user

    def test_revoke_and_disable_kill_the_access(self):
        twin = self._twin()
        key = self.bridge.pricing_issue_key(41)["key"]
        self.assertEqual(self.bridge.pricing_revoke_keys(41), 1)
        self.assertFalse(self._owner_of(key))
        key = self.bridge.pricing_issue_key(41)["key"]
        self.assertTrue(self.bridge.pricing_disable_user(41))
        self.assertFalse(twin.active)
        self.assertFalse(self._owner_of(key))
        self.assertFalse(self._keys(twin))

    def test_disabling_a_pricing_user_without_twin_returns_false(self):
        users = self.env["res.users"].sudo().with_context(active_test=False)
        before = users.search_count([])
        self.assertIs(self.bridge.pricing_disable_user(77), False)
        self.assertEqual(users.search_count([]), before)
        # the other calls still refuse a missing twin
        with self.assertRaises(UserError):
            self.bridge.pricing_issue_key(77)
        with self.assertRaises(UserError):
            self.bridge.pricing_revoke_keys(77)

    def test_upsert_reactivates_a_disabled_twin(self):
        twin = self._twin()
        self.bridge.pricing_disable_user(41)
        self.assertEqual(self.bridge.pricing_upsert_user(41, "pricing-41", "Ana Ejemplo"), twin.id)
        self.assertTrue(twin.active)
        self.assertEqual(self._owner_of(self.bridge.pricing_issue_key(41)["key"]), twin.id)

    def test_the_list_for_the_reconcile_has_no_key_material(self):
        twin = self._twin()
        other = self._twin(46, "pricing-46", "Beto Ejemplo")
        self.bridge.pricing_issue_key(41)
        self.bridge.pricing_disable_user(46)
        rows = {row["pricing_user_id"]: row for row in self.bridge.pricing_list_users()}
        self.assertEqual(set(rows), {41, 46})
        for row in rows.values():
            self.assertEqual(set(row), LIST_KEYS)
        self.assertEqual((rows[41]["odoo_user_id"], rows[41]["active"]), (twin.id, True))
        self.assertTrue(rows[41]["key_expiration"])
        self.assertEqual((rows[46]["odoo_user_id"], rows[46]["active"], rows[46]["key_expiration"]), (other.id, False, False))

    def test_a_pricing_user_has_one_twin(self):
        twin = self._twin()
        # The same Pricing user again updates its twin (even its login), never makes a second one.
        self.assertEqual(self.bridge.pricing_upsert_user(41, "pricing-41-b", "Ana Ejemplo"), twin.id)
        self.assertEqual(twin.login, "pricing-41-b")
        # And the database refuses a second Odoo user with the same Pricing id; users without one are many.
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.env.cr.savepoint():
            self.plain.sudo().write({"pricing_user_id": 41})
            self.env.flush_all()
        self.assertFalse(self.plain.pricing_user_id)

    def test_the_superuser_is_never_a_target(self):
        root = self.env.ref("base.user_root")
        root.sudo().write({"pricing_user_id": 88})
        for call in (
            lambda: self.bridge.pricing_issue_key(88),
            lambda: self.bridge.pricing_revoke_keys(88),
            lambda: self.bridge.pricing_disable_user(88),
            lambda: self.bridge.pricing_upsert_user(88, "pricing-88", "Root"),
        ):
            with self.assertRaises(AccessError):
                call()
        self.assertFalse(self._keys(root))

    def test_an_erp_manager_twin_is_never_touched(self):
        twin = self._twin()
        twin.sudo().write({"groups_id": [(4, self.env.ref("base.group_erp_manager").id)]})
        self.assertFalse(twin.has_group("base.group_system"))  # the Access Rights group alone, not Settings
        for call in (
            lambda: self.bridge.pricing_issue_key(41),
            lambda: self.bridge.pricing_disable_user(41),
            lambda: self.bridge.pricing_upsert_user(41, "pricing-41", "Ana"),
        ):
            with self.assertRaises(AccessError):
                call()
        self.assertTrue(twin.active)

    def test_an_allowed_group_that_implies_admin_rights_is_refused(self):
        escalating = self.env["res.groups"].create(
            {"name": "Ventas con todo", "implied_ids": [(4, self.env.ref("base.group_system").id)]}
        )
        self.env["ir.model.data"].create(
            {"module": "pricing_bridge_test", "name": "group_escalating", "model": "res.groups", "res_id": escalating.id}
        )
        self.env["ir.config_parameter"].sudo().set_param(
            "pricing_bridge.allowed_groups", "base.group_user,pricing_bridge_test.group_escalating"
        )
        with self.assertRaises(AccessError):
            self.bridge.pricing_upsert_user(47, "pricing-47", "Escalador", group_xmlids=["pricing_bridge_test.group_escalating"])
        self.assertFalse(self.env["res.users"].with_context(active_test=False).search([("pricing_user_id", "=", 47)]))

    def test_an_unknown_or_non_group_xmlid_is_refused(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "pricing_bridge.allowed_groups", "base.group_user,pricing_bridge_test.no_such_group,base.main_company"
        )
        for xmlid in ("pricing_bridge_test.no_such_group", "base.main_company"):
            with self.assertRaises(ValidationError):
                self.bridge.pricing_upsert_user(48, "pricing-48", "Uno", group_xmlids=[xmlid])

    def test_the_pricing_user_id_must_be_a_positive_integer(self):
        self._twin()
        for bad in (True, False, 0, -1, "41", 4.1, None):
            with self.assertRaises(ValidationError):
                self.bridge.pricing_upsert_user(bad, "pricing-x", "Uno")
            with self.assertRaises(ValidationError):
                self.bridge.pricing_issue_key(bad)
            with self.assertRaises(ValidationError):
                self.bridge.pricing_disable_user(bad)

    def test_a_login_and_a_name_are_required(self):
        for login, name in (("", "Uno"), ("   ", "Uno"), (None, "Uno"), ("pricing-49", ""), ("pricing-49", "  "), ("pricing-49", None)):
            with self.assertRaises(ValidationError):
                self.bridge.pricing_upsert_user(49, login, name)
        self.assertFalse(self.env["res.users"].with_context(active_test=False).search([("pricing_user_id", "=", 49)]))


@tagged("post_install", "-at_install", "pricing_bridge")
class TestPricingBridgeOverRpc(HttpCase):
    """The way the Pricing app will use it: over RPC, the twin logs in with its login and its own key."""

    def test_the_twin_works_in_odoo_under_its_own_name_with_its_key_until_revoked(self):
        issuer = new_test_user(self.env, login="pb_issuer_rpc", groups="base.group_user,pricing_bridge.group_key_issuer")
        bridge = self.env["res.users"].with_user(issuer)
        twin_id = bridge.pricing_upsert_user(51, "pricing-51", "Carla Ejemplo")
        key = bridge.pricing_issue_key(51)["key"]
        db = self.env.cr.dbname

        self.assertEqual(self.xmlrpc_common.authenticate(db, "pricing-51", key, {}), twin_id)
        # It acts with ITS OWN rights, not the issuer's: a plain internal user may not create contacts...
        with self.assertRaises(xmlrpc.client.Fault), mute_logger("odoo.http"):
            self.xmlrpc_object.execute_kw(db, twin_id, key, "res.partner", "create", [{"name": "Cliente Ejemplo"}])
        # ...and what it may create is its own: Odoo records the twin as the author.
        attachment_id = self.xmlrpc_object.execute_kw(
            db, twin_id, key, "ir.attachment", "create", [{"name": "nota.txt", "raw": "hola"}]
        )
        [attachment] = self.xmlrpc_object.execute_kw(
            db, twin_id, key, "ir.attachment", "read", [[attachment_id]], {"fields": ["create_uid"]}
        )
        self.assertEqual(attachment["create_uid"][0], twin_id)
        self.assertFalse(self.xmlrpc_common.authenticate(db, "pricing-51", "not-the-key", {}))

        # Re-issuing kills the old key for calls too, not only for logins: Odoo caches a checked (uid, key) pair
        # (`res.users.check` is ormcached), so a removed key kept working on execute_kw until that cache was cleared.
        new_key = bridge.pricing_issue_key(51)["key"]
        with self.assertRaises(xmlrpc.client.Fault), mute_logger("odoo.http"):
            self.xmlrpc_object.execute_kw(db, twin_id, key, "ir.attachment", "search_count", [[]])
        self.xmlrpc_object.execute_kw(db, twin_id, new_key, "ir.attachment", "search_count", [[]])

        bridge.pricing_revoke_keys(51)
        self.assertFalse(self.xmlrpc_common.authenticate(db, "pricing-51", new_key, {}))
        with self.assertRaises(xmlrpc.client.Fault), mute_logger("odoo.http"):
            self.xmlrpc_object.execute_kw(db, twin_id, new_key, "ir.attachment", "search_count", [[]])
