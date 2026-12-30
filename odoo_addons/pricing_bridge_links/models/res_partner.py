import logging

from odoo import _, api, fields, models
from markupsafe import Markup
from odoo.exceptions import AccessError, RedirectWarning, UserError
from psycopg2 import DataError, IntegrityError

from .. import customers

_logger = logging.getLogger(__name__)

LOADER_GROUP = "pricing_bridge_links.group_customer_loader"
NEW_CUSTOMER_GROUP = "pricing_bridge_links.group_new_customers"
EDIT_GROUP = "pricing_bridge_links.group_edit_customers"
EDITED_FIELDS = ("name", "email", "phone", "street", "city", "zip")
NEW_CUSTOMER_FIELDS = ("name", "ref", "email", "phone", "street", "city", "zip")
# Only Pricing says who cannot be invoiced and which contacts a load made.
PRICING_FIELDS = ("pricing_block", customers.CREATED)
LOADED_FIELDS = (
    "name",
    "ref",
    "email",
    "phone",
    "street",
    "city",
    "zip",
    "active",
    "vat",
    "l10n_latam_identification_type_id",
    "l10n_ar_afip_responsibility_type_id",
    "pricing_block",
)
QUIET = {
    "tracking_disable": True,
    "mail_create_nolog": True,
    "mail_create_nosubscribe": True,
    "mail_notrack": True,
    "active_test": False,
}


class ResPartner(models.Model):
    """The Pricing customer number on its Odoo contact (cargador-clientes S5, S7), and the load of all of them.

    Pricing creates each new customer in GBP first and then here, with the SAME number in `pricing_cust_id` and in
    the native Internal Reference (`ref`). Only `pricing_cust_id` is unique: it is the key Pricing searches by.
    """

    _inherit = "res.partner"

    pricing_cust_id = fields.Integer("Pricing customer", index=True, copy=False)
    pricing_block = fields.Char("Why Pricing does not invoice it", copy=False)
    pricing_load_created = fields.Boolean("Created by Pricing's load of customers", copy=False)

    def init(self):
        super().init()
        # One contact per Pricing customer; the contacts without one (NULL, or 0 once written empty) are many.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS res_partner_pricing_cust_id_uniq"
            " ON res_partner (pricing_cust_id) WHERE pricing_cust_id > 0"
        )
        self.env.cr.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
        if not self.env.cr.fetchone():
            _logger.warning("pg_trgm is not installed: searching a contact will be slow with all the customers")
            return
        for query in customers.text_indexes():
            self.env.cr.execute(query)

    @api.model_create_multi
    def create(self, vals_list):
        if self._pricing_is_person():
            asked = {f for f in PRICING_FIELDS if f"default_{f}" in self.env.context or any(f in v for v in vals_list)}
            self._pricing_log_left_out(asked)
            # Written empty, and not only left out: Odoo fills what is missing with the caller's default values.
            vals_list = [{**vals, **dict.fromkeys(PRICING_FIELDS, False)} for vals in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        """A person is refused a change of the block. Otherwise the fields of Pricing stay as they are and the rest is
        written: merging contacts fills the empty fields of the one that stays with those of its duplicate."""
        asked = vals.keys() & set(PRICING_FIELDS)
        if asked and self._pricing_is_person():
            block = vals.get("pricing_block") or False
            if "pricing_block" in asked and any(c.pricing_block and c.pricing_block != block for c in self):
                raise AccessError(_("Only Pricing says when this customer can be invoiced."))
            self._pricing_log_left_out(asked)
            vals = {name: value for name, value in vals.items() if name not in asked}
        return super().write(vals)

    def _pricing_is_person(self):
        return not self.env.su and not self.env.user.has_group(LOADER_GROUP)

    def _pricing_log_left_out(self, names):
        if names:
            _logger.info("res.partner %s: only Pricing sets %s, left out", self.ids, ", ".join(sorted(names)))

    def _pricing_block_text(self):
        """Why this contact, or the company it belongs to, cannot be invoiced; empty when it can."""
        self.ensure_one()
        code = self.pricing_block or self.commercial_partner_id.pricing_block
        return customers.BLOCKS.get(code, code) if code else ""

    @api.model
    def _pricing_check_loader(self):
        if not self.env.user.has_group(LOADER_GROUP):
            raise AccessError(_("Only Pricing's own user loads customers."))

    @api.model
    def _pricing_with_user(self, contact_ids):
        """Which of these contacts have an Odoo user, internal or portal; an archived one can be activated again."""
        users = self.env["res.users"].sudo().with_context(active_test=False)
        return set(users.search([("partner_id", "in", list(contact_ids))]).partner_id.ids)

    @api.model
    def pricing_load_customers(self, batch):
        """Up to 200 customers, each with `pricing_cust_id` and the fields to keep equal. Safe to repeat. Returns one
        answer per customer, in order: `{pricing_cust_id, id, created, changed, loaded}` or `{pricing_cust_id, error}`. The
        email of a contact with an Odoo user is not changed, and its answer has `kept: ["email"]`."""
        self._pricing_check_loader()
        try:
            customers.check(batch, [name for name in LOADED_FIELDS if name in self._fields])
        except customers.BadBatch as error:
            raise UserError(str(error)) from error
        contacts = self.with_context(**QUIET)
        names = sorted({name for customer in batch for name in customer})

        def read(numbers):
            found = contacts.search([("pricing_cust_id", "in", numbers)])
            return {row["pricing_cust_id"]: row for row in found.read([*names, customers.CREATED], load=None)}

        def write(contact_id, values, has_user):
            contact = contacts.browse(contact_id)
            # Odoo lets only who manages the users change the contact of an internal one, for its email: that is never here.
            # Refused, it would stop the whole load.
            (contact.sudo() if has_user else contact).write(values)

        return customers.load(
            batch,
            read,
            lambda new: contacts.create(new).ids,
            write,
            self._pricing_with_user,
            self.env.cr.savepoint,
            (UserError, RedirectWarning, IntegrityError, DataError),
            AccessError,
        )

    @api.model
    def pricing_new_customer(self, values):
        """The id of the contact with this `pricing_cust_id`, archived too: the one there is, as it is, or a new one with
        these `values`. Safe to repeat. The caller needs no right over contacts, only the group; the contact is theirs."""
        if not self.env.user.has_group(NEW_CUSTOMER_GROUP):
            raise AccessError("Tu usuario de Odoo no tiene habilitada el alta de clientes de Pricing.")
        try:
            customers.check([values], NEW_CUSTOMER_FIELDS)
        except customers.BadBatch as error:
            raise UserError(str(error)) from error
        contacts = self.sudo().with_context(dict(QUIET))  # and nothing of the caller's
        contact = contacts.search([("pricing_cust_id", "=", values["pricing_cust_id"])], limit=1)
        return (contact or contacts.create(values)).id

    @api.model
    def pricing_edit_customer(self, pricing_cust_id, values):
        """Leave the contact of this customer, archived too, with these `values`, and a note of what changed in the name of
        the caller, that notifies nobody. Safe to repeat. Answers `{changed, kept}`: whether something changed, and, as in
        the load, what was not changed because the contact has an Odoo user: an administrator does it, in Odoo. The caller needs no right over
        contacts, only the group."""
        if not self.env.user.has_group(EDIT_GROUP):
            raise AccessError("Tu usuario de Odoo no tiene habilitado editar clientes de Pricing.")
        if not isinstance(values, dict) or customers.NUMBER in values:
            raise UserError("the values of a customer are a dictionary of its data, without its number")
        try:
            customers.check([{**values, customers.NUMBER: pricing_cust_id}], EDITED_FIELDS)
        except customers.BadBatch as error:
            raise UserError(str(error)) from error
        contacts = self.sudo().with_context(dict(QUIET, lang=self.env.user.lang))  # and nothing of the caller's
        contact = contacts.search([(customers.NUMBER, "=", pricing_cust_id)], limit=1)
        if not contact:
            raise UserError("Este cliente de Pricing todavía no tiene un contacto en Odoo.")
        before = contact.read(list(EDITED_FIELDS))[0]
        changed = customers.changes(before, values)
        kept = [name for name in customers.ACCESS if name in changed] if self._pricing_with_user(contact.ids) else []
        changed = {name: value for name, value in changed.items() if name not in kept}
        if not changed:
            return {"changed": False, "kept": kept}
        contact.write(changed)
        labels = contact.fields_get(list(changed), ["string"])
        line = Markup("<li>%s: %s → %s</li>")
        rows = [line % (labels[n]["string"], before[n] or "-", value or "-") for n, value in changed.items()]
        contact._message_log(body=Markup("<ul>%s</ul>") % Markup("").join(rows))
        return {"changed": True, "kept": kept}

    @api.model
    def pricing_unload_customers(self, pairs):
        """Undo a load: `[pricing_cust_id, contact id]` of up to 200 contacts IT created. Deletes the ones nobody used
        and archives the rest. Returns `{pricing_cust_id, result}`: `deleted`, `archived`, `missing` or `kept` (Odoo
        refuses to archive it: a person signs in with it)."""
        self._pricing_check_loader()
        if len(pairs) > customers.MAX_BATCH:
            raise UserError(_("A batch has at most %s customers.", customers.MAX_BATCH))
        self.env.flush_all()
        contacts = self.with_context(**QUIET)
        found = {c.id: c for c in contacts.search([("id", "in", [contact_id for _number, contact_id in pairs])])}
        # The number has to be the same one: an id alone could be another contact's after a restore.
        mine = {n: found[i] for n, i in pairs if i in found and found[i].pricing_cust_id == n}
        used = customers.in_use(self.env.cr, [c.id for c in mine.values()])
        results = []
        for number, _contact_id in pairs:
            contact = mine.get(number)
            if contact is None:
                results.append({"pricing_cust_id": number, "result": "missing"})
                continue
            result = "archived" if contact.id in used else "deleted"
            if result == "deleted":
                try:
                    with self.env.cr.savepoint():
                        contact.unlink()
                except (UserError, IntegrityError):
                    result = "archived"
            if result == "archived":
                try:
                    with self.env.cr.savepoint():
                        contact.active = False
                        self.env.flush_all()
                except (UserError, RedirectWarning, IntegrityError):
                    result = "kept"
            results.append({"pricing_cust_id": number, "result": result})
        return results
