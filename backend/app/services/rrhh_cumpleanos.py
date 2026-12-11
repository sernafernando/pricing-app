"""Who has a birthday: the active employee files (not on leave) with a birth date. Shared by the top-bar badge
(`routers/rrhh_cumpleanos.py`) and the birthday events kept in Odoo (`services/odoo/cumpleanos.py`)."""

from __future__ import annotations

from sqlalchemy.orm import Query, Session

from app.models.rrhh_empleado import RRHHEmpleado


def empleados_con_cumpleanos(db: Session) -> Query:
    """Active employees, not on leave, with a birth date."""
    return db.query(RRHHEmpleado).filter(
        RRHHEmpleado.activo.is_(True),
        RRHHEmpleado.estado != "baja",
        RRHHEmpleado.fecha_nacimiento.isnot(None),
    )
