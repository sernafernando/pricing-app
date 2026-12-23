from odoo import fields, models

from ..arca import ABSENT, ISSUED, NOT_ISSUED, OPEN, REJECTED


class PricingAfipRequest(models.Model):
    """One request for a CAE, written in its own transaction before it is sent: a rollback must not erase it."""

    _name = "pricing.afip.request"
    _description = "Request sent to ARCA for a CAE"
    _order = "id"

    # Not many2one: a foreign key would wait for the invoice's row, which the sending transaction holds.
    move_id = fields.Integer("Invoice id", required=True, index=True)
    journal_id = fields.Integer("Journal id", required=True)
    doc_type = fields.Char("Document type", required=True)
    number = fields.Integer(required=True)
    receiver_type = fields.Integer()
    receiver = fields.Float("Receiver document", digits=(20, 0))
    date = fields.Char("Voucher date")
    currency = fields.Char()
    total = fields.Float(digits=(16, 2))
    net = fields.Float(digits=(16, 2))
    vat = fields.Float(digits=(16, 2))
    message = fields.Text()
    state = fields.Selection(
        [
            (OPEN, "Not answered"),
            (ABSENT, "Not answered, number still free"),
            (ISSUED, "Issued"),
            (REJECTED, "Rejected"),
            (NOT_ISSUED, "Not issued"),
        ],
        required=True,
        default=OPEN,
        index=True,
    )
