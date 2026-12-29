{
    "name": "Pricing bridge invoice",
    "summary": "Issues Pricing's invoices once each, and fixes foreign currency in BCentral's electronic invoice",
    "description": """
Lets the Pricing app issue an electronic invoice or its credit note by its own key, never twice, and tell what
happened when ARCA or Odoo did not answer.

Every electronic invoice (WSFE), from Pricing or made by hand in Odoo, is written down before it is sent to ARCA. If
the answer is lost, the next one in that series first asks ARCA for that number and recovers it.

Fixes, without touching BCentral's code, two defects of its foreign currency invoices: the exchange rate sent to ARCA
(and to the QR) and the VAT amount.

Each person can call it with their own user, that gets no right over invoices: it works for them, in one company.

Refuses to post an invoice to a customer Pricing marked as not to be invoiced, with the reason.
""",
    "version": "18.0.1.3.0",
    "category": "Hidden",
    "license": "AGPL-3",
    "author": "Grupo Gauss",
    "depends": ["l10n_ar_afipws_fe", "pricing_bridge_links"],
    "data": ["security/groups.xml", "security/ir.model.access.csv"],
    "installable": True,
    "application": False,
}
