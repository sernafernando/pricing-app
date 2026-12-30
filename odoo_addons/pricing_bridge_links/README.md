# pricing_bridge_links (Odoo 18 Community)

Links Odoo tasks and calendar events to a Pricing customer and to a Pricing employee file (legajo).

## Why

The Pricing app shows, in the customer file and in the employee file, the Odoo tasks and events linked to them, and creates new ones already linked. It reads and writes them with each person's own API key, so Odoo's own access rules still decide who sees what.

This module depends only on `calendar`, `project` and `product`, not on `pricing_bridge`, so it can be installed on its own. It is API only: it adds no views.

## Fields

Added to `project.task` and `calendar.event`:

| Field | Type | Meaning |
|---|---|---|
| `pricing_cust_id` | Integer, indexed | Pricing customer id |
| `pricing_legajo_id` | Integer, indexed | Pricing employee file id |
| `pricing_ref` | Char | Free reference, for example an order number |

None of them is copied when a task or event is duplicated.

## Customer number on contacts

Version 18.0.1.3.0 adds `pricing_cust_id` (Integer, indexed, not copied) to `res.partner`, with a unique index over
the values above 0: one contact per Pricing customer, and any number of contacts without one.

Pricing creates each new customer in GBP first and then as an Odoo contact with the SAME number in `pricing_cust_id`
and in the native Internal Reference (`ref`), so people see it in Odoo (owner: "el creador de clientes va a crear en
gbp y en odoo, tendrían que tener el mismo número igual"). Pricing searches by `pricing_cust_id`; `ref` stays a
normal, editable Odoo field. Nothing in Odoo's behaviour changes.

**Upgrade:** run `-u pricing_bridge_links` before deploying the Pricing backend that creates customers.

## One new customer

`pricing_new_customer(values)`, on `res.partner` (18.0.1.6.0): the id of the contact with that `pricing_cust_id`, archived
too; if there is none, it is created with `name`, `ref`, `email`, `phone`, `street`, `city` and `zip`, and nothing else is
accepted. Safe to repeat.

It is called by each person who creates a customer in Pricing, with their own user. They need the group "Pricing: new
customers" (`group_new_customers`), which gives no right over contacts, and has to be in the parameter
`pricing_bridge.allowed_groups` so Pricing can give it. The contact is theirs.

## Changing one customer

`pricing_edit_customer(pricing_cust_id, values)`, on `res.partner` (18.0.1.7.0): leaves that contact, archived too, with
these `name`, `email`, `phone`, `street`, `city` and `zip`, only the ones sent. Answers whether something changed. Any
other field is refused, and so is a customer without a contact. When the contact has an Odoo user nothing changes and it
answers `has_user`: that email resets its password, so an administrator changes it in Odoo.

It is called by each person who edits a customer in Pricing, with their own user. What changed stays in the contact's
history in their name, without notifying anybody. They need the group "Pricing: edit customers" (`group_edit_customers`),
which gives no right over contacts, and has to be in the parameter `pricing_bridge.allowed_groups` before Pricing asks for
it.

## Loading all the customers

Version 18.0.1.5.0 adds, on `res.partner`:

| What | Meaning |
|---|---|
| `pricing_load_customers(batch)` | Up to 200 customers, each a dictionary with `pricing_cust_id` and the fields to keep equal. Creates the missing contacts (archived too, with `active`), writes only what changed. Answers one line per customer: its contact's id and whether a load made it, or its error |
| `pricing_unload_customers(pairs)` | Undo, for `[pricing_cust_id, contact id]` of contacts the load created. Deletes the ones nobody used; archives those with an invoice, a task, an event, a message, an activity, a file or anything else pointing to them. One that cannot be archived (a person signs in with it) stays as it is and is reported as `kept` |
| `pricing_block` (Char) | Why Pricing does not invoice the customer. `pricing_bridge_invoice` refuses to post its invoices. Only the loader group changes it; merging contacts leaves the one that stays as it was |
| `pricing_load_created` (Boolean) | A load created the contact, so undoing it may delete it |
| Five text indexes (`pg_trgm`) | On the five columns Odoo looks in when a contact is searched. If one is missing, PostgreSQL reads the whole table |

- **Safe to repeat:** the second time it changes nothing. A customer Odoo refuses does not stop the others of its batch.
- **Quiet:** no message, follower, tracking or mail.
- **Accounts (18.0.1.6.1):** the email of a contact with an Odoo user, internal or portal, active or not, is never
  changed: Odoo resets the password with it. The rest is written, as the system, because Odoo would refuse it for an
  internal user and stop the load. The answer has `kept: ["email"]`, and Pricing tells a person: an administrator
  changes it in Odoo. Deploy that Pricing first: an older one would not tell.
- **Errors carry no customer data:** the kind of error and, when it is the database's, the rule.
- **Who:** only the group "Pricing: load customers" (`group_customer_loader`), which starts empty.

**Upgrade:** with a backup, `-u pricing_bridge_links`, then add Pricing's system user to that group. The indexes are made
then, over the few contacts there are. If the log says that `pg_trgm` is not installed, stop: install it and upgrade again.

## Products

Version 18.0.1.4.0 adds:

| Model | Field | Meaning |
|---|---|---|
| `product.product` | `pricing_item_id` (Integer, unique above 0, not copied) | Pricing product number |
| `product.category` | `pricing_clave` (Char, unique, not copied) | `C<id>` for a Pricing category, `S<id>` for a subcategory |

Pricing creates and updates the products as its system user and looks them up by `pricing_item_id` first, so it never
makes a product twice. Odoo assigns its own ids; Pricing keeps the pair in its `odoo_productos` table.

**Upgrade:** run `-u pricing_bridge_links` before the first product load, and add the Pricing system user to the group
`product.group_product_manager` (create and edit products and categories).

## Who may edit an event made by Pricing

`calendar.event` also gets `pricing_edicion` (Selection, not copied). The Pricing app sets it on the events it creates. It holds the organizer's choice of who may edit the event **inside Pricing**:

| Value | Inside Pricing, who may change the event | Inside Pricing, who may delete it or change this setting |
|---|---|---|
| `organizador` (Pricing's default) | Only the organizer (`user_id`) | Only the organizer |
| `invitados` | The organizer and the attendees | Only the organizer |
| empty (events made in Odoo) | Only the organizer | Only the organizer |

The module only stores the field. It does not restrict Odoo: no `write`/`unlink`/access override and no record rule. Inside Odoo, Odoo's native rules apply, so Google or Outlook sync, reminders and invitation answers work as usual. The owner's rule, 10/12: "no vamos a cambiar como funciona odoo, tendremos que adaptarnos". The Pricing app's API reads the field and enforces the choice itself.

**Upgrade:** version 18.0.1.1.0 adds a field, and the Pricing backend's calendar reads it. Run `-u pricing_bridge_links` before deploying that backend.

## Birthday tag

Version 18.0.1.2.0 ships one `calendar.event.type`, "Cumpleaños" (xml id `pricing_bridge_links.calendar_event_type_cumpleanos`, `noupdate`). The Pricing system user tags with it the birthday events it keeps in sync from the employee files. These events are all day, public, free (they block nobody's availability) and have no attendees. Odoo shows them in its own calendar to every internal user, and Odoo's native tag filter hides them. This is data only: nothing in Odoo's behaviour changes.

**Upgrade:** run `-u pricing_bridge_links` before deploying the Pricing backend that syncs birthdays.

## Install

Install only after the owner's OK, and in homologación first.

1. Put this directory on the addons path.
2. Update the apps list.
3. Install **Pricing bridge links**.

## Tests

The tests are Odoo `TransactionCase`. Run them in a throwaway database, not the real one (one exception, below):

    odoo -c <conf> -d <throwaway_db> --addons-path=<odoo addons>,<dir with pricing_bridge_links> -i pricing_bridge_links \
      --test-tags /pricing_bridge_links --stop-after-init --http-interface=127.0.0.1 --http-port=<free port>

**One exception on the real database**, agreed on 23/12/2026 because this Odoo has no test copy: the runs before the
pilot of the customers' load. All of this has to hold:

- inside the installation window, with Odoo stopped, after that window's backup and after installing this version;
- before the pilot, and before Odoo is started again;
- only `--test-tags pricing_bridge_links`, without `-i` or `-u`, with `--no-http --workers=0 --stop-after-init`;
- everything is rolled back: Odoo undoes each test and forbids saving inside one. The rows are counted before and after,
  and if they differ the backup is restored;
- the run says how many tests passed, and it is all of them.

Any other time, use a throwaway database.
