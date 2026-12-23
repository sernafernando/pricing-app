"""One pass of the `promo_refresh_pending` drain, every minute (`app/workers/scheduled/jobs.py`) or by hand.

The `promo_write.refresh` worker handler runs the same pass every 30 seconds; each row is claimed, so both can run at
once. Here it is `app.services.promo_refresh_drain.drain` with no deadline (the per-pass row cap still bounds it).

Run:
    python app/scripts/drain_promo_refresh.py
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Agregar path del backend
backend_path = Path(__file__).resolve().parent.parent.parent
sys.path.append(str(backend_path))

# Cargar variables de entorno desde .env
from dotenv import load_dotenv  # noqa: E402

load_dotenv(dotenv_path=backend_path / ".env")

from app.scripts._single_run import record_failure, record_rows, single_run  # noqa: E402
from app.services import promo_refresh_drain  # noqa: E402

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    detail = promo_refresh_drain.drain(deadline=None)
    logger.info("drain_promo_refresh: %s", detail)
    if detail.get("errors"):
        record_failure(f"refresco de promos: {detail['errors']} errores de base")
    failed = detail.get("failed", 0)
    record_rows("refresco de promos", failed, detail.get("refreshed", 0) + detail.get("dropped", 0) + failed)


if __name__ == "__main__":
    with single_run(__file__):
        main()
