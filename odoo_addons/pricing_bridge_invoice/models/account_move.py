import base64
from contextlib import contextmanager
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

import qrcode
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules.module import get_manifest

from .. import arca

# Another version may ask for the CAE some other way, and our protection would be skipped without an error.
TESTED_VERSION = "18.0.1.5.0"
ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
# What an invoice cannot change while ARCA may have approved it.
FROZEN_FIELDS = ("journal_id", "pos", "doc_type", "partner_id", "currency", "untaxed", "total")
REQUEST_FIELDS = ("number", "receiver_type", "receiver", "date", "currency", "total", "net", "vat")
# A person of this group invoices with their own user.
GROUP = "pricing_bridge_invoice.group_invoices"
# The id of the only company they do it in. Not set, or not of an active one: everything is refused.
COMPANY = "pricing_bridge_invoice.company_id"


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

    # --- A key closed from Pricing: nothing creates, posts or sends it any more --------------------------------------

    @api.constrains("pricing_clave")
    def _pricing_check_key(self):
        for move in self:
            move._pricing_refuse_closed()

    def _pricing_refuse_closed(self):
        self.ensure_one()
        if not self.pricing_clave:
            return
        try:
            arca.refuse_closed(self.env.cr, self._pricing_cursor, self.pricing_clave)
        except arca.KeyClosed as error:
            raise UserError(
                _("The invoice %s was closed from Pricing: it is never posted or sent.", self.pricing_clave)
            ) from error
        except arca.KeyBusy as error:
            raise UserError(_("The invoice %s: %s. Try again in a moment.", self.pricing_clave, error)) from error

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
        requests = self.env["pricing.afip.request"].sudo()
        issued = requests.search([("move_id", "in", self.ids), ("state", "=", arca.ISSUED)])
        sent = {request.move_id: request for request in issued}
        for move in self.filtered("fe_qr_url"):
            changes = {"ctz": move._pricing_rate()} if move._pricing_is_foreign() else {}
            if request := sent.get(move.id):
                # The customer's document may have changed since.
                changes.update(tipoDocRec=request.receiver_type, nroDocRec=int(request.receiver))
            if not changes:
                continue
            move.fe_qr_url = arca.qr_with(move.fe_qr_url, **changes)
            image = BytesIO()
            qrcode.make(move.fe_qr_url, box_size=10, border=4).save(image, format="PNG")
            move.qr_code = base64.b64encode(image.getvalue())

    def write(self, vals):
        # BCentral overwrites the invoice's rate with today's while asking for the CAE: it would change the entry.
        if self.env.context.get("pricing_afip_move") and "invoice_currency_rate" in vals:
            vals = {name: value for name, value in vals.items() if name != "invoice_currency_rate"}
        return super().write(vals) if vals else True

    # --- Credit notes: same letter, customer and invoice, never for more than it ------------------------------------

    def get_related_invoices_data(self):
        """BCentral searches the invoice by its number and this note's letter, and sends a period when it finds none."""
        return self.reversed_entry_id or self.debit_origin_id or super().get_related_invoices_data()

    def _pricing_take_credit(self, credit):
        """Reserve this invoice's amount for `credit`: a credit note, or none when it is about to be created."""
        self.ensure_one()
        if credit and credit.currency_id != self.currency_id:
            raise UserError(_("The credit note has to be in its invoice's currency."))
        self.env.flush_all()
        amount = credit.amount_total if credit else self.amount_total
        try:
            arca.take_credit(self.env.cr, self.id, credit.id or 0, amount)
        except (arca.CreditBusy, arca.CreditExceeded) as error:
            raise UserError(_("The invoice %s cannot be credited: %s", self.document_number, error)) from error

    def _pricing_sent(self):
        """The request ARCA approved for this document, or none."""
        self.ensure_one()
        with self._pricing_cursor() as cr:
            requests = self.env(cr=cr)["pricing.afip.request"].sudo()
            found = requests.search([("move_id", "=", self.id), ("state", "=", arca.ISSUED)], order="id desc", limit=1)
            return (found.read(["environment", "doc_type", "number", *REQUEST_FIELDS, "condition"]) or [{}])[0]

    # --- One request to ARCA at a time, none lost ------------------------------------------------------------------

    def action_post(self):
        if self.env.context.get("pricing_afip_move"):
            return super().action_post()
        self._pricing_refuse_elsewhere()
        electronic = self.filtered(lambda move: move._pricing_needs_cae())
        others = self - electronic
        result = super(AccountMove, others).action_post() if others else False
        for move in electronic:
            move._pricing_issue()
        return result

    def _post(self, soft=True):
        # Here and not in `action_post`: Odoo's scheduled posting only comes this way. A credit note is let through, and
        # so is an invoice ARCA already approved: what was issued must be possible to finish and to credit.
        for move in self:
            if not move.afip_auth_code:
                move._pricing_refuse_closed()
            if move.move_type == "out_invoice" and not move.afip_auth_code:
                why = move.partner_id._pricing_block_text() if move.partner_id else ""
                if why:
                    name = move.partner_id.display_name
                    raise UserError(
                        _("%(name)s cannot be invoiced: %(why)s. Correct it in Pricing.", name=name, why=why)
                    )
        return super()._post(soft=soft)

    def do_pyafipws_request_cae(self):
        self._pricing_refuse_elsewhere()
        # It is public in BCentral: called directly, ARCA would issue without the request being written down.
        for move in self.filtered(lambda move: move._pricing_needs_cae()):
            if move.id != self.env.context.get("pricing_afip_move"):
                raise UserError(_("An invoice is only sent to ARCA by posting it."))
        return super().do_pyafipws_request_cae()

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
        environment = self.company_id._pricing_arca()
        version = get_manifest("l10n_ar_afipws_fe").get("version")
        if version != TESTED_VERSION:
            raise UserError(_("Nothing was sent to ARCA: l10n_ar_afipws_fe %s was never tested with this.", version))
        self._compute_validation_type()  # it was stored with the draft, and the environment may have changed
        if not self.validation_type:
            # BCentral would post it with a made up CAE.
            raise UserError(_("There is no ARCA certificate for this environment: the invoice was not issued."))
        with self._pricing_series():
            self._pricing_refuse_closed()  # BCentral asks for the CAE after `_post`, but settling comes before
            # Settling looks at the series this invoice has now: what it was sent as has to be the same one.
            for request in self._pricing_unresolved([environment]):
                if request["state"] == arca.SOLVED:
                    detail = request["message"]
                    raise UserError(_("A person closed this invoice, it is never sent again. Their note: %s", detail))
                self._pricing_check_unchanged(request)
            next_number = self._pricing_settle()
            if self.afip_auth_code:
                return  # recovered
            self._pricing_check_taxes()
            if not self.invoice_date:
                self.invoice_date = self._pricing_today()
            if self.move_type == "out_refund":
                if not self.reversed_entry_id:
                    raise UserError(_("A credit note has to be made from its invoice."))
                self.reversed_entry_id._pricing_take_credit(self)
            # If another call changed or issued this invoice after this one began, this fails now, before ARCA is
            # asked, and Odoo repeats the call with the current data.
            self.env.flush_all()
            self.env.cr.execute("SELECT afip_auth_code FROM account_move WHERE id = %s FOR UPDATE NOWAIT", (self.id,))
            if self.env.cr.fetchone()[0]:
                self.invalidate_recordset()
                return
            self.with_context(pricing_afip_move=self.id, pricing_afip_number=next_number).action_post()

    def _pricing_check_taxes(self):
        """Those of the lines too, also inside a group of taxes: one with no rate may have no entry of its own."""
        taxes = self.invoice_line_ids.tax_ids
        taxes = taxes | taxes.children_tax_ids | self.line_ids.tax_line_id
        for tax in taxes.filtered(lambda tax: tax.amount_type != "group"):
            why = arca.tax_problem(tax.tax_group_id.tax_type, tax.tax_group_id.l10n_ar_vat_afip_code)
            if why:
                raise UserError(_("Nothing was sent to ARCA: the tax %s %s.", tax.name, why))

    @api.model
    def _pricing_today(self):
        return datetime.now(ARGENTINA).date()

    def _pricing_cursor(self):
        """A transaction of its own, committed when it closes."""
        return self.env.registry.cursor()

    def _pricing_enter(self, cr):
        """Whether `cr` got this invoice's series; it is held until `cr` closes."""
        series = self.journal_id.id * 1000 + int(self.l10n_latam_document_type_id.code)
        return arca.lock(cr, arca.INVOICE_LOCK, self.id) and arca.lock(cr, arca.SERIES_LOCK, series)

    def _pricing_outcome(self):
        """See `arca.outcome`; also ARCA's message, and which ARCA was last asked. Read in new
        transactions: this one may have started before the last answer."""
        with self._pricing_cursor() as cr:
            busy = not arca.lock(cr, arca.INVOICE_LOCK, self.id)
            with self._pricing_cursor() as now:
                now.execute("SELECT afip_auth_code FROM account_move WHERE id = %s", (self.id,))
                saved = (now.fetchone() or [None])[0]
                requests = self.env(cr=now)["pricing.afip.request"].sudo()
                requests = requests.search([("move_id", "=", self.id)], order="id desc")
                last = requests[:1]
                # Those of the other ARCA, from before a change of environment, say nothing about this one.
                states = requests.filtered(lambda request: request.environment == last.environment).mapped("state")
                return arca.outcome(saved, busy, states), last.message, last.environment

    # --- Frozen from the moment it is sent until it is known what became of it --------------------------------------

    def _pricing_content(self):
        """See `FROZEN_FIELDS`."""
        self.ensure_one()
        return {
            "journal_id": self.journal_id.id,
            "pos": self.journal_id.l10n_ar_afip_pos_number,
            "doc_type": self.l10n_latam_document_type_id.code,
            "partner_id": self.commercial_partner_id.id,
            "currency": self.currency_id.l10n_ar_afip_code,
            "untaxed": self.amount_untaxed,
            "total": self.amount_total,
        }

    def _pricing_check_unchanged(self, request):
        if arca.changed(request, self._pricing_content()):
            raise UserError(
                _(
                    "The invoice %s was sent to ARCA as type %s, number %s, for %.2f, and it may have been issued. In "
                    "Odoo it was changed since: customer, type, journal, currency or amount. Nothing more is sent until "
                    "it is put back as it was and posted again. If that is not possible, it needs a person.",
                    self.pricing_clave or f"id {self.id}",
                    request["doc_type"],
                    request["number"],
                    request["total"],
                )
            )

    def _pricing_refuse_elsewhere(self):
        """An invoice whose answer is missing cannot go out another way: BCentral moves it to the export journal by
        itself when its customer becomes foreign, and posts it there without looking at what was sent before."""
        for move in self:
            if move.move_type not in ("out_invoice", "out_refund") or move.afip_auth_code or move._pricing_needs_cae():
                continue
            for request in move._pricing_unresolved([arca.HOMOLOGATION, arca.PRODUCTION]):
                move._pricing_check_unchanged(request)
                raise UserError(_("ARCA may have issued this invoice, and its journal does not ask WSFE any more."))

    def _pricing_unresolved(self, environments):
        """This invoice's requests that ARCA may have approved, whatever their series, newest first. Those a person
        solved too: only that person knows whether it was issued."""
        self.ensure_one()
        states = [*arca.PENDING, arca.ISSUED, arca.SOLVED]
        domain = [("move_id", "=", self.id), ("environment", "in", environments), ("state", "in", states)]
        with self._pricing_cursor() as cr:
            requests = self.env(cr=cr)["pricing.afip.request"].sudo().search(domain, order="id desc")
            return requests.read(["number", "state", "message", *FROZEN_FIELDS])

    @api.ondelete(at_uninstall=False)
    def _pricing_unlink_unresolved(self):
        for move in self:
            if move.move_type not in ("out_invoice", "out_refund") or move.afip_auth_code:
                continue
            if move._pricing_unresolved([arca.HOMOLOGATION, arca.PRODUCTION]):
                raise UserError(_("ARCA may have issued this invoice: post it again to find out, do not delete it."))

    @contextmanager
    def _pricing_series(self):
        with self._pricing_cursor() as cr:
            if not self._pricing_enter(cr):
                raise UserError(_("Another invoice of this type is being sent to ARCA. Try again in a moment."))
            yield

    def _pricing_guard(self, ws):
        """Wrap `ws` (see `arca.guard`). Called for every connection made while this invoice is being sent."""
        self.ensure_one()
        base = {"move_id": self.id, "environment": self.company_id._pricing_arca(), **self._pricing_content()}
        origin = self.reversed_entry_id
        sent = origin._pricing_sent() if origin else {}
        if sent.get("environment") != base["environment"]:
            sent = {}

        def checking(invoice):
            receiver = credited = None
            if origin and not sent:
                raise UserError(
                    _(
                        "The invoice %s has no ARCA approval written down here (it is older than this module, or a "
                        "person solved it): its credit note is made in ARCA's own page.",
                        origin.document_number,
                    )
                )
            if sent:
                receiver = (sent["receiver_type"], int(sent["receiver"]))
                pos = origin.journal_id.l10n_ar_afip_pos_number
                credited = {"type": int(sent["doc_type"]), "pos": pos, "number": sent["number"]}
                if sent["condition"]:
                    invoice["condicion_iva_receptor_id"] = sent["condition"]
            try:
                arca.check(invoice, receiver, credited)
            except arca.Mismatch as error:
                raise UserError(_("Nothing was sent to ARCA: %s", error)) from error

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
                            ("environment", "=", request.environment),
                            ("number", "=", request.number),
                            ("state", "in", arca.PENDING),
                        ]
                    ).write({"state": arca.NOT_ISSUED})

        number = self.env.context.get("pricing_afip_number")
        arca.guard(ws, self._pricing_rate(), number, opening, closing, checking)

    def _pricing_settle(self):
        """Find out what became of this series' unsettled requests, recovering the issued ones. Returns the number
        that has to be sent next, or None when there was none."""
        self.ensure_one()
        doc_type = self.l10n_latam_document_type_id.code
        environment = self.company_id._pricing_arca()  # the other ARCA knows nothing of these requests
        # Read in a new transaction: this one may have started before the request was written.
        with self._pricing_cursor() as cr:
            cr.execute(arca.UNSETTLED, (self.journal_id.id, doc_type, environment))
            requests = self.env(cr=cr)["pricing.afip.request"].sudo().browse([row[0] for row in cr.fetchall()])
            pending = requests.read(["move_id", "state", *FROZEN_FIELDS, *REQUEST_FIELDS])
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
                    self.browse(request["move_id"])._pricing_recover(voucher, request)
                elif holder.id != request["move_id"]:
                    state = arca.NOT_ISSUED
            with self._pricing_cursor() as cr:
                # Kept in a name and flushed: Odoo only saves what a living environment holds, and nothing else keeps it.
                record = self.env(cr=cr)["pricing.afip.request"].sudo().browse(request["id"])
                record.write({"state": state})
                record.flush_recordset()
        return next_number

    def _pricing_recover_by_hand(self, record):
        """A person found `record`, a request of this invoice, issued in ARCA. Their word is not enough: ARCA is asked
        for that number, and it has to be what was sent. Also when the invoice was cancelled in Odoo meanwhile."""
        self.ensure_one()
        request = record.read(["environment", "state", *FROZEN_FIELDS, *REQUEST_FIELDS])[0]
        environment = self.company_id._pricing_arca()
        if request["environment"] != environment:
            raise UserError(_("It was sent to the ARCA of %s, and Odoo is in %s.", request["environment"], environment))
        self._pricing_check_unchanged(request)
        number = request["number"]
        with self._pricing_series():
            with self._pricing_cursor() as cr:
                other = arca.rival(cr, self.id, request)
            if other:
                name = self.browse(other).exists().pricing_clave or f"id {other}"
                raise UserError(
                    _(
                        "Number %s was also sent for the invoice %s, and it is not known whose it is. Solve that one first.",
                        number,
                        name,
                    )
                )
            ws = self.company_id.get_connection("wsfe").connect()
            try:
                voucher = arca.voucher(ws, request["doc_type"], request["pos"], number)
            except arca.NoAnswer as error:
                raise UserError(_("ARCA does not say that it issued number %s: %s", number, error)) from error
            if not arca.same(request, voucher):
                raise UserError(_("Number %s is another voucher in ARCA, not this invoice.", number))
            if self.afip_auth_code and self.afip_auth_code != voucher["cae"]:
                raise UserError(_("This invoice already has the CAE %s.", self.afip_auth_code))
            holder = self.search([("afip_auth_code", "=", voucher["cae"])], limit=1)
            if holder and holder != self:
                raise UserError(_("Number %s already belongs to the invoice %s.", number, holder.display_name))
            if not holder:
                if self.state == "cancel":
                    self.button_draft()
                self._pricing_recover(voucher, request)

    def _pricing_recover(self, voucher, request):
        """Give this invoice the CAE that ARCA approved and Odoo never got to save."""
        move = self.exists()
        if not move:
            raise UserError(
                _("ARCA issued number %s and its invoice is no longer in Odoo. It needs a person.", voucher["number"])
            )
        move._pricing_check_unchanged(request)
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
    def _pricing_caller(self):
        """This model as the caller may use it: a person of `GROUP`, with every right in the company of `COMPANY`, and
        what is made is theirs; anybody else, as Pricing's own user, with the rights they have. With every right no rule
        hides an invoice, so a key is found whoever made it."""
        if self.env.su or not self.env.user.has_group(GROUP):
            return self
        number = self.env["ir.config_parameter"].sudo().get_param(COMPANY) or ""
        company = self.env["res.company"].sudo().browse(int(number) if number.isdecimal() else []).exists()
        if not company.active:
            raise UserError("En Odoo falta indicar en qué empresa se hacen las facturas de Pricing.")
        # Nothing of the caller's context goes on: here it says who is sending (`pricing_afip_move`).
        return self.sudo().with_context({"allowed_company_ids": company.ids, "mail_create_nosubscribe": True})

    @api.model
    def _pricing_find(self, clave):
        move = self.search([("pricing_clave", "=", clave)], limit=1) if clave else self.browse()
        if not move:
            raise UserError(_("There is no invoice with the key %s.", clave))
        return move

    def _pricing_same_company(self):
        """These, if a person may act on them: only those of the company of `COMPANY`. Reading them is not refused."""
        if self.env.su and self.company_id - self.env.company:
            raise UserError("Esa factura es de otra empresa.")
        return self

    @api.model
    def pricing_estado(self, clave):
        """inexistente | borrador | incierta (it may have been issued) | rechazada (by ARCA) | emitida, and its data;
        cerrada (`pricing_cerrar`), with or without a draft, and nothing else.
        `ambiente`: which ARCA issued it or was asked; before that, the one that would be, or None if it is not set."""
        self = self._pricing_caller()
        try:
            ambiente = self.env.company._pricing_arca()
        except UserError:
            ambiente = None
        move = self.search([("pricing_clave", "=", clave)], limit=1) if clave else self.browse()
        if clave and not move.afip_auth_code:
            with self._pricing_cursor() as cr:
                if arca.is_closed(cr, clave):
                    return {"estado": arca.CLOSED, "ambiente": ambiente}
        if not move:
            return {"estado": "inexistente", "ambiente": ambiente}
        if move.afip_auth_code:
            estado, mensaje, ambiente = "emitida", None, move._pricing_sent().get("environment")
        else:
            estado, mensaje, asked = move._pricing_outcome()
            if estado == "incierta":
                ambiente = asked or ambiente
        return {
            "estado": estado,
            "ambiente": ambiente,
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
    def pricing_borrador(self, clave, contenido):
        """Make the draft invoice with this key, or put this content in the one that was not issued. Returns
        `pricing_estado`. One that was issued, may have been, or was closed is not touched: its state says so.

        `contenido`: `huella`; the customer (`pricing_cust_id`, and `documento_tipo`, `documento` and `condicion` with
        ARCA's codes, brought up to date in the contact); `punto_venta`, `moneda`, `cotizacion` (pesos per unit),
        `referencia`; and `renglones`: `item_id`, `descripcion`, `cantidad`, `precio`, `descuento` and `iva` (the rate)."""
        self = self._pricing_caller()
        if not clave or not contenido.get("huella") or not contenido.get("renglones"):
            raise UserError("Faltan datos de la factura.")
        self.search([("pricing_clave", "=", clave)])._pricing_same_company()
        estado = self.pricing_estado(clave)
        may_change = estado["estado"] in ("inexistente", "borrador", "rechazada")
        if not may_change or estado.get("huella") == contenido["huella"]:
            return estado
        values = self._pricing_values(clave, contenido)
        if estado["estado"] == "inexistente":
            self.create(values)
        else:
            lines = [(5, 0, 0), *values.pop("invoice_line_ids")]
            self.browse(estado["id"]).write({**values, "invoice_line_ids": lines})
        return self.pricing_estado(clave)

    def _pricing_values(self, clave, content):
        rows = content["renglones"]
        numbers = sorted({row["item_id"] for row in rows})
        products = self.env["product.product"].with_context(active_test=False)
        found = {p.pricing_item_id: p.id for p in products.search([("pricing_item_id", "in", numbers)])}
        if missing := [str(number) for number in numbers if number not in found]:
            raise UserError(f"Productos que no están en Odoo: {', '.join(missing)}")
        taxes = {rate: self._pricing_sale_vat(rate) for rate in {row["iva"] for row in rows}}
        pos = content["punto_venta"]
        journal = [("type", "=", "sale"), ("afip_ws", "=", "wsfe"), ("l10n_ar_afip_pos_number", "=", pos)]
        currency = content["moneda"]
        return {
            "move_type": "out_invoice",
            "journal_id": self._pricing_only("account.journal", journal, f"El punto de venta {pos}").id,
            "partner_id": self._pricing_receiver(content).id,
            "currency_id": self._pricing_only("res.currency", [("name", "=", currency)], f"La moneda {currency}").id,
            "invoice_currency_rate": 1 / content["cotizacion"],
            "pricing_cotizacion": content["cotizacion"],
            "pricing_clave": clave,
            "pricing_huella": content["huella"],
            "ref": content.get("referencia") or False,
            "invoice_line_ids": [
                (
                    0,
                    0,
                    {
                        "product_id": found[row["item_id"]],
                        "name": row["descripcion"],
                        "quantity": row["cantidad"],
                        "price_unit": row["precio"],
                        "discount": row.get("descuento") or 0.0,
                        "tax_ids": [(6, 0, taxes[row["iva"]].ids)],
                    },
                )
                for row in rows
            ],
        }

    def _pricing_only(self, model, domain, what):
        """The only record of the invoice's company, or of none, that matches."""
        records = self.env[model]
        if "company_id" in records._fields:
            domain = [*domain, *records._check_company_domain(self.env.company)]
        found = records.search(domain, limit=2)
        if len(found) != 1:
            raise UserError(f"{what}: {'está repetido' if found else 'no está'} en Odoo")
        return found

    def _pricing_sale_vat(self, rate):
        vat = [("tax_group_id.l10n_ar_vat_afip_code", "in", arca.VAT_RATES), ("amount", "=", rate)]
        sale = [("type_tax_use", "=", "sale"), ("amount_type", "=", "percent")]
        return self._pricing_only("account.tax", [*sale, *vat], f"El IVA de ventas de {rate:g} %")

    def _pricing_receiver(self, content):
        """The customer's contact, with the fiscal data ARCA needs brought up to date."""
        number, kind, condition = content["pricing_cust_id"], content["documento_tipo"], content["condicion"]
        contact = self._pricing_only("res.partner", [("pricing_cust_id", "=", number)], f"El cliente {number}")
        kinds, conditions = "l10n_latam.identification.type", "l10n_ar.afip.responsibility.type"
        values = {
            "l10n_latam_identification_type_id": self._pricing_only(
                kinds, [("l10n_ar_afip_code", "=", kind)], f"El tipo de documento {kind}"
            ).id,
            "vat": content["documento"],
            "l10n_ar_afip_responsibility_type_id": self._pricing_only(
                conditions, [("code", "=", condition)], f"La condición de IVA {condition}"
            ).id,
        }
        if {name: contact[name].id if name != "vat" else contact.vat for name in values} != values:
            contact.write(values)
        return contact

    @api.model
    def pricing_emitir(self, clave, ambiente):
        """Send the draft with this key to ARCA, or recover it. Safe to repeat: an issued one is only returned.
        `ambiente`: the ARCA Pricing expects; with any other nothing is sent."""
        move = self._pricing_caller()._pricing_find(clave)._pricing_same_company()
        if not move.afip_auth_code:
            actual = move.company_id._pricing_arca()
            if ambiente != actual:
                raise UserError(_("Nothing was sent to ARCA: Pricing expects %s and Odoo is in %s.", ambiente, actual))
            today = self._pricing_today()
            if move.state == "draft" and move.invoice_date != today:
                rate = move.invoice_currency_rate
                move.invoice_date = today
                move.invoice_currency_rate = rate
            move.action_post()
        return self.pricing_estado(clave)

    @api.model
    def pricing_cerrar(self, clave, nota):
        """Close this key for good: a person found that its invoice was not issued, or was undone in ARCA's own page.
        Its draft is cancelled, and nothing can create, post or send it later. Safe to repeat.

        Returns `cerrada`, or why nothing was closed: `emitida`, `ocupada` (being created, posted or sent now),
        `incierta` (ARCA may have issued it: somebody has to `solve` its request here first) or `publicada` (posted
        without a CAE)."""
        self = self._pricing_caller()
        self.check_access("write")
        if not clave or not (nota or "").strip():
            raise UserError(_("To close an invoice, say which one and what was found."))
        self.search([("pricing_clave", "=", clave)])._pricing_same_company()
        self.env.flush_all()
        answer, move_id = arca.may_close(self.env.cr, self._pricing_cursor, clave)
        if answer != arca.FREE:
            return answer
        if move_id:
            # Changed since this call began: this fails, and Odoo repeats the call with the current data.
            self.env.cr.execute("SELECT 1 FROM account_move WHERE id = %s FOR UPDATE NOWAIT", (move_id,))
            if not self.env.cr.fetchone():
                return arca.BUSY  # created since this call began
            move = self.browse(move_id)
            if move.state != "cancel":
                # A draft credit note would keep its invoice from being credited again.
                move.button_cancel()
        self.env["pricing.closed.key"].sudo().create({"clave": clave, "move_id": move_id or 0, "note": nota.strip()})
        return arca.CLOSED

    @api.model
    def pricing_acreditar(self, clave, clave_origen, motivo):
        """The draft credit note, for the whole amount, of an issued invoice. One per invoice. Returns its id."""
        self = self._pricing_caller()
        existing = self.search([("pricing_clave", "=", clave)], limit=1)
        origin = self._pricing_find(clave_origen)
        (existing | origin)._pricing_same_company()
        if existing:
            if existing.reversed_entry_id != origin:
                raise UserError(_("The key %s belongs to another document.", clave))
            return existing.id
        if origin.move_type != "out_invoice" or not origin.afip_auth_code:
            raise UserError(_("Only an issued invoice can be credited."))
        sent = origin._pricing_sent()
        if sent.get("environment") != origin.company_id._pricing_arca():
            raise UserError(_("The invoice %s was not issued by the ARCA in use now.", origin.name))
        # Two calls at once: the second waits for nothing, it fails or it sees the first one's credit note.
        origin._pricing_take_credit(self.browse())
        doc_type = self.env["l10n_latam.document.type"].search(
            [("code", "=", str(arca.credit_note_of(int(sent["doc_type"])))), ("country_id.code", "=", "AR")], limit=1
        )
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
                # Odoo takes the letter from the customer's data of today, not from the invoice.
                "l10n_latam_document_type_id": doc_type.id,
                "invoice_origin": origin.document_number,
            }
        )
        return credit.id

    @api.model
    def pricing_pdf(self, clave):
        """The issued document as a base64 PDF, with its CAE and QR."""
        self = self._pricing_caller()
        move = self._pricing_find(clave)
        if not move.afip_auth_code:
            raise UserError(_("The invoice was not issued: it has no PDF."))
        content = self.env["ir.actions.report"]._render_qweb_pdf("account.account_invoices", res_ids=move.ids)[0]
        return base64.b64encode(content).decode()
