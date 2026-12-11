"""Live ventas por fuera from GBP is ON by default (owner, 11/12): safe, because the worker takes over a PDF
operation only after a completed backfill `--aplicar` (its backup row, `operaciones.tomar_pdf_habilitado`)."""

from app.core.config import Settings


def test_the_live_load_is_on_by_default() -> None:
    assert Settings.model_fields["VENTAS_FUERA_GBP_VIVO_ENABLED"].default is True
