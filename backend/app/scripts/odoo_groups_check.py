"""Who should have an Odoo account and each group that Pricing gives, and who has it there, both ways. Only reads.

    python -m app.scripts.odoo_groups_check

Run it before saying that a switch or a permission works. The worker corrects the differences by itself, each night and
when it starts; `odoo_resync_gemelos` does it now. Exit code: 0 all equal, 1 something differs, 2 Odoo did not answer.
"""

from __future__ import annotations

from app.core.database import SessionLocal
from app.models.usuario import Usuario
from app.services.odoo import groups, sync
from app.services.odoo.rpc import OdooError


def report(db) -> tuple[list[str], bool]:
    """The lines to print, and whether everything is as it should be."""
    odoo = groups.read()
    differences = groups.compare(db, odoo)
    no_account = groups.without_account(db)
    names = {user.id: user.username for user in db.query(Usuario).all()}

    def people(ids) -> str:
        return ", ".join(sorted(names.get(i, f"#{i}") for i in ids)) or "-"

    def both_ways(has, missing, extra) -> list[str]:
        return [
            f"  has it and should: {people(set(has) - extra)}",
            f"  should and does NOT have it: {people(missing)}",
            f"  has it and should NOT: {people(extra)}",
        ]

    accounts = {kind: {i for i, d in differences.items() if d.account == kind} for kind in ("missing", "extra")}
    lines = ["Odoo account", *both_ways(odoo.held, accounts["missing"], accounts["extra"])]
    for group in sorted(sync.MANAGED_GROUPS):
        missing = {i for i, d in differences.items() if group in d.missing}
        extra = {i for i, d in differences.items() if group in d.extra}
        has = {i for i, held in odoo.held.items() if group in held}
        lines.append(f"{group}{'' if group in odoo.brings else '  (NOT IN ODOO)'}")
        lines += both_ways(has, missing, extra)
        if group in no_account:
            lines.append(f"  has the permission but no Odoo account: {people(no_account[group])}")
    foreign = {name for d in differences.values() for name in d.foreign}
    for group in sorted(foreign):
        lines.append(f"{group}  (Pricing never gives it)")
        lines.append(f"  has it: {people(i for i, d in differences.items() if group in d.foreign)}")
    ok = not differences
    lines.append("ALL EQUAL" if ok else f"DIFFERENT: {len(differences)} people")
    return lines, ok


def main() -> int:
    with SessionLocal() as db:
        try:
            lines, ok = report(db)
        except OdooError as error:
            print(f"Odoo did not answer: {type(error).__name__}")
            return 2
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
