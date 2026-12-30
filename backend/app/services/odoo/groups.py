"""Who should have each Odoo group that Pricing gives, and who has it there.

A twin gets its groups when it is synced (`sync.grupos_odoo`), and the screens enqueue a sync when a permission changes.
Somebody who already had the permission is in neither case when a switch is turned on or off, or a migration gives the
permission to a role: `odoo_sync` compares every twin with this, each night and when the worker starts, and enqueues the
ones that differ. `scripts/odoo_groups_check` prints it, person by person.

It reads only the twins and the names of the groups, with the key that manages them (`provision`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.usuario import Usuario
from app.services.odoo import provision, sync

BASE_GROUP = "base.group_user"


@dataclass(frozen=True)
class InOdoo:
    """The groups of each active twin, by Pricing user, and the ones each group brings with it."""

    held: dict[int, frozenset[str]]
    brings: dict[str, frozenset[str]]

    def with_theirs(self, groups: Iterable[str]) -> set[str]:
        found, left = set(), list(groups)
        while left:
            if (name := left.pop()) not in found:
                found.add(name)
                left.extend(self.brings.get(name, ()))
        return found


@dataclass(frozen=True)
class Difference:
    """`missing`: Pricing gives it and the twin does not have it. `extra`: Pricing gives it to others, not to this one.
    `foreign`: Pricing never gives it. The three are Odoo's names, sorted. `account`: whether the active account itself is
    `missing`, or is there and should not (`extra`)."""

    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    foreign: list[str] = field(default_factory=list)
    account: Optional[str] = None

    @property
    def ours(self) -> bool:
        """A sync has something to correct of what Pricing gives to who has their account. It sets the whole list, so it
        takes the foreign too."""
        return self.account is None and bool(self.missing or self.extra)


def read() -> InOdoo:
    """Raises an `OdooError`. Three calls, whatever the number of people."""
    groups = provision.list_groups()
    names = {group["id"]: group["name"] for group in groups}
    return InOdoo(
        held={
            twin["pricing_user_id"]: frozenset(names[g] for g in twin["groups_id"] if g in names)
            for twin in provision.list_twin_groups()
        },
        brings={g["name"]: frozenset(names[i] for i in g["implied_ids"] if i in names) for g in groups},
    )


def compare(db: Session, odoo: InOdoo) -> dict[int, Difference]:
    """Everybody whose account or groups in Odoo are not the ones they should be, also twins of nobody."""
    should = {user.id: set(sync.grupos_odoo(db, user)) for user in _active(db) if sync.debe_tener_odoo(db, user)}
    found = {}
    for user_id in should.keys() | odoo.held.keys():
        given, held = should.get(user_id, set()), odoo.held.get(user_id, frozenset())
        more = held - odoo.with_theirs({BASE_GROUP, *given})
        difference = Difference(
            missing=sorted(given - held),
            extra=sorted(more & sync.MANAGED_GROUPS),
            foreign=sorted(more - sync.MANAGED_GROUPS),
            account="missing" if user_id not in odoo.held else "extra" if user_id not in should else None,
        )
        if difference != Difference():
            found[user_id] = difference
    return found


def without_account(db: Session) -> dict[str, list[int]]:
    """By group, who has its permission and cannot get it: they lack the permission that gives an Odoo account."""
    found: dict[str, list[int]] = {}
    for user in _active(db):
        if not sync.debe_tener_odoo(db, user):
            for name in sync.grupos_odoo(db, user):
                found.setdefault(name, []).append(user.id)
    return found


def _active(db: Session) -> list[Usuario]:
    query = select(Usuario).where(Usuario.activo.is_(True), Usuario.username != sync.SYSTEM_USERNAME)
    return list(db.scalars(query.order_by(Usuario.id)))
