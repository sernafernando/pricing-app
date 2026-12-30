"""Loading Pricing's customers in batches, without Odoo: Pricing runs these rules in its own tests
(`backend/tests/services/odoo/test_odoo_clientes_addon*.py`). `models/res_partner.py` gives them the real contacts."""

NUMBER = "pricing_cust_id"
# Set on the contacts a load creates. Pricing may never get the answer of the call that created one, and has to know it
# to undo the load.
CREATED = "pricing_load_created"
# What gives access to the account of a contact with an Odoo user: its password is reset with this email.
ACCESS = ("email",)
MAX_BATCH = 200
# The columns Odoo looks in, all at once, when a person searches a contact: PostgreSQL reads the whole table unless
# every one of them has a text index.
SEARCHED = ("complete_name", "email", "ref", "vat", "company_registry")
# Why Pricing does not let a customer be invoiced, as a person reads it.
BLOCKS = {
    "no_document": "it has no document",
    "bad_document": "its document is wrong",
    "needs_cuit": "its IVA condition needs a CUIT and it has a DNI",
    "no_condition": "its IVA condition is missing or is not one it can be invoiced with",
    "no_name": "it has no name",
}


class BadBatch(ValueError):
    """The call itself is wrong, so nothing of it is applied."""


def check(customers, allowed):
    """Raise `BadBatch` unless every customer has its own number and only fields of `allowed`."""
    if not isinstance(customers, list) or not all(isinstance(c, dict) for c in customers):
        raise BadBatch("a batch is a list of customers")
    if len(customers) > MAX_BATCH:
        raise BadBatch(f"a batch has at most {MAX_BATCH} customers")
    numbers = [c.get(NUMBER) for c in customers]
    if any(type(n) is not int or n <= 0 for n in numbers):
        raise BadBatch("every customer needs its Pricing number")
    if len(set(numbers)) != len(numbers):
        raise BadBatch("a customer is twice in the batch")
    if unknown := {field for c in customers for field in c} - set(allowed) - {NUMBER}:
        raise BadBatch(f"unknown fields: {', '.join(sorted(unknown))}")


def changes(current, wanted):
    """The fields of `wanted` that are not so in `current`. Odoo reads an empty text as False."""
    return {field: value for field, value in wanted.items() if (current[field] or False) != (value or False)}


def load(customers, read, create, write, with_user, savepoint, refused, stops=()):
    """Create the missing contacts and write what changed in the rest. Returns, in the same order, each customer's
    number with its contact's `id`, whether it was `created` or `changed` now and whether a load made it (`loaded`), or
    its `error`. What was not written because the contact has an Odoo user (`ACCESS`) is in `kept`.

    `read(numbers)` gives `{number: current values, id included}`; `create(list of values)` the new ids, in order;
    `with_user(ids)` which of these contacts have an Odoo user, and `write(id, values, has_user)` is told. When Odoo
    refuses the batch (`refused`), each customer goes again alone: a bad one does not stop the others. An error of
    `stops` is nobody's in particular (no permission) and goes through.
    """

    def apply(batch):
        current = read([c[NUMBER] for c in batch])
        new = [c for c in batch if c[NUMBER] not in current]
        done = {}
        if new:
            for customer, contact_id in zip(new, create([c | {CREATED: True} for c in new]), strict=True):
                done[customer[NUMBER]] = {"id": contact_id, "created": True, "changed": True, "loaded": True}
        changed_by = {c[NUMBER]: changes(current[c[NUMBER]], c) for c in batch if c[NUMBER] in current}
        to_write = {current[number]["id"] for number, changed in changed_by.items() if changed}
        accounts = set(with_user(to_write)) if to_write else set()
        for number, changed in changed_by.items():
            contact = current[number]
            kept = [f for f in ACCESS if f in changed] if contact["id"] in accounts else []
            changed = {field: value for field, value in changed.items() if field not in kept}
            if changed:
                write(contact["id"], changed, contact["id"] in accounts)
            done[number] = {
                "id": contact["id"],
                "created": False,
                "changed": bool(changed),
                "loaded": bool(contact[CREATED]),
                **({"kept": kept} if kept else {}),
            }
        return done

    if not customers:
        return []
    try:
        with savepoint():
            done = apply(customers)
    except stops:
        raise
    except refused:
        done = {}
        for customer in customers:
            try:
                with savepoint():
                    done.update(apply([customer]))
            except stops:
                raise
            except refused as error:
                # Never the message: it may carry the customer's document.
                done[customer[NUMBER]] = {"error": reason(error)}
    return [{NUMBER: c[NUMBER], **done[c[NUMBER]]} for c in customers]


def reason(error):
    """The kind of refusal and, from the database, which rule."""
    rule = getattr(getattr(error, "diag", None), "constraint_name", None)
    return f"{type(error).__name__}: {rule}" if rule else type(error).__name__


# --- Undoing a lot -----------------------------------------------------------------------------------------------

_REFERENCES = """
    SELECT format('%%I.%%I', n.nspname, t.relname), quote_ident(a.attname), t.oid = c.confrelid
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_namespace n ON n.oid = t.relnamespace
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
    WHERE c.contype = 'f' AND c.confrelid = %s::regclass
    ORDER BY 1, 2
"""
# Links that are not foreign keys: a message, an activity or a file on the contact (deleting it deletes them too), and
# Pricing's own number on tasks and events.
_LOOSE = (
    ("mail_message", "SELECT res_id FROM mail_message WHERE model = 'res.partner' AND res_id = ANY(%s)"),
    ("mail_activity", "SELECT res_id FROM mail_activity WHERE res_model = 'res.partner' AND res_id = ANY(%s)"),
    ("ir_attachment", "SELECT res_id FROM ir_attachment WHERE res_model = 'res.partner' AND res_id = ANY(%s)"),
    ("project_task", "SELECT p.id FROM project_task x JOIN res_partner p USING (pricing_cust_id) WHERE p.id = ANY(%s)"),
    (
        "calendar_event",
        "SELECT p.id FROM calendar_event x JOIN res_partner p USING (pricing_cust_id) WHERE p.id = ANY(%s)",
    ),
)


def in_use(cr, contact_ids):
    """Of these contacts, the ones something in Odoo points to (an invoice, a task, an event, a user, a child)."""
    ids, used = list(contact_ids), set()
    if not ids:
        return used
    cr.execute(_REFERENCES, ("res_partner",))
    for table, column, own in cr.fetchall():
        # A contact points to itself as its own commercial entity.
        other = " AND id <> " + column if own else ""
        cr.execute(f"SELECT DISTINCT {column} FROM {table} WHERE {column} = ANY(%s){other}", (ids,))
        used.update(row[0] for row in cr.fetchall())
    for table, query in _LOOSE:
        cr.execute("SELECT to_regclass(%s)", (table,))
        if cr.fetchone()[0]:
            cr.execute(query, (ids,))
            used.update(row[0] for row in cr.fetchall())
    return used


def text_indexes():
    """The SQL of the text indexes of the contact search. Needs `pg_trgm`."""
    return [
        f"CREATE INDEX IF NOT EXISTS res_partner_pricing_{column}_trgm ON res_partner USING gin ({column} gin_trgm_ops)"
        for column in SEARCHED
    ]
