# pricing_bridge_links (Odoo 18 Community)

Links Odoo tasks and calendar events to a Pricing customer and to a Pricing employee file (legajo).

## Why

The Pricing app shows, in the customer file and in the employee file, the Odoo tasks and events linked to them, and creates new ones already linked. It reads and writes them with each person's own API key, so Odoo's own access rules still decide who sees what.

This module depends only on `calendar` and `project`, not on `pricing_bridge`, so it can be installed on its own. It is API only: it adds no views.

## Fields

Added to `project.task` and `calendar.event`:

| Field | Type | Meaning |
|---|---|---|
| `pricing_cust_id` | Integer, indexed | Pricing customer id |
| `pricing_legajo_id` | Integer, indexed | Pricing employee file id |
| `pricing_ref` | Char | Free reference, for example an order number |

None of them is copied when a task or event is duplicated.

## Install

Install only after the owner's OK, and in homologación first.

1. Put this directory on the addons path.
2. Update the apps list.
3. Install **Pricing bridge links**.

## Tests

The tests are Odoo `TransactionCase`. Run them in a throwaway database, never the real one:

    odoo -c <conf> -d <throwaway_db> --addons-path=<odoo addons>,<dir with pricing_bridge_links> -i pricing_bridge_links \
      --test-tags /pricing_bridge_links --stop-after-init --http-interface=127.0.0.1 --http-port=<free port>
