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

## Who may edit an event made by Pricing

`calendar.event` also gets `pricing_edicion` (Selection, not copied). The Pricing app sets it on the events it creates:

| Value | Who may change the event | Who may delete it or change this setting |
|---|---|---|
| `organizador` (Pricing's default) | Only the organizer (`user_id`) | Only the organizer |
| `invitados` | The organizer and the attendees | Only the organizer |
| empty (events made in Odoo) | Odoo's own rules: any employee for non-private events | Odoo's own rules |

The module enforces it with a `write`/`unlink` override, because users act with their own key and plain Odoo lets any employee edit a non-private event. A record rule cannot do it: employee rules are combined with OR, and `calendar.attendee` writes check the event's write access, so a rule would also block answering. Accepting, declining or answering "maybe" writes `calendar.attendee`, not the event, so it keeps working for every attendee. Superuser runs (Odoo's controllers, crons and reminders) and Settings admins are not limited.

Changing the organizer (`user_id`) and archiving (`active`, a soft delete) are also the organizer's alone, so an attendee allowed to edit can neither take the event over nor hide it.

Known limit: the check covers the events being written. With a recurrence update (`all_events` / `future_events`), Odoo also writes the other occurrences of the series. Pricing v1 creates no recurring events.

**Upgrade:** version 18.0.1.1.0 adds a field, and the Pricing backend's calendar reads it. Run `-u pricing_bridge_links` before deploying that backend.

## Install

Install only after the owner's OK, and in homologación first.

1. Put this directory on the addons path.
2. Update the apps list.
3. Install **Pricing bridge links**.

## Tests

The tests are Odoo `TransactionCase`. Run them in a throwaway database, never the real one:

    odoo -c <conf> -d <throwaway_db> --addons-path=<odoo addons>,<dir with pricing_bridge_links> -i pricing_bridge_links \
      --test-tags /pricing_bridge_links --stop-after-init --http-interface=127.0.0.1 --http-port=<free port>
