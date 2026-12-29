{
    "name": "Pricing bridge purchases",
    "summary": "Pricing's purchase orders, their supplier invoice and their payments, once each",
    "description": """
Lets the Pricing app make and confirm a purchase order by its own number, enter its supplier's invoice, pay it and undo
each step. Repeating a call never makes a second one.

Each person calls it with their own user, that gets no right over purchases, invoices or payments, and it only works in
the branch written in its parameter.
""",
    "version": "18.0.1.1.0",
    "category": "Hidden",
    "license": "AGPL-3",
    "author": "Grupo Gauss",
    "depends": ["purchase_stock", "l10n_ar", "pricing_bridge_links"],
    "data": ["security/groups.xml", "security/ir.model.access.csv"],
    "installable": True,
    "application": False,
}
