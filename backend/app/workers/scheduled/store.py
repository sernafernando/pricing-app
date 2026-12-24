"""Where the scheduled jobs keep their state: one `worker_job_state` row each."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.database import get_background_db
from app.models.worker_job_state import WorkerJobState


class WorkerJobStateStore:
    def load(self, names: list[str]) -> dict[str, dict[str, Any]]:
        with get_background_db() as db:
            rows = db.query(WorkerJobState.name, WorkerJobState.detail).filter(WorkerJobState.name.in_(names)).all()
        return {name: dict(detail or {}) for name, detail in rows}

    def save(self, name: str, detail: dict[str, Any], *, at: datetime, success: bool | None) -> None:
        """`success` None: only the state changed, there was no run."""
        with get_background_db() as db:
            row = db.get(WorkerJobState, name)
            if row is None:
                row = WorkerJobState(name=name)
                db.add(row)
            row.detail = detail
            if success is not None:
                row.last_run_at = at
            if success:
                row.last_success_at = at
            db.commit()
