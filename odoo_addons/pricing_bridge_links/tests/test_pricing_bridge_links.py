"""Links from Odoo tasks and calendar events to a Pricing customer and employee file
(odoo-calendario-tareas §8.2 and §10). Every name, login and id here is INVENTED."""

from datetime import datetime, timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger
from psycopg2 import IntegrityError

LINK_FIELDS = ("pricing_cust_id", "pricing_legajo_id", "pricing_ref")


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestPricingBridgeLinks(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login="pbl_user", groups="base.group_user,project.group_project_user")
        cls.project = cls.env["project.project"].create({"name": "Demo project", "privacy_visibility": "employees"})
        cls.tasks = cls.env["project.task"].with_user(cls.user)
        cls.events = cls.env["calendar.event"].with_user(cls.user)

    def _task(self, **links):
        return self.tasks.create({"name": "Demo task", "project_id": self.project.id, **links})

    def _event(self, **links):
        start = datetime(2026, 12, 10, 10, 0)
        return self.events.create({"name": "Demo event", "start": start, "stop": start + timedelta(hours=1), **links})

    def _check_record(self, make, model):
        record = make(pricing_cust_id=101, pricing_legajo_id=202, pricing_ref="PED-0001")
        record.invalidate_recordset()
        self.assertEqual(
            record.read(list(LINK_FIELDS))[0],
            {"id": record.id, "pricing_cust_id": 101, "pricing_legajo_id": 202, "pricing_ref": "PED-0001"},
        )

        record.write({"pricing_cust_id": 102, "pricing_legajo_id": 203, "pricing_ref": "PED-0002"})
        record.invalidate_recordset()
        self.assertEqual((record.pricing_cust_id, record.pricing_legajo_id, record.pricing_ref), (102, 203, "PED-0002"))

        other = make(pricing_cust_id=999, pricing_legajo_id=888)
        self.assertEqual(model.search([("pricing_cust_id", "=", 102)]), record)
        self.assertEqual(model.search([("pricing_legajo_id", "=", 203)]), record)
        self.assertEqual(model.search([("pricing_cust_id", "=", 999)]), other)
        self.assertFalse(model.search([("pricing_cust_id", "=", 12345)]))

    def test_project_user_sets_reads_writes_and_searches_task_links(self):
        self._check_record(self._task, self.tasks)

    def test_project_user_sets_reads_writes_and_searches_event_links(self):
        self._check_record(self._event, self.events)

    def test_copy_does_not_copy_the_links(self):
        for record in (
            self._task(pricing_cust_id=101, pricing_legajo_id=202, pricing_ref="PED-0001"),
            self._event(pricing_cust_id=101, pricing_legajo_id=202, pricing_ref="PED-0001"),
        ):
            duplicate = record.copy()
            self.assertEqual(
                (duplicate.pricing_cust_id, duplicate.pricing_legajo_id, duplicate.pricing_ref),
                (0, 0, False),
                record._name,
            )

    def test_link_ids_are_indexed_and_not_copied(self):
        for model in ("project.task", "calendar.event"):
            fields = self.env[model]._fields
            for name in ("pricing_cust_id", "pricing_legajo_id"):
                self.assertEqual(fields[name].type, "integer", f"{model}.{name}")
                self.assertTrue(fields[name].index, f"{model}.{name}")
            self.assertEqual(fields["pricing_ref"].type, "char", model)
            for name in LINK_FIELDS:
                self.assertFalse(fields[name].copy, f"{model}.{name}")


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestPricingEdicion(TransactionCase):
    """The organizer's choice of who may edit a Pricing event (owner 10/12) is only stored here: the Pricing app
    enforces it in its own API. Odoo keeps its native rules ("no vamos a cambiar como funciona odoo")."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.organizer = new_test_user(cls.env, login="pbl_organizer", groups="base.group_user")
        cls.attendee = new_test_user(cls.env, login="pbl_attendee", groups="base.group_user")
        cls.outsider = new_test_user(cls.env, login="pbl_outsider", groups="base.group_user")

    def _event(self, edicion="organizador"):
        start = datetime(2026, 12, 10, 10, 0)
        return (
            self.env["calendar.event"]
            .with_user(self.organizer)
            .create(
                {
                    "name": "Demo meeting",
                    "start": start,
                    "stop": start + timedelta(hours=1),
                    "partner_ids": [(6, 0, [self.organizer.partner_id.id, self.attendee.partner_id.id])],
                    "pricing_edicion": edicion,
                }
            )
        )

    def _as(self, user, event):
        return event.with_user(user)

    def test_the_choice_is_stored_read_and_searched(self):
        for edicion in ("organizador", "invitados", False):
            event = self._event(edicion)
            event.invalidate_recordset()
            self.assertEqual(self._as(self.attendee, event).read(["pricing_edicion"])[0]["pricing_edicion"], edicion)
        self._as(self.organizer, event).write({"pricing_edicion": "invitados"})
        self.assertEqual(event.pricing_edicion, "invitados")
        self.assertIn(event, self.env["calendar.event"].search([("pricing_edicion", "=", "invitados")]))

    def test_odoo_keeps_its_native_rules_whatever_the_choice(self):
        # owner 10/12: the addon never restricts Odoo; Pricing enforces the choice only in its own API
        for edicion in ("organizador", "invitados"):
            event = self._event(edicion)
            for user in (self.attendee, self.outsider):
                self._as(user, event).write({"name": f"Changed by {user.login}"})
                self.assertEqual(event.name, f"Changed by {user.login}")
            self._as(self.attendee, event).write({"active": False})
            self.assertFalse(event.active)
            event.sudo().write({"active": True})
            self._as(self.outsider, event).unlink()
            self.assertFalse(event.exists())

    def test_attendees_keep_answering_the_invitation(self):
        event = self._event()
        mine = event.attendee_ids.filtered(lambda a: a.partner_id == self.attendee.partner_id)
        mine.with_user(self.attendee).do_accept()
        self.assertEqual(mine.state, "accepted")
        self._as(self.attendee, event).change_attendee_status("declined", "self_only")
        self.assertEqual(mine.state, "declined")
        mine.with_user(self.attendee).do_tentative()
        self.assertEqual(mine.state, "tentative")

    def test_reminders_run_on_pricing_events(self):
        alarm = self.env["calendar.alarm"].create(
            {"name": "Demo reminder", "alarm_type": "notification", "duration": 15, "interval": "minutes"}
        )
        event = self._event()
        self._as(self.organizer, event).write({"alarm_ids": [(6, 0, [alarm.id])]})
        self.env["calendar.alarm_manager"].with_user(self.attendee).get_next_notif()
        self.env["calendar.alarm_manager"]._send_reminder()

    def test_the_setting_is_not_copied(self):
        self.assertFalse(self.env["calendar.event"]._fields["pricing_edicion"].copy)


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestBirthdayTag(TransactionCase):
    """The "Cumpleaños" tag the Pricing system user puts on birthday events (L-cumple). Only data: Odoo's own calendar
    shows those public events to every internal user, and its native tag filter hides them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tag = cls.env.ref("pricing_bridge_links.calendar_event_type_cumpleanos")
        cls.system = new_test_user(cls.env, login="pbl_system", groups="base.group_user")
        cls.colleague = new_test_user(cls.env, login="pbl_colleague", groups="base.group_user")

    def test_the_tag_is_shipped_and_any_user_finds_it_by_name(self):
        self.assertEqual(self.tag.name, "Cumpleaños")
        found = self.env["calendar.event.type"].with_user(self.colleague).search([("name", "=", "Cumpleaños")])
        self.assertEqual(found, self.tag)

    def test_a_public_birthday_without_attendees_is_seen_by_everyone_and_filtered_by_tag(self):
        event = (
            self.env["calendar.event"]
            .with_user(self.system)
            .with_context(no_mail_to_attendees=True)
            .create(
                {
                    "name": "Cumpleaños: Demo Persona",
                    "allday": True,
                    "start_date": "2026-12-10",
                    "stop_date": "2026-12-10",
                    "privacy": "public",
                    "show_as": "free",
                    "partner_ids": [(6, 0, [])],
                    "categ_ids": [(6, 0, [self.tag.id])],
                    "pricing_legajo_id": 909,
                }
            )
        )
        self.assertFalse(event.partner_ids)
        seen = self.env["calendar.event"].with_user(self.colleague)
        self.assertIn(event, seen.search([("categ_ids", "in", [self.tag.id])]))
        self.assertNotIn(event, seen.search([("categ_ids", "not in", [self.tag.id])]))
        self.assertEqual(seen.browse(event.id).read(["name"])[0]["name"], "Cumpleaños: Demo Persona")


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestPartnerCustomerNumber(TransactionCase):
    """Each new Pricing customer is an Odoo contact with the SAME number as in GBP, in pricing_cust_id and in the
    native Internal Reference (cargador-clientes S7). Only pricing_cust_id is unique."""

    def _partner(self, **values):
        return self.env["res.partner"].create({"name": "Demo Cliente", **values})

    def test_the_number_is_stored_read_and_searched_next_to_the_internal_reference(self):
        partner = self._partner(pricing_cust_id=427001, ref="427001")
        partner.invalidate_recordset()
        self.assertEqual(
            partner.read(["pricing_cust_id", "ref"])[0], {"id": partner.id, "pricing_cust_id": 427001, "ref": "427001"}
        )
        self.assertEqual(self.env["res.partner"].search([("pricing_cust_id", "=", 427001)]), partner)
        self.assertEqual(self.env["res.partner"].search([("ref", "=", "427001")]), partner)

    def test_two_contacts_never_share_a_pricing_customer_number(self):
        self._partner(pricing_cust_id=427002)
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self._partner(pricing_cust_id=427002)

    def test_many_contacts_have_no_pricing_customer_number(self):
        self._partner()
        self._partner()
        self._partner(pricing_cust_id=0)
        self._partner(pricing_cust_id=0)
        self._partner(pricing_cust_id=False)

    def test_the_number_is_indexed_and_not_copied(self):
        field = self.env["res.partner"]._fields["pricing_cust_id"]
        self.assertEqual(field.type, "integer")
        self.assertTrue(field.index)
        self.assertFalse(field.copy)
        self.assertEqual(self._partner(pricing_cust_id=427003).copy().pricing_cust_id, 0)


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestLoadCustomers(TransactionCase):
    """The rules one by one are in Pricing's `backend/tests/services/odoo/test_odoo_clientes_addon*.py`; here, that
    Odoo is wired to them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = "base.group_user,base.group_partner_manager"
        cls.loader = new_test_user(
            cls.env, login="pbl_loader", groups=f"{groups},pricing_bridge_links.group_customer_loader"
        )
        cls.person = new_test_user(cls.env, login="pbl_person", groups=groups)
        cls.manager = new_test_user(cls.env, login="pbl_manager", groups=f"{groups},base.group_system")
        cls.partners = cls.env["res.partner"].with_user(cls.loader)

    def _customer(self, number, **values):
        return {"pricing_cust_id": number, "name": f"Demo {number}", "ref": str(number), "active": True, **values}

    def _contact(self, number):
        return self.env["res.partner"].with_context(active_test=False).search([("pricing_cust_id", "=", number)])

    def test_creates_updates_and_repeats_without_changing_anything(self):
        batch = [self._customer(900001, email="demo@example.com"), self._customer(900002, active=False)]
        first = self.partners.pricing_load_customers(batch)
        self.assertEqual([r["created"] for r in first], [True, True])
        self.assertFalse(self._contact(900002).active)
        self.assertFalse(self._contact(900001).message_ids)
        self.assertFalse(self._contact(900001).message_follower_ids)
        again = self.partners.pricing_load_customers(batch)
        self.assertEqual(
            [(r["id"], r["created"], r["changed"]) for r in again], [(r["id"], False, False) for r in first]
        )
        batch[1].update(active=True, pricing_block="no_document")
        self.assertEqual([r["changed"] for r in self.partners.pricing_load_customers(batch)], [False, True])
        self.assertTrue(self._contact(900002).active)
        self.assertIn("no document", self._contact(900002)._pricing_block_text())

    def test_a_refused_customer_does_not_stop_the_others(self):
        batch = [self._customer(900001), self._customer(900002, name=False), self._customer(900003)]
        with mute_logger("odoo.sql_db"):
            results = self.partners.pricing_load_customers(batch)
        self.assertEqual(["error" in r for r in results], [False, True, False])
        self.assertTrue(self._contact(900003))

    def test_the_email_of_a_contact_with_a_user_stays(self):
        """Odoo resets the password of an account by the email of its contact."""
        numbers = {"base.group_user": 900001, "base.group_portal": 900002}
        batch = [self._customer(n, email="own@example.com") for n in (*numbers.values(), 900003)]
        self.partners.pricing_load_customers(batch)
        for group, number in numbers.items():
            user = new_test_user(self.env, login=f"pbl_{number}", groups=group, partner_id=self._contact(number).id)
            user.partner_id.email = "own@example.com"
        user.active = False  # it can be activated again
        for customer in batch:
            customer.update(email="other@example.com", city="Rosario")
        results = self.partners.pricing_load_customers(batch)
        self.assertEqual([r.get("kept") for r in results], [["email"], ["email"], None])
        contacts = [self._contact(customer["pricing_cust_id"]) for customer in batch]
        self.assertEqual([c.email for c in contacts], ["own@example.com", "own@example.com", "other@example.com"])
        self.assertEqual({c.city for c in contacts}, {"Rosario"})

    def test_a_contact_with_an_internal_user_does_not_stop_the_others(self):
        """Odoo lets only who manages the users change it, and that refusal would stop the whole load."""
        self.partners.pricing_load_customers([self._customer(900001), self._customer(900002)])
        new_test_user(self.env, login="pbl_staff", groups="base.group_user", partner_id=self._contact(900001).id)
        batch = [self._customer(900001, pricing_block="no_document"), self._customer(900002, city="Rosario")]
        self.assertEqual([r.get("changed") for r in self.partners.pricing_load_customers(batch)], [True, True])
        self.assertEqual(self._contact(900001).pricing_block, "no_document")
        self.assertEqual(self._contact(900002).city, "Rosario")

    def test_only_the_loader_group(self):
        for method, argument in (("pricing_load_customers", []), ("pricing_unload_customers", [])):
            with self.assertRaises(AccessError):
                getattr(self.env["res.partner"].with_user(self.person), method)(argument)

    def test_undoing_deletes_what_nobody_used_and_archives_the_rest(self):
        results = self.partners.pricing_load_customers([self._customer(n) for n in (900001, 900002, 900003)])
        ids = {r["pricing_cust_id"]: r["id"] for r in results}
        self.env["res.partner"].create({"name": "Demo child", "parent_id": ids[900002]})
        undone = self.partners.pricing_unload_customers([*map(list, ids.items()), [900004, ids[900003]]])
        self.assertEqual([r["result"] for r in undone], ["deleted", "archived", "deleted", "missing"])
        self.assertFalse(self._contact(900001))
        self.assertFalse(self._contact(900002).active)

    def test_undoing_keeps_a_contact_somebody_signs_in_with(self):
        (result,) = self.partners.pricing_load_customers([self._customer(900001)])
        contact = self._contact(900001)
        self.env["res.users"].create({"name": "Demo", "login": "pbl_customer", "partner_id": contact.id})
        undone = self.partners.pricing_unload_customers([[900001, result["id"]]])
        self.assertEqual([r["result"] for r in undone], ["kept"])
        self.assertTrue(contact.active)

    def test_only_pricing_says_who_cannot_be_invoiced(self):
        self.partners.pricing_load_customers([self._customer(900001, pricing_block="no_document")])
        contact = self._contact(900001).with_user(self.person)
        contact.name = "Demo renamed"
        with self.assertRaises(AccessError):
            contact.pricing_block = False

    def test_merging_a_duplicate_leaves_the_block_of_the_contact_that_stays(self):
        by_hand = self.env["res.partner"].with_user(self.person).create({"name": "Demo", "pricing_load_created": True})
        self.assertFalse(by_hand.pricing_load_created)
        defaults = {"default_pricing_block": "no_document", "default_pricing_load_created": True}
        by_api = self.env["res.partner"].with_user(self.person).with_context(**defaults).create({"name": "Demo"})
        self.assertEqual((by_api.pricing_block, by_api.pricing_load_created), (False, False))
        blocked = {"pricing_block": "no_document", "pricing_load_created": True}
        # What each one has: the contact that stays, and its duplicate.
        cases = (blocked, {}), ({}, blocked), ({"pricing_block": "bad_document"}, blocked)
        for user in (self.person, self.manager):
            for stays, goes in cases:
                with self.subTest(user=user.login, stays=stays, goes=goes):
                    self._check_merge(user, stays, goes)

    def _check_merge(self, user, stays, goes):
        """With the button of Odoo's own screen, which reads and writes both contacts as the person who merges."""
        good, duplicate = self.env["res.partner"].create(
            [{"name": "Demo", **stays}, {"name": "Demo duplicate", "function": "Demo role", **goes}]
        )
        wizard = self.env["base.partner.merge.automatic.wizard"].with_user(user)
        wizard.create(
            {"state": "selection", "partner_ids": [(6, 0, [good.id, duplicate.id])], "dst_partner_id": good.id}
        ).action_merge()
        self.assertFalse(duplicate.exists())
        self.assertEqual((good.name, good.function), ("Demo", "Demo role"))  # it was merged, not only left alone
        self.assertEqual(
            (good.pricing_block, good.pricing_load_created),
            (stays.get("pricing_block", False), stays.get("pricing_load_created", False)),
        )

    def test_the_contact_search_has_its_text_indexes(self):
        self.env.cr.execute("SELECT indexname FROM pg_indexes WHERE indexname LIKE 'res_partner_pricing_%_trgm'")
        self.assertEqual(self.env.cr.rowcount, 5)


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestProductNumber(TransactionCase):
    """The keys Pricing finds its products and categories by (odoo-roadmap P3)."""

    def _product(self, **values):
        return self.env["product.product"].create({"name": "Demo producto", **values})

    def test_a_product_keeps_its_number(self):
        product = self._product(pricing_item_id=900001)
        product.invalidate_recordset()
        self.assertEqual(product.pricing_item_id, 900001)
        self.assertEqual(self.env["product.product"].search([("pricing_item_id", "=", 900001)]), product)

    def test_two_products_never_share_a_number_even_archived(self):
        self._product(pricing_item_id=900002).product_tmpl_id.active = False
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            self._product(pricing_item_id=900002)

    def test_many_products_have_no_number_and_a_copy_takes_none(self):
        self._product()
        self._product(pricing_item_id=0)
        self._product(pricing_item_id=0)
        self.assertEqual(self._product(pricing_item_id=900003).copy().pricing_item_id, 0)

    def test_archiving_and_restoring_the_template_carries_its_only_variant(self):
        product = self._product(pricing_item_id=900004)
        product.product_tmpl_id.write({"active": False})
        self.assertFalse(product.active)
        product.product_tmpl_id.write({"active": True})
        self.assertTrue(product.active)
        self.assertEqual(product.product_tmpl_id.with_context(active_test=False).product_variant_ids, product)

    def test_two_categories_never_share_a_key(self):
        categories = self.env["product.category"]
        categories.create([{"name": "Demo A"}, {"name": "Demo B"}, {"name": "Demo C", "pricing_clave": "C900"}])
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), self.cr.savepoint():
            categories.create({"name": "Demo D", "pricing_clave": "C900"})


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestNewCustomer(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = "base.group_user,pricing_bridge_links.group_new_customers"
        cls.person = new_test_user(cls.env, login="pbl_new", groups=groups)
        cls.other = new_test_user(cls.env, login="pbl_new_2", groups=groups)
        cls.outsider = new_test_user(cls.env, login="pbl_outsider", groups="base.group_user")

    def _new(self, user=None, **values):
        contacts = self.env["res.partner"].with_user(user or self.person)
        return contacts.pricing_new_customer({"pricing_cust_id": 900101, "name": "Demo", "ref": "900101", **values})

    def test_a_person_without_rights_over_contacts_adds_a_customer_once(self):
        with self.assertRaises(AccessError):
            self.env["res.partner"].with_user(self.person).create({"name": "Demo"})
        contact = self.env["res.partner"].browse(self._new(email="demo@example.com"))
        self.assertEqual((contact.pricing_cust_id, contact.ref, contact.email), (900101, "900101", "demo@example.com"))
        self.assertEqual((contact.create_uid, contact.pricing_load_created), (self.person, False))
        self.assertFalse(contact.message_ids)
        self.assertFalse(contact.message_follower_ids)
        # Repeated, by somebody else and once archived: the same one, as it was.
        self.assertEqual(self._new(self.other, name="Another name"), contact.id)
        contact.active = False
        self.assertEqual((self._new(), contact.name), (contact.id, "Demo"))

    def test_only_its_group(self):
        with self.assertRaisesRegex(AccessError, "alta de clientes"):
            self._new(self.outsider)

    def test_only_the_data_of_a_new_customer(self):
        for wrong in ({"pricing_block": "no_document"}, {"user_ids": []}, {"pricing_cust_id": 0}, {"vat": "1"}):
            with self.subTest(wrong=wrong), self.assertRaises(UserError):
                self._new(**wrong)

    def test_what_comes_in_the_context_of_a_call_is_not_used(self):
        """Odoo fills what is missing in a new record with the `default_...` of whoever calls."""
        user = (0, 0, {"login": "pbl_injected", "name": "Demo"})
        mine = {"default_user_ids": [user], "default_comment": "Demo", "default_pricing_block": "no_document"}
        contacts = self.env(user=self.person, context=mine)["res.partner"]
        contact = self.env["res.partner"].browse(
            contacts.pricing_new_customer({"pricing_cust_id": 900101, "name": "Demo"})
        )
        self.assertEqual((contact.comment, contact.pricing_block), (False, False))
        self.assertFalse(contact.user_ids | self.env["res.users"].search([("login", "=", "pbl_injected")]))


@tagged("post_install", "-at_install", "pricing_bridge_links")
class TestEditCustomer(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = "base.group_user,pricing_bridge_links.group_edit_customers"
        cls.person = new_test_user(cls.env, login="pbl_edit", groups=groups)
        cls.outsider = new_test_user(
            cls.env, login="pbl_edit_no", groups="base.group_user,pricing_bridge_links.group_new_customers"
        )
        cls.contact = cls.env["res.partner"].create(
            {"name": "Demo", "pricing_cust_id": 900201, "email": "demo@example.com", "street": "Demo 1"}
        )

    def _edit(self, values, user=None, number=900201):
        return self.env["res.partner"].with_user(user or self.person).pricing_edit_customer(number, values)

    def test_a_person_without_rights_over_contacts_changes_it_in_their_name(self):
        with self.assertRaises(AccessError):
            self.contact.with_user(self.person).write({"name": "Other"})
        history, mails = self.contact.message_ids, self.env["mail.mail"].search_count([])
        self.assertTrue(self._edit({"name": "Demo <b>two</b>", "email": False, "street": "Demo 1"})["changed"])
        self.assertEqual(
            (self.contact.name, self.contact.email, self.contact.street), ("Demo <b>two</b>", False, "Demo 1")
        )
        self.assertEqual(self.contact.write_uid, self.person)
        note = self.contact.message_ids - history
        self.assertEqual((len(note), note.author_id), (1, self.person.partner_id))
        self.assertIn("Demo → Demo &lt;b&gt;two&lt;/b&gt;", note.body)
        self.assertIn("demo@example.com → -", note.body)
        self.assertNotIn("Demo 1", note.body)
        self.assertFalse(note.notification_ids)
        self.assertEqual(self.env["mail.mail"].search_count([]), mails)
        # Repeated, and archived: nothing changes and there is no second note.
        self.contact.active = False
        history = self.contact.message_ids
        self.assertFalse(self._edit({"name": "Demo <b>two</b>", "email": ""})["changed"])
        self.assertEqual(self.contact.message_ids, history)
        # Only one field, still archived: it changes, and the rest stays.
        self.assertTrue(self._edit({"phone": "11 0000-0000"})["changed"])
        self.assertEqual(
            (self.contact.phone, self.contact.name, self.contact.street, self.contact.active),
            ("11 0000-0000", "Demo <b>two</b>", "Demo 1", False),
        )
        self.assertEqual(len(self.contact.message_ids - history), 1)

    def test_nobody_gets_an_account_by_changing_its_email(self):
        """As in the load: the rest changes, the email does not."""
        for group in ("base.group_portal", "base.group_user"):
            contact = self.contact.copy({"pricing_cust_id": 900210 + len(group)})
            user = new_test_user(self.env, login=f"pbl_{group}", groups=group, partner_id=contact.id)
            contact.email = "own@example.com"
            for active, city in ((True, "Rosario"), (False, "Funes")):
                user.active = active
                with self.subTest(group=group, active=active):
                    answer = self._edit({"email": "other@example.com", "city": city}, number=contact.pricing_cust_id)
                    self.assertEqual(answer, {"changed": True, "kept": ["email"]})
                    self.assertEqual((contact.email, contact.city), ("own@example.com", city))
            contact.email = "other@example.com"  # an administrator
            answer = self._edit({"email": "other@example.com"}, number=contact.pricing_cust_id)
            self.assertEqual(answer, {"changed": False, "kept": []})

    def test_only_its_group(self):
        with self.assertRaisesRegex(AccessError, "editar clientes"):
            self._edit({"name": "Other"}, self.outsider)
        self.assertEqual(self.contact.name, "Demo")

    def test_only_those_fields_of_a_customer_that_is_there(self):
        for wrong in (
            {"pricing_block": "x"},
            {"vat": "1"},
            {"ref": "1"},
            {"active": False},
            {"user_ids": []},
            {"pricing_cust_id": 900201, "name": "Other"},
            ["name"],
        ):
            with self.subTest(wrong=wrong), self.assertRaises(UserError):
                self._edit(wrong)
        for number in (900202, 0, False, "900201"):
            with self.subTest(number=number), self.assertRaises(UserError):
                self._edit({"name": "Other"}, number=number)
        self.assertEqual(self.contact.name, "Demo")
