{
    "name": "Pricing bridge links",
    "summary": "Links Odoo contacts, tasks and calendar events to a Pricing customer and employee file",
    "description": """
Adds link fields to project tasks and calendar events so the Pricing app can list, per customer or per
employee file, the tasks and events a person can see in Odoo, and create new ones already linked.

API only: no views. Odoo's own access rules still decide who sees each task or event.

On events the Pricing app creates it stores the organizer's choice of who may edit them in Pricing
(pricing_edicion). Pricing enforces it; Odoo's own rules are not changed.

Adds the Pricing customer number to contacts (pricing_cust_id, unique). Pricing creates each new customer with
the same number there and in the native Internal Reference (ref). All of them can be loaded in batches, by the
members of one group (a person can add one new customer, or change one, each with another group), with the reason
why Pricing does not invoice a customer (pricing_block), and with text indexes so that searching a contact stays fast.

Adds the Pricing product number to products (pricing_item_id, unique) and the Pricing category key to product
categories (pricing_clave, unique).

Ships the "Cumpleaños" event tag that the Pricing system user puts on the birthday events it keeps in sync.
""",
    "version": "18.0.1.7.0",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "Grupo Gauss",
    "depends": ["calendar", "project", "product"],
    "data": ["security/groups.xml", "data/calendar_event_type.xml"],
    "installable": True,
    "application": False,
}
