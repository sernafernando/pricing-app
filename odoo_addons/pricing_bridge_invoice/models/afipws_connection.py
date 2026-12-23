from odoo import _, models
from odoo.exceptions import UserError

from .. import arca


class AfipwsConnection(models.Model):
    _inherit = "afipws.connection"

    def connect(self):
        if self.afip_ws in arca.INVOICE_SERVICES:
            try:
                arca.check_connection(self.company_id._pricing_arca(), self.type, self.afip_ws_url)
            except arca.WrongEnvironment as error:
                raise UserError(_("Nothing was sent to ARCA: %s", error)) from error
        ws = super().connect()
        move_id = self.env.context.get("pricing_afip_move")
        if move_id and self.afip_ws == "wsfe":
            self.env["account.move"].browse(move_id)._pricing_guard(ws)
        return ws
