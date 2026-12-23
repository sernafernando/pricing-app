"""Conversations of the mail stored before migration 20270183_mail_conversaciones (or left out by a failure).

New mail joins its conversation when it is stored (`conversaciones.enlazar`). This does the same over the mail already
there, mailbox by mailbox: where the ids of several mails say they are one conversation kept under different
`hilo_id`, it writes `mail_mensajes.conversacion`. Every other row stays as it is, `hilo_id` included. Running it again
changes nothing.

Dry run is the DEFAULT: it prints one JSON line per mailbox (`buzon_id`, `mails`, `conversaciones_antes`,
`conversaciones`, `mas_larga`, `filas`: mails it would write) and changes nothing. No mail content nor address is
printed. `--apply` writes, one commit per mailbox, holding that mailbox's conversations lock (the sync waits seconds at
most). Undo: `UPDATE mail_mensajes SET conversacion = NULL` groups the mail by `hilo_id` again.

Run from `backend/`:
    venv/bin/python -m app.scripts.mail_conversaciones_recalcular
    venv/bin/python -m app.scripts.mail_conversaciones_recalcular --apply
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from typing import Iterator

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.mail_mensaje import MailMensaje
from app.services.mail import conversaciones, sync


def recalcular(db: Session, *, apply: bool) -> Iterator[dict]:
    buzones = [b for (b,) in db.query(MailMensaje.buzon_id).distinct().order_by(MailMensaje.buzon_id)]
    for buzon_id in buzones:
        if apply:
            sync.bloquear_conversaciones(db, buzon_id)
        filas = (
            db.query(
                MailMensaje.id,
                MailMensaje.conversacion,
                MailMensaje.hilo_id,
                MailMensaje.message_id,
                MailMensaje.in_reply_to,
                MailMensaje.referencias,
            )
            .filter(MailMensaje.buzon_id == buzon_id)
            .order_by(MailMensaje.id)
            .all()
        )
        cambios = conversaciones.fusiones(filas)
        antes = Counter(conversaciones.clave(m) for m in filas)
        despues: Counter = Counter()
        for c, n in antes.items():
            despues[cambios.get(c, c)] += n
        if apply:
            conversaciones.aplicar(db, buzon_id, cambios)
        db.commit()  # one per mailbox; a dry run only ends its read
        yield {
            "buzon_id": buzon_id,
            "mails": len(filas),
            "conversaciones_antes": len(antes),
            "conversaciones": len(despues),
            "mas_larga": max(despues.values()),
            "filas": sum(antes[c] for c in cambios),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the conversations (default: dry run)")
    args = parser.parse_args()
    with SessionLocal() as db:
        for linea in recalcular(db, apply=args.apply):
            print(json.dumps({"dry_run": not args.apply, **linea}))


if __name__ == "__main__":
    main()
