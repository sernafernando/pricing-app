# pricing_bridge (Odoo 18 Community)

The Pricing app creates each person's Odoo user ("twin") and that user's **own** API key, so the person uses Odoo from Pricing under their own name. Nobody creates keys by hand, user by user.

Background: Odoo mints an API key only for the **calling** user (`res.users.apikeys._generate`), its UI asks that user's password, and private methods cannot be called over RPC. So this module mints the key **as the twin**: `with_user(twin).sudo()._generate(...)`.

## Who may call it

Only members of **Pricing: issue API keys** (`pricing_bridge.group_key_issuer`). Install adds the Odoo admin to it.

The bridge never touches:
- the caller;
- the superuser;
- an admin (`base.group_system`, `base.group_erp_manager`);
- a key issuer;
- a user it does not manage (one without `pricing_user_id`).

## Methods (on `res.users`, callable over XML-RPC/JSON-RPC)

| Method | Returns |
|---|---|
| `pricing_upsert_user(pricing_user_id, login, name, email=None, group_xmlids=None)` | Twin id. Creates, updates or reactivates the twin. The twin is an internal user with **no password**: it cannot log into Odoo's UI or app. Its groups are `base.group_user` plus those listed in the `pricing_bridge.allowed_groups` system parameter; admin and issuer groups are always refused. |
| `pricing_issue_key(pricing_user_id, days=90)` | `{"key", "expiration"}`, **once** (Odoo keeps only the hash). It replaces the twin's previous Pricing key. The lifetime is 1–365 days. |
| `pricing_revoke_keys(pricing_user_id)` | How many keys were removed. |
| `pricing_disable_user(pricing_user_id)` | `True`. Archives the twin and removes all its keys. Returns `False`, not an error, when the Pricing user has no twin. |
| `pricing_list_users()` | Every twin, with `key_expiration` and no key material. Used by the nightly reconcile. |

The plaintext key is never logged or stored by this module. The caller (Pricing) must store it encrypted and never return or log it.

## Install

Install only after the owner's OK, and in homologación first.

1. Put this directory on the addons path.
2. Update the apps list.
3. Install **Pricing bridge**.

To let twins use Calendar and Project, add their groups to `pricing_bridge.allowed_groups` (Settings > Technical > System Parameters), for example `base.group_user,project.group_project_user`.

## Tests

The tests are Odoo `TransactionCase` and `HttpCase` (over XML-RPC). Run them in a throwaway database, never the real one:

    odoo -c <conf> -d <throwaway_db> --addons-path=<odoo addons>,<dir with pricing_bridge> -i pricing_bridge \
      --test-tags /pricing_bridge --stop-after-init --http-interface=127.0.0.1 --http-port=<free port>
