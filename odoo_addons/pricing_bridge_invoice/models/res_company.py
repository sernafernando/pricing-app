from odoo import _, api, models
from odoo.exceptions import UserError

from .. import arca

# The switch that lets invoices go to production. It does not exist until the owner decides it: see the README.
SWITCH = "pricing_bridge_invoice.environment"


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _pricing_arca(self):
        """Which ARCA invoices go to, read now. Raises when it is not certain (see `arca.environment`)."""
        params = self.env["ir.config_parameter"].sudo()
        try:
            return arca.environment(params.get_param("afip.ws.env.type"), params.get_param(SWITCH))
        except arca.WrongEnvironment as error:
            raise UserError(_("Nothing was sent to ARCA: %s", error)) from error

    def get_connection(self, afip_ws):
        # Before BCentral logs in: it takes production when its parameter is missing or misspelled.
        if afip_ws in arca.INVOICE_SERVICES:
            self._pricing_arca()
        return super().get_connection(afip_ws)
