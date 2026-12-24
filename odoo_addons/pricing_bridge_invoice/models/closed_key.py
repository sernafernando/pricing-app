from odoo import fields, models


class PricingClosedKey(models.Model):
    """A key that Pricing closed because its invoice was not issued. There may be no draft with it: one that arrives
    later is refused. Only `account.move.pricing_cerrar` writes here, and nothing removes it."""

    _name = "pricing.closed.key"
    _description = "Pricing key closed without an invoice"
    _rec_name = "clave"

    clave = fields.Char("Pricing key", required=True, readonly=True)
    # Not many2one, as in `pricing.afip.request`: the draft may be deleted, and the key stays closed.
    move_id = fields.Integer("Invoice id", readonly=True)
    note = fields.Text("What was found", required=True, readonly=True)

    _sql_constraints = [("clave_uniq", "unique (clave)", "This key is already closed.")]
