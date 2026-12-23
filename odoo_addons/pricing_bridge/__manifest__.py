{
    "name": "Pricing bridge",
    "summary": "Pricing creates each person's Odoo user and that user's own API key (no manual step per user)",
    "description": """
Odoo users for the Pricing app's users, managed from the Pricing app.

Each Pricing user who may use Odoo gets a twin Odoo user (an internal user with no password) and that
user's OWN API key, so everything they do in Odoo through the Pricing app is done under their own name.

Only members of the "Pricing: issue API keys" group (the admin, on install) may call these methods.
They cannot create, change or mint keys for admins, key issuers or users the bridge does not manage.
""",
    "version": "18.0.1.0.0",
    "category": "Hidden",
    "license": "LGPL-3",
    "author": "Grupo Gauss",
    "depends": ["base"],
    "data": [
        "security/pricing_bridge_security.xml",
        "data/ir_config_parameter.xml",
    ],
    "installable": True,
    "application": False,
}
