"""The Nubimetrics integration's switch, budget and usage (owner L4, 09/12: Nubimetrics does not answer support and
does not publish its limits; L7: "nos van a cortar ellos directamente", so the integration is conservative and an admin controls it without a deploy).

Kept in `configuracion`: `nubimetrics_activo`, `nubimetrics_llamadas_por_dia` (default 100),
`nubimetrics_llamadas_por_hora` (default 15, so the calls spread through the day), `nubimetrics_motivo_apagado` and
`nubimetrics_limite_aprendido` (the "N/hour" a refusal stated). Every request sent takes one unit of today's and this
hour's budget (`reservar`, atomic in `nubimetrics_cupo`), and every answered search not in the cache one of its user's
`nubimetrics_consultas_por_usuario_hora` (default 10, `reservar_usuario`; owner L5: an LLM loop in the Pricing MCP). A refused key or a rate limit turns the integration off by
itself and alerts the admins once; a refusal that states its limit also lowers the hourly cap to 80 % of it (never raises it). It stays
off until an admin turns it on again. Periods are Argentina's calendar days and hours. The owner's own Claude uses
the same Nubimetrics account, so its use counts against the same limit without showing here.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.configuracion import Configuracion
from app.models.nubimetrics import NubimetricsCupo
from app.services import nubimetrics_cliente as nc
from app.services.alertas_service import AlertasService

ARGENTINA = ZoneInfo("America/Argentina/Buenos_Aires")
ACTIVO = "nubimetrics_activo"
POR_DIA = "nubimetrics_llamadas_por_dia"
POR_HORA = "nubimetrics_llamadas_por_hora"
MOTIVO = "nubimetrics_motivo_apagado"
APRENDIDO = "nubimetrics_limite_aprendido"
POR_DIA_PREDETERMINADO = 100
POR_HORA_PREDETERMINADO = 15
POR_USUARIO = "nubimetrics_consultas_por_usuario_hora"
POR_USUARIO_PREDETERMINADO = 10
MARGEN = 0.8  # hourly cap = 80 % of a limit Nubimetrics states
DIAS_DE_USO = 7
DESCRIPCIONES = {
    ACTIVO: "Nubimetrics: se consulta (true) o está apagado (false)",
    POR_DIA: "Nubimetrics: pedidos por día como máximo",
    POR_HORA: "Nubimetrics: pedidos por hora como máximo",
    POR_USUARIO: "Nubimetrics: búsquedas nuevas (no guardadas) por usuario por hora como máximo",
    MOTIVO: "Nubimetrics: por qué se apagó solo",
    APRENDIDO: "Nubimetrics: el límite que informó al rechazar (N/hour o N/minute)",
}


class Apagado(nc.NubimetricsError):
    """The integration is off (an admin, or it turned itself off); cached answers still work."""


class SinCupo(nc.NubimetricsError):
    """Today's or this hour's budget is used up; cached answers still work."""


def _valor(db: Session, clave: str) -> Optional[str]:
    fila = db.get(Configuracion, clave)
    return fila.valor if fila is not None else None


def _entero(db: Session, clave: str, predeterminado: int) -> int:
    valor = (_valor(db, clave) or "").strip()
    return int(valor) if valor.isdigit() and int(valor) > 0 else predeterminado


def _poner(db: Session, clave: str, valor: str) -> None:
    fila = db.get(Configuracion, clave)
    if fila is None:
        db.add(Configuracion(clave=clave, valor=valor, descripcion=DESCRIPCIONES[clave], tipo="string"))
    else:
        fila.valor = valor


def leer(db: Session) -> Dict[str, Any]:
    """Whether requests may be sent, why it was turned off (if so), the budgets and the limit learned."""
    return {
        "activo": (_valor(db, ACTIVO) or "true") == "true",
        "motivo_apagado": _valor(db, MOTIVO) or None,
        "llamadas_por_dia": _entero(db, POR_DIA, POR_DIA_PREDETERMINADO),
        "llamadas_por_hora": _entero(db, POR_HORA, POR_HORA_PREDETERMINADO),
        "consultas_por_usuario_hora": _entero(db, POR_USUARIO, POR_USUARIO_PREDETERMINADO),
        "limite_aprendido": _valor(db, APRENDIDO) or None,
    }


def periodos(ahora: datetime) -> Tuple[str, str]:
    """Today's and this hour's keys in `nubimetrics_cupo`, Argentina time."""
    local = ahora.astimezone(ARGENTINA)
    return f"d:{local:%Y-%m-%d}", f"h:{local:%Y-%m-%dT%H}"


def _usadas(db: Session, periodo: str) -> int:
    fila = db.get(NubimetricsCupo, periodo)
    return fila.usadas if fila is not None else 0


def usadas(db: Session, ahora: datetime) -> Tuple[int, int]:
    """Requests sent today and this hour."""
    dia, hora = periodos(ahora)
    return _usadas(db, dia), _usadas(db, hora)


def _crear(db: Session, periodo: str) -> None:
    """Make sure the period's row exists (a concurrent request may create it meanwhile)."""
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.execute(insert(NubimetricsCupo).values(periodo=periodo, usadas=0, fallidas=0).on_conflict_do_nothing())


def _tomar(db: Session, periodo: str, limite: int) -> bool:
    """One unit of `periodo` if it has any left: a single conditional UPDATE, so concurrent requests queue on the row
    and each sees the others' units."""
    _crear(db, periodo)
    filas = db.execute(
        update(NubimetricsCupo)
        .where(NubimetricsCupo.periodo == periodo, NubimetricsCupo.usadas < limite)
        .values(usadas=NubimetricsCupo.usadas + 1)
    )
    return filas.rowcount == 1


def _encendido(estado: Dict[str, Any]) -> None:
    if not estado["activo"]:
        # Why (Nubimetrics' own text, possibly) is for the admins' panel; users read a plain reason.
        quien = (
            "se apagó solo y se avisó a los administradores"
            if estado["motivo_apagado"]
            else "lo apagó un administrador"
        )
        raise Apagado(f"Nubimetrics está apagado ({quien}); las búsquedas ya hechas siguen disponibles")


def periodo_usuario(usuario_id: int, ahora: datetime) -> str:
    """This hour's key of one user's new searches: date first, so old keys sort before `purgar`'s limit."""
    return f"u:{ahora.astimezone(ARGENTINA):%Y-%m-%dT%H}:{usuario_id}"


def reservar_usuario(db: Session, usuario_id: int, ahora: datetime) -> None:
    """Take one of the user's new searches this hour (a search not in the cache), or raise Apagado / SinCupo. A loop
    (the Pricing MCP's tools are an LLM's) cannot spend the company's whole budget; a cached search costs nothing.
    Checked before the switch would refuse anyway, so a search that is not sent does not count."""
    estado = leer(db)
    db.rollback()
    _encendido(estado)
    tope = estado["consultas_por_usuario_hora"]
    if not _tomar(db, periodo_usuario(usuario_id, ahora), tope):
        db.rollback()
        raise SinCupo(
            f"Llegaste a {tope} búsquedas nuevas en Nubimetrics por usuario en esta hora; las búsquedas ya hechas "
            "siguen disponibles"
        )
    db.commit()


def devolver_usuario(db: Session, usuario_id: int, ahora: datetime) -> None:
    """Give back the user's search taken at `ahora` when it was not answered (refused by the company's budget or the
    switch, or failed at Nubimetrics): only answered searches count against the user."""
    db.rollback()
    db.execute(
        update(NubimetricsCupo)
        .where(NubimetricsCupo.periodo == periodo_usuario(usuario_id, ahora), NubimetricsCupo.usadas > 0)
        .values(usadas=NubimetricsCupo.usadas - 1)
    )
    db.commit()


def reservar(db: Session, ahora: datetime) -> None:
    """Take one unit of today's and this hour's budget for a request about to be sent, or raise Apagado / SinCupo.
    Committed at once: no transaction stays open while Nubimetrics answers."""
    estado = leer(db)
    db.rollback()  # end the read; the units are taken in a transaction of their own
    _encendido(estado)
    dia, hora = periodos(ahora)
    if not _tomar(db, dia, estado["llamadas_por_dia"]):
        db.rollback()
        raise SinCupo("Se usó el cupo diario de pedidos a Nubimetrics; las búsquedas ya hechas siguen disponibles")
    if not _tomar(db, hora, estado["llamadas_por_hora"]):
        db.rollback()
        raise SinCupo(
            "Se usó el cupo de esta hora de pedidos a Nubimetrics; las búsquedas ya hechas siguen disponibles"
        )
    db.commit()


def fallo(db: Session, ahora: datetime) -> None:
    """Count a failed call in today's usage."""
    dia, _hora = periodos(ahora)
    _crear(db, dia)
    db.execute(
        update(NubimetricsCupo).where(NubimetricsCupo.periodo == dia).values(fallidas=NubimetricsCupo.fallidas + 1)
    )
    db.commit()


def aprender(db: Session, cantidad: int, unidad: str) -> None:
    """Nubimetrics stated its limit ("N/hour" or "N/minute"): keep it and lower the hourly cap to 80 % of it, never
    raising it."""
    por_hora = cantidad if unidad == "hour" else cantidad * 60
    _poner(db, APRENDIDO, f"{cantidad}/{unidad}")
    _poner(db, POR_HORA, str(max(1, min(leer(db)["llamadas_por_hora"], int(por_hora * MARGEN)))))
    db.commit()


def configurar(
    db: Session,
    activo: bool,
    llamadas_por_dia: int,
    llamadas_por_hora: int,
    consultas_por_usuario_hora: Optional[int] = None,
) -> None:
    """An admin turns the integration on or off and sets the budgets (the per-user cap only when given); turning it
    on clears the reason."""
    _poner(db, ACTIVO, "true" if activo else "false")
    _poner(db, POR_DIA, str(llamadas_por_dia))
    _poner(db, POR_HORA, str(llamadas_por_hora))
    if consultas_por_usuario_hora is not None:
        _poner(db, POR_USUARIO, str(consultas_por_usuario_hora))
    if activo:
        _poner(db, MOTIVO, "")
    db.commit()


def apagar(db: Session, motivo: str) -> None:
    """Turn the integration off by itself (refused key, rate limit) and alert the admins, once while it is on."""
    if not leer(db)["activo"]:
        return
    _poner(db, ACTIVO, "false")
    _poner(db, MOTIVO, motivo)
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
    """Requests sent per day for the last DIAS_DE_USO days (today first), and how many calls failed."""
    hoy = ahora.astimezone(ARGENTINA).date()
    dias: List[date] = [hoy - timedelta(days=i) for i in range(DIAS_DE_USO)]
    claves = [f"d:{d:%Y-%m-%d}" for d in dias]
    filas = {f.periodo: f for f in db.query(NubimetricsCupo).filter(NubimetricsCupo.periodo.in_(claves))}
    return [
        {
            "fecha": d,
            "llamadas": filas[c].usadas if c in filas else 0,
            "fallidas": filas[c].fallidas if c in filas else 0,
        }
        for d, c in zip(dias, claves)
    ]


def purgar(db: Session, ahora: datetime) -> None:
    """Drop the periods older than the usage shown (keys sort like their dates)."""
    desde = (ahora.astimezone(ARGENTINA) - timedelta(days=DIAS_DE_USO)).date()
    db.query(NubimetricsCupo).filter(
        ((NubimetricsCupo.periodo.like("d:%")) & (NubimetricsCupo.periodo < f"d:{desde:%Y-%m-%d}"))
        | ((NubimetricsCupo.periodo.like("h:%")) & (NubimetricsCupo.periodo < f"h:{desde:%Y-%m-%d}"))
        | ((NubimetricsCupo.periodo.like("u:%")) & (NubimetricsCupo.periodo < f"u:{desde:%Y-%m-%d}"))
    ).delete(synchronize_session=False)
