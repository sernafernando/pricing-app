{
    "name": "Pricing bridge purchases",
    "summary": "Pricing's purchase orders, their supplier invoice and their payments, once each",
    "description": """
Lets the Pricing app make and confirm a purchase order by its own number, enter its supplier's invoice, pay it and undo
each step. Repeating a call never makes a second one.

Only for Pricing's user of purchases, and only in the branch that user belongs to.
""",
    "version": "18.0.1.0.0",
    "category": "Hidden",
    "license": "AGPL-3",
    "author": "Grupo Gauss",
    "depends": ["purchase_stock", "l10n_ar", "pricing_bridge_links"],
    "data": ["security/groups.xml", "security/ir.model.access.csv"],
    "installable": True,
    "application": False,
}
