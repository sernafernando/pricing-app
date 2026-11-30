"""tacticals: documents of a collection (cobranza adjuntos)

Revision ID: 20261126_tactical_cobranza_adjuntos
Revises: 20261126_combo_componentes_cantidad_negativa
Create Date: 2026-11-26

Owner, 2026-11-25 (L46): "en la parte de cobranza de sell in, hay que agregar la opción de poder subir la NC ya sea en
imagen o pdf cuando se elige la opción de NC., Directamente en todos los modos un campo para subir documentos y listo."

- `tactical_cobranza_adjuntos`: any number of documents per tactical (CASCADE with the header, like its collection
  record). The file lives on disk under `TACTICALS_UPLOADS_DIR`; the row keeps its server-built relative path, the
  sanitized uploaded name, the type detected from its content (a PDF or a JPEG / PNG / WebP image only, CHECK) and its
  size. `subido_por_id` is SET NULL when the user goes. Both FKs are indexed.
- No backfill: no tactical has documents yet.

LOCK NOTE: CREATE TABLE with an FK takes SHARE ROW EXCLUSIVE on `tacticals` until commit. Run with
`lock_timeout = '5s'`, restored with `set_config` (same pattern as `20261110_tactical_cobranza`). Idempotent.
DOWNGRADE refuses (RAISE, nothing changed) while a document exists: dropping the table would lose where the files are.
"""

from typing import List, Sequence, Union

from alembic import op

revision: str = "20261126_tactical_cobranza_adjuntos"
down_revision: Union[str, None] = "20261126_combo_componentes_cantidad_negativa"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOCK_TIMEOUT = "5s"

UPGRADE = [
    """CREATE TABLE IF NOT EXISTS tactical_cobranza_adjuntos (
  id BIGSERIAL PRIMARY KEY,
  tactical_id BIGINT NOT NULL REFERENCES tacticals (id) ON DELETE CASCADE,
  nombre_archivo VARCHAR(255) NOT NULL,
  path_archivo VARCHAR(500) NOT NULL,
  mime_type VARCHAR(100) NOT NULL,
  tamano_bytes INTEGER NOT NULL,
  subido_por_id INTEGER REFERENCES usuarios (id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT ck_tactical_cobranza_adjuntos_mime CHECK (
    mime_type IN ('application/pdf', 'image/jpeg', 'image/png', 'image/webp')
  )
)""",
    "CREATE INDEX IF NOT EXISTS ix_tactical_cobranza_adjuntos_tactical_id ON tactical_cobranza_adjuntos (tactical_id)",
    "CREATE INDEX IF NOT EXISTS ix_tactical_cobranza_adjuntos_subido_por_id "
    "ON tactical_cobranza_adjuntos (subido_por_id)",
]

DOWNGRADE = [
    """DO $$
BEGIN
  IF to_regclass('tactical_cobranza_adjuntos') IS NOT NULL AND EXISTS (SELECT 1 FROM tactical_cobranza_adjuntos) THEN
    RAISE EXCEPTION 'downgrade of 20261126_tactical_cobranza_adjuntos refused: collection documents exist';
  END IF;
END $$""",
    "DROP TABLE IF EXISTS tactical_cobranza_adjuntos",
]


def _run(statements: List[str]) -> None:
    # Plain SQL (works in offline `--sql` mode); restores the caller's lock_timeout, as `20261110_tactical_cobranza`.
    op.execute(
        "SELECT set_config('tactical_cobranza_adjuntos.lock_timeout_previo', current_setting('lock_timeout'), true)"
    )
    op.execute(f"SELECT set_config('lock_timeout', '{LOCK_TIMEOUT}', true)")
    for statement in statements:
        op.execute(statement)
    op.execute(
        "SELECT set_config('lock_timeout', current_setting('tactical_cobranza_adjuntos.lock_timeout_previo'), true)"
    )


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
