"""Links from Odoo tasks and calendar events to a Pricing customer and employee file
(odoo-calendario-tareas §8.2 and §10). Every name, login and id here is INVENTED."""

from datetime import datetime, timedelta

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase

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
                (duplicate.pricing_cust_id, duplicate.pricing_legajo_id, duplicate.pricing_ref), (0, 0, False), record._name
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
    """The organizer chooses whether attendees may edit a Pricing event (owner 10/12). Users act with their own key,
    so Odoo enforces it; attendees always keep answering the invitation."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.organizer = new_test_user(cls.env, login="pbl_organizer", groups="base.group_user")
        cls.attendee = new_test_user(cls.env, login="pbl_attendee", groups="base.group_user")
        cls.outsider = new_test_user(cls.env, login="pbl_outsider", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="pbl_admin", groups="base.group_user,base.group_system")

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

    def test_only_the_organizer_edits_or_deletes_by_default(self):
        event = self._event()
        for user in (self.attendee, self.outsider):
            with self.assertRaises(AccessError):
                self._as(user, event).write({"name": "Changed"})
            with self.assertRaises(AccessError):
                self._as(user, event).unlink()
        self._as(self.organizer, event).write({"name": "Changed by the organizer"})
        self.assertEqual(event.name, "Changed by the organizer")
        self._as(self.organizer, event).unlink()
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

    def test_with_attendees_allowed_they_edit_but_never_delete_or_change_the_setting(self):
        event = self._event("invitados")
        self._as(self.attendee, event).write({"name": "Changed by an attendee"})
        self.assertEqual(event.name, "Changed by an attendee")
        with self.assertRaises(AccessError):
            self._as(self.attendee, event).unlink()
        with self.assertRaises(AccessError):
            self._as(self.attendee, event).write({"pricing_edicion": "organizador"})
        with self.assertRaises(AccessError):
            self._as(self.attendee, event).write({"user_id": self.attendee.id})
        self.assertEqual(event.user_id, self.organizer)
        with self.assertRaises(AccessError):
            self._as(self.attendee, event).write({"active": False})
        self.assertTrue(event.active)
        with self.assertRaises(AccessError):
            self._as(self.outsider, event).write({"name": "Not invited"})
        self._as(self.organizer, event).write({"pricing_edicion": "organizador"})
        with self.assertRaises(AccessError):
            self._as(self.attendee, event).write({"name": "Again"})

    def test_events_not_made_by_pricing_keep_odoo_rules(self):
        event = self._event(edicion=False)
        self._as(self.outsider, event).write({"name": "Odoo lets any employee edit it"})
        self.assertEqual(event.name, "Odoo lets any employee edit it")

    def test_settings_admins_and_sudo_runs_pass(self):
        event = self._event()
        self._as(self.admin, event).write({"name": "Fixed by an admin"})
        event.with_user(self.attendee).sudo().write({"name": "Odoo's own sudo run"})
        self.assertEqual(event.name, "Odoo's own sudo run")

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
