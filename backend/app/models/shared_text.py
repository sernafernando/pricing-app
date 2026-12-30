"""What the assignment tables of `services/shared_texts` have in common: one user or one role per row, once each."""

from sqlalchemy import CheckConstraint, Index, text


def one_recipient_args(table: str, parent: str) -> tuple:
    """`__table_args__` of an assignment table; `parent`: its column with the text's id."""

    def once(who: str) -> Index:
        where = text(f"{who}_id IS NOT NULL")
        return Index(f"uq_{table}_{who}", parent, f"{who}_id", unique=True, postgresql_where=where, sqlite_where=where)

    return (
        CheckConstraint("(user_id IS NULL) <> (role_id IS NULL)", name=f"ck_{table}_one"),
        once("user"),
        once("role"),
    )
