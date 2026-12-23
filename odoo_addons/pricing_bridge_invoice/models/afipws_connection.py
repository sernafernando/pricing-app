from odoo import models


class AfipwsConnection(models.Model):
    _inherit = "afipws.connection"

    def connect(self):
        ws = super().connect()
        move_id = self.env.context.get("pricing_afip_move")
        if move_id and self.afip_ws == "wsfe":
            self.env["account.move"].browse(move_id)._pricing_guard(ws)
        return ws
