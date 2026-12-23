import base64
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import qrcode
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .. import arca

# First keys of the advisory locks: one invoice at a time into each ARCA series, and one call at a time per invoice.
SERIES_LOCK = 842170
INVOICE_LOCK = 842171
ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
REQUEST_FIELDS = ("number", "receiver_type", "receiver", "date", "currency", "total", "net", "vat")


class AccountMove(models.Model):
    _inherit = "account.move"

    pricing_clave = fields.Char("Pricing key", copy=False, readonly=True)
    pricing_huella = fields.Char("Pricing content hash", copy=False, readonly=True)
    pricing_cotizacion = fields.Float("Pesos per unit of currency", digits=0, copy=False, readonly=True)

    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS account_move_pricing_clave_uniq "
            "ON account_move (pricing_clave) WHERE pricing_clave IS NOT NULL"
        )

    # --- Foreign currency, two defects of BCentral -----------------------------------------------------------------

    def compute_taxes(self):
        """BCentral takes the VAT in pesos (the line's credit) and its base in the invoice's currency: a USD 121
        invoice at 1200 went out as USD 25,300. Both have to be in the invoice's currency."""
        result = super().compute_taxes()
        if self.state == "draft" and self.move_type in ("out_invoice", "out_refund") and self._pricing_is_foreign():
            for tax in self.move_tax_ids.tax_id:
                rows = self.move_tax_ids.filtered(lambda row, tax=tax: row.tax_id == tax)
                lines = self.line_ids.filtered(lambda line, tax=tax: line.tax_line_id == tax)
                for row, line in zip(rows, lines):
                    row.tax_amount = abs(line.amount_currency)
        return result

    def _pricing_is_foreign(self):
        self.ensure_one()
        return self.currency_id != self.company_id.currency_id

    def _pricing_rate(self):
        """Pesos per unit, what ARCA expects. BCentral sends Odoo's rate, units per peso, rounded to 0.00."""
        self.ensure_one()
        if not self._pricing_is_foreign():
            return None
        return self.pricing_cotizacion or round(1 / self.invoice_currency_rate, 6)

    def _compute_qrcode(self):
        super()._compute_qrcode()
        for move in self.filtered(lambda m: m.fe_qr_url and m._pricing_is_foreign()):
            move.fe_qr_url = arca.qr_with_rate(move.fe_qr_url, move._pricing_rate())
            image = BytesIO()
            qrcode.make(move.fe_qr_url, box_size=10, border=4).save(image, format="PNG")
            move.qr_code = base64.b64encode(image.getvalue())

    def write(self, vals):
        # BCentral overwrites the invoice's rate with today's while asking for the CAE: it would change the entry.
        if self.env.context.get("pricing_afip_move") and "invoice_currency_rate" in vals:
            vals = {name: value for name, value in vals.items() if name != "invoice_currency_rate"}
        return super().write(vals) if vals else True

    # --- One request to ARCA at a time, none lost ------------------------------------------------------------------

    def action_post(self):
        if self.env.context.get("pricing_afip_move"):
            return super().action_post()
        electronic = self.filtered(lambda move: move._pricing_needs_cae())
        others = self - electronic
        result = super(AccountMove, others).action_post() if others else False
        for move in electronic:
            move._pricing_issue()
        return result

    def _pricing_needs_cae(self):
        self.ensure_one()
        journal = self.journal_id
        return (
            self.move_type in ("out_invoice", "out_refund")
            and journal.l10n_ar_afip_pos_system == "RLI_RLM"
            and journal.afip_ws == "wsfe"
            and not self.afip_auth_code
        )

    def _pricing_issue(self):
        self.ensure_one()
        if not self.validation_type:
            # BCentral would post it with a made up CAE.
            raise UserError(_("There is no ARCA certificate for this environment: the invoice was not issued."))
        with self._pricing_series():
            next_number = self._pricing_settle()
            if self.afip_auth_code:
                return  # recovered
            if not self.invoice_date:
                self.invoice_date = self._pricing_today()
            # If another call changed or issued this invoice after this one began, this fails now, before ARCA is
            # asked, and Odoo repeats the call with the current data.
            self.env.flush_all()
            self.env.cr.execute("SELECT afip_auth_code FROM account_move WHERE id = %s FOR UPDATE NOWAIT", (self.id,))
            if self.env.cr.fetchone()[0]:
                self.invalidate_recordset()
                return
            self.with_context(pricing_afip_move=self.id, pricing_afip_number=next_number).action_post()

    @api.model
    def _pricing_today(self):
        return datetime.now(ARGENTINA).date()

    def _pricing_cursor(self):
        """A transaction of its own, committed when it closes."""
        return self.env.registry.cursor()

    def _pricing_enter(self, cr):
        """Whether `cr` got this invoice's series; it is held until `cr` closes."""
        series = self.journal_id.id * 1000 + int(self.l10n_latam_document_type_id.code)
        return self._pricing_lock(cr, INVOICE_LOCK, self.id) and self._pricing_lock(cr, SERIES_LOCK, series)

    @api.model
    def _pricing_lock(self, cr, kind, key):
        cr.execute("SELECT pg_try_advisory_xact_lock(%s, %s)", (kind, key))
        return cr.fetchone()[0]

    def _pricing_outcome(self):
        """See `arca.outcome`. Read in new transactions: this one may have started before the last answer."""
        with self._pricing_cursor() as cr:
            busy = not self._pricing_lock(cr, INVOICE_LOCK, self.id)
            with self._pricing_cursor() as now:
                now.execute("SELECT afip_auth_code FROM account_move WHERE id = %s", (self.id,))
                saved = (now.fetchone() or [None])[0]
                domain = [("move_id", "=", self.id)]
                last = self.env(cr=now)["pricing.afip.request"].sudo().search(domain, order="id desc", limit=1)
                return arca.outcome(saved, busy, last.state), last.message

    @contextmanager
    def _pricing_series(self):
        with self._pricing_cursor() as cr:
            if not self._pricing_enter(cr):
                raise UserError(_("Another invoice of this type is being sent to ARCA. Try again in a moment."))
            yield

    def _pricing_guard(self, ws):
        """Wrap `ws` (see `arca.guard`). Called for every connection made while this invoice is being sent."""
        self.ensure_one()
        base = {
            "move_id": self.id,
            "journal_id": self.journal_id.id,
            "doc_type": self.l10n_latam_document_type_id.code,
        }

        def opening(request):
            with self._pricing_cursor() as cr:
                requests = self.env(cr=cr)["pricing.afip.request"].sudo()
                return requests.create({**base, **request}).id

        def closing(request_id, state, message):
            with self._pricing_cursor() as cr:
                requests = self.env(cr=cr)["pricing.afip.request"].sudo()
                request = requests.browse(request_id)
                request.write({"state": state, "message": message})
                if state == arca.ISSUED:
                    # The number is taken by this one: any earlier request for it was not issued.
                    requests.search(
                        [
                            ("journal_id", "=", request.journal_id),
                            ("doc_type", "=", request.doc_type),
                            ("number", "=", request.number),
                            ("state", "in", arca.PENDING),
                        ]
                    ).write({"state": arca.NOT_ISSUED})

        arca.guard(ws, self._pricing_rate(), self.env.context.get("pricing_afip_number"), opening, closing)

    def _pricing_settle(self):
        """Find out what became of this series' unsettled requests, recovering the issued ones. Returns the number
        that has to be sent next, or None when there was none."""
        self.ensure_one()
        doc_type = self.l10n_latam_document_type_id.code
        # Read in a new transaction: this one may have started before the request was written.
        with self._pricing_cursor() as cr:
            cr.execute(arca.UNSETTLED, (self.journal_id.id, doc_type))
            requests = self.env(cr=cr)["pricing.afip.request"].sudo().browse([row[0] for row in cr.fetchall()])
            pending = requests.read(["move_id", "state", *REQUEST_FIELDS])
        if not pending:
            return None
        ws = self.company_id.get_connection("wsfe").connect()
        try:
            results, next_number = arca.settle(ws, doc_type, self.journal_id.l10n_ar_afip_pos_number, pending)
        except arca.NoAnswer as error:
            raise UserError(
                _("ARCA does not answer whether an earlier invoice was issued; nothing was sent. %s", error)
            ) from error
        for request, state, voucher in results:
            if state == arca.ISSUED:
                holder = self.search([("afip_auth_code", "=", voucher["cae"])], limit=1)
                if not holder:
                    self.browse(request["move_id"])._pricing_recover(voucher)
                elif holder.id != request["move_id"]:
                    state = arca.NOT_ISSUED
            with self._pricing_cursor() as cr:
                self.env(cr=cr)["pricing.afip.request"].sudo().browse(request["id"]).write({"state": state})
        return next_number

    def _pricing_recover(self, voucher):
        """Give this invoice the CAE that ARCA approved and Odoo never got to save."""
        move = self.exists()
        if not move:
            raise UserError(
                _("ARCA issued number %s and its invoice is no longer in Odoo. It needs a person.", voucher["number"])
            )
        was_draft = move.state == "draft"
        if was_draft:
            rate = move.invoice_currency_rate
            move.invoice_date = datetime.strptime(voucher["date"], "%Y%m%d").date()
            move.invoice_currency_rate = rate
        if move.state == "cancel" or move.currency_id.compare_amounts(move.amount_total, voucher["total"]):
            raise UserError(
                _("ARCA issued number %s, but its invoice was changed in Odoo. It needs a person.", voucher["number"])
            )
        due = datetime.strptime(voucher["due"].replace("-", ""), "%Y%m%d").date()
        move.write(
            {
                "afip_auth_mode": "CAE",
                "afip_auth_code": voucher["cae"],
                "afip_auth_code_due": due,
                "afip_result": "A",
                "afip_message": _("Recovered from ARCA: its first answer was lost."),
            }
        )
        if was_draft:
            move.action_post()  # it has its CAE: nothing is asked of ARCA
        number = f"{move.journal_id.l10n_ar_afip_pos_number:05d}-{voucher['number']:08d}"
        move.write({"document_number": number, "name": f"{move.l10n_latam_document_type_id.doc_code_prefix} {number}"})
        # As BCentral after a CAE: what ARCA approved is not undone by a later failure.
        self.env.cr.commit()

    # --- What Pricing calls ----------------------------------------------------------------------------------------

    @api.model
    def _pricing_find(self, clave):
        move = self.search([("pricing_clave", "=", clave)], limit=1) if clave else self.browse()
        if not move:
            raise UserError(_("There is no invoice with the key %s.", clave))
        return move

    @api.model
    def pricing_estado(self, clave):
        """inexistente | borrador | incierta (it may have been issued) | rechazada (by ARCA) | emitida, and its data."""
        move = self.search([("pricing_clave", "=", clave)], limit=1) if clave else self.browse()
        if not move:
            return {"estado": "inexistente"}
        estado, mensaje = ("emitida", None) if move.afip_auth_code else move._pricing_outcome()
        return {
            "estado": estado,
            "id": move.id,
            "huella": move.pricing_huella or None,
            "mensaje": mensaje or None,
            "numero": move.document_number or None,
            "tipo": move.l10n_latam_document_type_id.code or None,
            "letra": move.l10n_latam_document_type_id.l10n_ar_letter or None,
            "fecha": fields.Date.to_string(move.invoice_date) or None,
            "moneda": move.currency_id.name,
            "cotizacion": move._pricing_rate() or 1.0,
            "neto": move.amount_untaxed,
            "total": move.amount_total,
            "cae": move.afip_auth_code or None,
            "cae_vence": fields.Date.to_string(move.afip_auth_code_due) or None,
            "qr": move.fe_qr_url or None,
        }

    @api.model
    def pricing_emitir(self, clave):
        """Send the draft with this key to ARCA, or recover it. Safe to repeat: an issued one is only returned."""
        move = self._pricing_find(clave)
        if not move.afip_auth_code:
            today = self._pricing_today()
            if move.state == "draft" and move.invoice_date != today:
                rate = move.invoice_currency_rate
                move.invoice_date = today
                move.invoice_currency_rate = rate
            move.action_post()
        return self.pricing_estado(clave)

    @api.model
    def pricing_acreditar(self, clave, clave_origen, motivo):
        """The draft credit note, for the whole amount, of an issued invoice. One per invoice. Returns its id."""
        existing = self.search([("pricing_clave", "=", clave)], limit=1)
        origin = self._pricing_find(clave_origen)
        if existing:
            if existing.reversed_entry_id != origin:
                raise UserError(_("The key %s belongs to another document.", clave))
            return existing.id
        if origin.move_type != "out_invoice" or not origin.afip_auth_code:
            raise UserError(_("Only an issued invoice can be credited."))
        if origin.reversal_move_ids.filtered(lambda move: move.state != "cancel"):
            raise UserError(_("The invoice %s already has a credit note.", origin.name))
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=origin.ids)
            .create({"journal_id": origin.journal_id.id, "date": self._pricing_today(), "reason": motivo})
        )
        wizard.refund_moves()
        credit = wizard.new_move_ids
        credit.ensure_one()
        credit.write(
            {
                "pricing_clave": clave,
                "pricing_cotizacion": origin.pricing_cotizacion,
                # BCentral finds the credited invoice by this; Odoo's wizard leaves it empty.
                "invoice_origin": origin.document_number,
            }
        )
        return credit.id

    @api.model
    def pricing_pdf(self, clave):
        """The issued document as a base64 PDF, with its CAE and QR."""
        move = self._pricing_find(clave)
        if not move.afip_auth_code:
            raise UserError(_("The invoice was not issued: it has no PDF."))
        content = self.env["ir.actions.report"]._render_qweb_pdf("account.account_invoices", res_ids=move.ids)[0]
        return base64.b64encode(content).decode()
