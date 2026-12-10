"""Links from Odoo tasks and calendar events to a Pricing customer and employee file
(odoo-calendario-tareas §8.2 and §10). Every name, login and id here is INVENTED."""

from datetime import datetime, timedelta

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
