"""The `pricing_bridge` methods on `res.users` (study §2.2), called with the provisioning credential.

That credential (`ODOO_PROVISION_UID` / `ODOO_PROVISION_KEY`, study §2.1) belongs to a member of
`pricing_bridge.group_key_issuer`. It is used ONLY here, and only to create or disable twins and to mint or revoke
their keys, and to read which groups each twin has: nobody's data is ever read or written with it (owner L4). It comes from the environment, is never logged
and never stored; `Identidad`'s repr hides it, and `rpc` errors carry `model.method` plus Odoo's message only.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from app.core.config import settings
from app.services.odoo.rpc import Identidad, OdooNoConfigurado, cliente

MODELO = "res.users"


def _identidad() -> Identidad:
    uid, key = settings.ODOO_PROVISION_UID, settings.ODOO_PROVISION_KEY
    if not uid or not key:
        raise OdooNoConfigurado("ODOO_PROVISION_UID / ODOO_PROVISION_KEY are not set")
    return Identidad(int(uid), key)


def verificar_configuracion() -> None:
    """Raises `OdooNoConfigurado` unless the provisioning credential and the Odoo endpoint are both set."""
    _identidad()
    cliente()


def _llamar(metodo: str, args: Sequence[Any], kwargs: Optional[dict] = None) -> Any:
    return cliente().execute_kw(_identidad(), MODELO, metodo, args, kwargs)


def pricing_upsert_user(
    pricing_user_id: int,
    login: str,
    name: str,
    email: Optional[str] = None,
    group_xmlids: Optional[Sequence[str]] = None,
) -> int:
    """Create or update (and reactivate) the twin of a Pricing user. Returns the twin's `res.users` id."""
    kwargs: dict[str, Any] = {}
    if email:
        kwargs["email"] = email
    if group_xmlids:
        kwargs["group_xmlids"] = list(group_xmlids)
    return int(_llamar("pricing_upsert_user", [pricing_user_id, login, name], kwargs))


def pricing_issue_key(pricing_user_id: int, days: int = 90) -> dict[str, Any]:
    """Mint a new key for the twin (Odoo removes its previous one). `{"key", "expiration"}`, returned once."""
    resultado = _llamar("pricing_issue_key", [pricing_user_id], {"days": days})
    return {"key": resultado["key"], "expiration": resultado.get("expiration")}


def pricing_revoke_keys(pricing_user_id: int) -> int:
    """Remove the twin's `pricing` keys. Returns how many were removed."""
    return int(_llamar("pricing_revoke_keys", [pricing_user_id]) or 0)


def pricing_disable_user(pricing_user_id: int) -> bool:
    """Archive the twin and remove all its keys. False when Odoo has no twin for this user (nothing to disable)."""
    return bool(_llamar("pricing_disable_user", [pricing_user_id]))


def pricing_list_users() -> list[dict[str, Any]]:
    """Every twin: `pricing_user_id, odoo_user_id, login, active, key_expiration`. No key material."""
    return list(_llamar("pricing_list_users", []) or [])


def list_twin_groups() -> list[dict[str, Any]]:
    """The active twins: `pricing_user_id` and `groups_id`, the ids of all its groups, also the ones others bring."""
    domain = [["pricing_user_id", ">", 0]]
    return list(_llamar("search_read", [domain], {"fields": ["pricing_user_id", "groups_id"]}) or [])


def list_groups() -> list[dict[str, Any]]:
    """Odoo's groups: `id`, `name` (as `project.group_project_user`) and `implied_ids`, the ones it brings with it. Not
    the ones made by hand in Odoo, that have no such name."""
    client, identity = cliente(), _identidad()
    rows = client.execute_kw(identity, "res.groups", "search_read", [[]], {"fields": ["implied_ids"]}) or []
    names = client.execute_kw(identity, "res.groups", "get_external_id", [[row["id"] for row in rows]])
    return [
        {"id": row["id"], "name": name, "implied_ids": row["implied_ids"]}
        for row in rows
        if (name := names.get(str(row["id"])))
    ]
