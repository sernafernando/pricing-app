"""The Nubimetrics integration's switch, daily budget and usage (owner L4, 09/12: Nubimetrics does not answer support,
so the integration is conservative and an admin controls it without a deploy).

Kept in `configuracion` (rows `nubimetrics_activo`, `nubimetrics_llamadas_por_dia`, `nubimetrics_motivo_apagado`;
missing rows = on, `LIMITE_PREDETERMINADO`). A refused key or a rate limit that persists turns it off by itself and
alerts the admins once; it stays off until an admin turns it on again. Days are Argentina's calendar days.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.nubimetrics import NubimetricsLlamada
from app.services.alertas_service import AlertasService

ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
ACTIVO = "nubimetrics_activo"
LIMITE = "nubimetrics_llamadas_por_dia"
MOTIVO = "nubimetrics_motivo_apagado"
LIMITE_PREDETERMINADO = 50
DIAS_DE_USO = 7


def _valor(db: Session, clave: str) -> Optional[str]:
    fila = db.get(Configuracion, clave)
    return fila.valor if fila is not None else None


def _poner(db: Session, clave: str, valor: str, descripcion: str) -> None:
    fila = db.get(Configuracion, clave)
    if fila is None:
        db.add(Configuracion(clave=clave, valor=valor, descripcion=descripcion, tipo="string"))
    else:
        fila.valor = valor


def leer(db: Session) -> Dict[str, Any]:
    """Whether calls may be sent, why it was turned off (if so) and the daily budget."""
    limite = _valor(db, LIMITE)
    return {
        "activo": (_valor(db, ACTIVO) or "true") == "true",
        "motivo_apagado": _valor(db, MOTIVO) or None,
        "llamadas_por_dia": int(limite) if limite and limite.isdigit() else LIMITE_PREDETERMINADO,
    }


def inicio_de_hoy(ahora: datetime) -> datetime:
    """Midnight of today in Argentina, as a UTC instant."""
    hoy = ahora.astimezone(ARGENTINA).date()
    return datetime.combine(hoy, time.min, tzinfo=ARGENTINA).astimezone(timezone.utc)


def usadas_hoy(db: Session, ahora: datetime) -> int:
    return db.query(NubimetricsLlamada).filter(NubimetricsLlamada.en >= inicio_de_hoy(ahora)).count()


def configurar(db: Session, activo: bool, llamadas_por_dia: int) -> None:
    """An admin turns the integration on or off and sets the daily budget; turning it on clears the reason."""
    _poner(db, ACTIVO, "true" if activo else "false", "Nubimetrics: se consulta (true) o está apagado (false)")
    _poner(db, LIMITE, str(llamadas_por_dia), "Nubimetrics: llamadas por día como máximo")
    if activo:
        _poner(db, MOTIVO, "", "Nubimetrics: por qué se apagó solo")
    db.commit()


def apagar(db: Session, motivo: str) -> None:
    """Turn the integration off by itself (refused key, rate limit) and alert the admins, once while it is on."""
    if not leer(db)["activo"]:
        return
    _poner(db, ACTIVO, "false", "Nubimetrics: se consulta (true) o está apagado (false)")
    _poner(db, MOTIVO, motivo, "Nubimetrics: por qué se apagó solo")
    db.commit()
    AlertasService(db).crear_alerta(
        titulo="Nubimetrics se apagó",
        mensaje=f"{motivo}. No se hacen más consultas hasta que un administrador lo vuelva a prender.",
        variant="warning",
        roles_destinatarios=["ADMIN"],
        activo=True,
        persistent=True,
    )


def uso(db: Session, ahora: datetime) -> List[Dict[str, Any]]:
    """Calls per day for the last DIAS_DE_USO days (today first), and how many of them failed."""
    desde = inicio_de_hoy(ahora) - timedelta(days=DIAS_DE_USO - 1)
    filas = db.query(NubimetricsLlamada.en, NubimetricsLlamada.resultado).filter(NubimetricsLlamada.en >= desde).all()
    por_dia: Dict[date, Dict[str, int]] = {}
    for en, resultado in filas:
        en = en if en.tzinfo else en.replace(tzinfo=timezone.utc)
        dia = por_dia.setdefault(en.astimezone(ARGENTINA).date(), {"llamadas": 0, "fallidas": 0})
        dia["llamadas"] += 1
        dia["fallidas"] += resultado not in (None, "ok")
    hoy = ahora.astimezone(ARGENTINA).date()
    dias = [hoy - timedelta(days=i) for i in range(DIAS_DE_USO)]
    return [{"fecha": d, **por_dia.get(d, {"llamadas": 0, "fallidas": 0})} for d in dias]
