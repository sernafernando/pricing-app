{
    "name": "Pricing bridge links",
    "summary": "Links Odoo tasks and calendar events to a Pricing customer and employee file",
    "description": """
Adds link fields to project tasks and calendar events so the Pricing app can list, per customer or per
employee file, the tasks and events a person can see in Odoo, and create new ones already linked.

API only: no views. Odoo's own access rules still decide who sees each task or event.
""",
    "version": "18.0.1.0.0",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "Grupo Gauss",
    "depends": ["calendar", "project"],
    "data": [],
    "installable": True,
    "application": False,
}
