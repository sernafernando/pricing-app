from odoo import _, fields, models
from odoo.exceptions import AccessError

from ..arca import ABSENT, ISSUED, NOT_ISSUED, OPEN, REJECTED, SOLVED


class PricingAfipRequest(models.Model):
    """One request for a CAE, written in its own transaction before it is sent: a rollback must not erase it."""

    _name = "pricing.afip.request"
    _description = "Request sent to ARCA for a CAE"
    _order = "id"

    # Not many2one: a foreign key would wait for the invoice's row, which the sending transaction holds.
    move_id = fields.Integer("Invoice id", required=True, index=True)
    journal_id = fields.Integer("Journal id", required=True)
    pos = fields.Integer("Point of sale")
    doc_type = fields.Char("Document type", required=True)
    environment = fields.Char("Which ARCA", required=True)
    partner_id = fields.Integer("Customer id")
    number = fields.Integer(required=True)
    receiver_type = fields.Integer()
    receiver = fields.Float("Receiver document", digits=(20, 0))
    condition = fields.Integer("Receiver VAT condition")
    date = fields.Char("Voucher date")
    currency = fields.Char()
    untaxed = fields.Float("Untaxed amount of the invoice", digits=(16, 2))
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
            (SOLVED, "Solved by a person"),
        ],
        required=True,
        default=OPEN,
        index=True,
    )

    def solve(self, note):
        """Let the series go on after a person found out what happened to these requests (see the README)."""
        if not self.env.su and not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(_("Only an accounting manager can do this."))
        for request in self:
            message = f"{request.message or ''}\n{self.env.user.login}: {note}".strip()
            request.sudo().write({"state": SOLVED, "message": message})
