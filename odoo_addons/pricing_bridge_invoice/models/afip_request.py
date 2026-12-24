from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from ..arca import ABSENT, ISSUED, NOT_ISSUED, OPEN, REJECTED, SOLVED, UNSOLVED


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

    def solve(self, note, issued):
        """Let the series go on after a person found out in ARCA what happened to these requests (see the README).

        `issued` True: ARCA has it, and it stands. Its invoice gets the CAE that ARCA says, so Pricing records it as
        issued; if ARCA does not say so, nothing changes. False: it was not issued, or it was undone in ARCA's own page:
        its sale may be invoiced again. There is no default: the wrong one ends in two invoices, or in none."""
        if not self.env.su and not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(_("Only an accounting manager can do this."))
        if issued not in (True, False) or not (note or "").strip():
            raise UserError(_("Say what was found, and whether ARCA has it issued: True or False."))
        for request in self:
            if request.state not in UNSOLVED:
                raise UserError(_("Request %s is %s: there is nothing to solve.", request.number, request.state))
            # Without its invoice in Odoo there is nothing to give the CAE to: only the note is left.
            move = self.env["account.move"].browse(request.move_id).exists() if issued else None
            if move:
                move._pricing_recover_by_hand(request.sudo())
            found = "not issued" if not issued else "issued" if move else "issued, and its invoice is not in Odoo"
            message = f"{request.message or ''}\n{self.env.user.login}, {found}: {note.strip()}".strip()
            request.sudo().write({"state": ISSUED if move else SOLVED, "message": message})
