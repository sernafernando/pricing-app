"""The Pricing bridge: the Pricing app creates each person's Odoo user ("twin") and that user's OWN API key, so the
person uses Odoo from the Pricing app under their own name (odoo-calendario-tareas L4), with no manual step per user
(L3).

Odoo mints an API key only for the CALLING user (`res.users.apikeys._generate` writes `self.env.user`), the UI wizard
asks that user's password (`check_identity`), and private methods cannot be called over RPC. So the key is minted here,
as the twin: `with_user(twin).sudo()._generate(...)`.

Who may call: members of `pricing_bridge.group_key_issuer` only. What they may touch: the twins (users with a
`pricing_user_id`), never an admin, a key issuer or a user the bridge does not manage. The plaintext key is returned
once, to the caller, and never logged or stored here (Odoo keeps only its hash)."""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

KEY_NAME = "pricing"
ISSUER_GROUP = "pricing_bridge.group_key_issuer"
ALLOWED_GROUPS_PARAM = "pricing_bridge.allowed_groups"
BASE_GROUP = "base.group_user"
# Never given to a twin and never touched by the bridge, even if an admin lists them as allowed.
FORBIDDEN_GROUPS = ("base.group_system", "base.group_erp_manager", ISSUER_GROUP)
MIN_DAYS, MAX_DAYS = 1, 365


class ResUsers(models.Model):
    _inherit = "res.users"

    pricing_user_id = fields.Integer(
        "Pricing user id", copy=False, readonly=True, help="Set by the Pricing bridge: this user is a Pricing user's twin."
    )

    def init(self):
        super().init()
        # One twin per Pricing user; the users without one (NULL) are many.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS res_users_pricing_user_id_uniq"
            " ON res_users (pricing_user_id) WHERE pricing_user_id IS NOT NULL"
        )

    # -- guards ------------------------------------------------------------------------------------------------------

    def _pricing_check_caller(self):
        if not self.env.user.has_group(ISSUER_GROUP):
            raise AccessError(_("Only members of “Pricing: issue API keys” may call the Pricing bridge."))

    @api.model
    def _pricing_forbidden_groups(self):
        groups = self.env["res.groups"]
        for xmlid in FORBIDDEN_GROUPS:
            groups |= self.env.ref(xmlid, raise_if_not_found=False) or self.env["res.groups"]
        return groups

    def _pricing_check_target(self):
        """The bridge never touches the caller, the superuser, an admin or a key issuer -- whatever an admin did to the
        twin by hand in Odoo."""
        self.ensure_one()
        if self.id == self.env.uid or self._is_superuser() or self.sudo().groups_id & self._pricing_forbidden_groups():
            raise AccessError(_("The Pricing bridge does not manage this user."))

    @api.model
    def _pricing_id(self, pricing_user_id):
        if isinstance(pricing_user_id, bool) or not isinstance(pricing_user_id, int) or pricing_user_id <= 0:
            raise ValidationError(_("The Pricing user id must be a positive integer."))
        return pricing_user_id

    @api.model
    def _pricing_twin(self, pricing_user_id, missing_ok=False):
        twin = (
            self.sudo()
            .with_context(active_test=False)
            .search([("pricing_user_id", "=", self._pricing_id(pricing_user_id))], limit=1)
        )
        if not twin:
            if missing_ok:
                return twin
            raise UserError(_("No Odoo user for Pricing user %s.", pricing_user_id))
        twin._pricing_check_target()
        return twin

    @api.model
    def _pricing_groups(self, group_xmlids):
        param = self.env["ir.config_parameter"].sudo().get_param(ALLOWED_GROUPS_PARAM) or ""
        allowed = {BASE_GROUP} | {xmlid.strip() for xmlid in param.split(",") if xmlid.strip()}
        forbidden = self._pricing_forbidden_groups()
        groups = self.env["res.groups"]
        for xmlid in dict.fromkeys([BASE_GROUP, *(group_xmlids or [])]):
            if xmlid in FORBIDDEN_GROUPS or xmlid not in allowed:
                raise AccessError(_("The Pricing bridge may not give the group %s.", xmlid))
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if not group or group._name != "res.groups":
                raise ValidationError(_("Unknown group %s.", xmlid))
            groups |= group
        # A listed group must not bring an admin group in through its implied groups either.
        if (groups | groups.trans_implied_ids) & forbidden:
            raise AccessError(_("The Pricing bridge may not give admin rights."))
        return groups

    def _pricing_remove_keys(self, only_pricing=True):
        self.ensure_one()
        domain = [("user_id", "=", self.id)]
        if only_pricing:
            domain.append(("name", "=", KEY_NAME))
        keys = self.env["res.users.apikeys"].sudo().search(domain)
        count = len(keys)
        keys._remove()
        if count:
            # `res.users.check` caches each (uid, key) pair it accepted, and removing a key does not clear that
            # cache: without this, a removed key keeps working on RPC calls (in every worker) until something else
            # clears it.
            self.env.registry.clear_cache()
        return count

    # -- the bridge (RPC) --------------------------------------------------------------------------------------------

    @api.model
    def pricing_upsert_user(self, pricing_user_id, login, name, email=None, group_xmlids=None):
        """Creates or updates (and reactivates) the twin of a Pricing user: an internal user with NO password (it
        cannot log into Odoo's UI or app; it is used with its API key only) and the allowed groups. Returns its id."""
        self._pricing_check_caller()
        pricing_user_id = self._pricing_id(pricing_user_id)
        if not (isinstance(login, str) and login.strip() and isinstance(name, str) and name.strip()):
            raise ValidationError(_("A login and a name are required."))
        login = login.strip()
        groups = self._pricing_groups(group_xmlids)
        users = self.sudo().with_context(active_test=False, no_reset_password=True)
        twin = users.search([("pricing_user_id", "=", pricing_user_id)], limit=1)
        if twin:
            twin._pricing_check_target()
        taken = users.search([("login", "=", login)], limit=1)
        if taken and taken != twin:
            raise UserError(_("The login %s belongs to another Odoo user.", login))
        values = {
            "login": login,
            "name": name.strip(),
            "email": email or False,
            "active": True,
            "groups_id": [fields.Command.set(groups.ids)],
        }
        if twin:
            twin.write(values)
        else:
            twin = users.create({**values, "pricing_user_id": pricing_user_id})
        twin._pricing_check_target()
        _logger.info("Pricing bridge: twin #%s of Pricing user %s upserted", twin.id, pricing_user_id)
        return twin.id

    @api.model
    def pricing_issue_key(self, pricing_user_id, days=90):
        """Mints the twin's own API key (any previous Pricing key of it is removed first) valid for `days` (1-365).
        Returns {"key": plaintext, "expiration": "YYYY-MM-DD HH:MM:SS" UTC}, once: Odoo keeps only its hash."""
        self._pricing_check_caller()
        twin = self._pricing_twin(pricing_user_id)
        if not twin.active:
            raise UserError(_("The Odoo user of Pricing user %s is disabled.", pricing_user_id))
        if isinstance(days, bool) or not isinstance(days, int) or not MIN_DAYS <= days <= MAX_DAYS:
            raise ValidationError(_("A key lasts from %(min)s to %(max)s days.", min=MIN_DAYS, max=MAX_DAYS))
        twin._pricing_remove_keys()
        expiration = fields.Datetime.now() + timedelta(days=days)
        key = self.env["res.users.apikeys"].with_user(twin).sudo()._generate(None, KEY_NAME, expiration)
        _logger.info("Pricing bridge: key issued for twin #%s (Pricing user %s)", twin.id, pricing_user_id)
        return {"key": key, "expiration": fields.Datetime.to_string(expiration)}

    @api.model
    def pricing_revoke_keys(self, pricing_user_id):
        """Removes the twin's Pricing keys. Returns how many."""
        self._pricing_check_caller()
        twin = self._pricing_twin(pricing_user_id)
        count = twin._pricing_remove_keys()
        _logger.info("Pricing bridge: %s key(s) revoked for twin #%s", count, twin.id)
        return count

    @api.model
    def pricing_disable_user(self, pricing_user_id):
        """Archives the twin and removes ALL its keys: an archived user's key no longer authenticates anyway.
        Returns False when the Pricing user has no twin (nothing to disable), so the Pricing app's sync is done."""
        self._pricing_check_caller()
        twin = self._pricing_twin(pricing_user_id, missing_ok=True)
        if not twin:
            return False
        twin._pricing_remove_keys(only_pricing=False)
        twin.write({"active": False})
        _logger.info("Pricing bridge: twin #%s (Pricing user %s) disabled", twin.id, pricing_user_id)
        return True

    @api.model
    def pricing_list_users(self):
        """Every twin, for the Pricing app's nightly reconcile. No key material: only when its Pricing key expires."""
        self._pricing_check_caller()
        twins = self.sudo().with_context(active_test=False).search([("pricing_user_id", ">", 0)])
        keys = self.env["res.users.apikeys"].sudo().search([("user_id", "in", twins.ids), ("name", "=", KEY_NAME)])
        expirations = {}
        for key in keys:
            current = expirations.get(key.user_id.id)
            if key.expiration_date and (current is None or key.expiration_date > current):
                expirations[key.user_id.id] = key.expiration_date
        return [
            {
                "pricing_user_id": twin.pricing_user_id,
                "odoo_user_id": twin.id,
                "login": twin.login,
                "active": twin.active,
                "key_expiration": fields.Datetime.to_string(expirations[twin.id]) if twin.id in expirations else False,
            }
            for twin in twins
        ]
