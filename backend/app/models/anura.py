"""Anura call history kept in Pricing (anura-etapa1 S1, S2, S4). Our own tables: Anura is only read.

A call is linked to a customer at query time by its outside number (`app.services.telefonos`), so a phone added to a
customer later links its past calls too. Names are never stored; recordings only as the `grabada` flag (stage 2 plays
them)."""

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Integer, String, Text, false, text
from sqlalchemy.sql import func

from app.core.database import Base


class AnuraLlamada(Base):
    """One Anura CDR, unique by Anura's `id`. `numero_externo` is the outside party's normalized number (`calling`
    for an incoming call, `called` for an outgoing one); NULL for an internal extension, a short or hidden number."""

    __tablename__ = "anura_llamadas"

    id = Column(BigInteger, primary_key=True)
    anura_id = Column(BigInteger, nullable=False, unique=True)
    fecha = Column(DateTime(timezone=True), nullable=False, index=True)
    direccion = Column(String(16), nullable=False)
    numero_externo = Column(String(20), nullable=True, index=True)
    estado = Column(String(40), nullable=True)
    ultima_accion = Column(String(40), nullable=True)
    duracion_seg = Column(Integer, nullable=False, server_default="0")
    segundos_facturados = Column(Integer, nullable=False, server_default="0")
    cuenta_id = Column(BigInteger, nullable=True)
    cuenta_nombre = Column(String(120), nullable=True)
    # The account that answered an incoming call routed through a group or IVR (`cuenta_id` is the router); NULL
    # until the sync resolves it from the call's extra info, or when Anura names no account.
    cuenta_atendio_id = Column(BigInteger, nullable=True)
    # When the sync read the call's extra info (named someone or not): a read call is never read again. NULL = not
    # read yet, or the read failed (retried on the next run while the call is in the recent window).
    atendio_leido_at = Column(DateTime(timezone=True), nullable=True)
    grabada = Column(Boolean, nullable=False, server_default="false")
    leida_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnuraSyncEstado(Base):
    """Where the `anura.llamadas` handler is (one row, id 1): the end of the last recent window read, and the backfill
    walking back one day at a time until a long run of empty days marks the start of the history."""

    __tablename__ = "anura_sync_estado"

    id = Column(Integer, primary_key=True)
    reconciliado_hasta = Column(DateTime(timezone=True), nullable=True)
    backfill_hasta = Column(Date, nullable=True)
    backfill_vacios = Column(Integer, nullable=False, server_default="0")
    backfill_completo_at = Column(DateTime(timezone=True), nullable=True)
    # When Anura's accounts list was last read (even empty): it is read at most once a day.
    cuentas_leidas_at = Column(DateTime(timezone=True), nullable=True)
    actualizado_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (CheckConstraint("id = 1", name="ck_anura_sync_estado_unica"),)


class AnuraCuenta(Base):
    """One of Anura's accounts (`GET /tenants/config/accounts/info`): an interno's label, "<nombre> (ext.
    <extension>)", so the UI never shows its id. `id` is Anura's account id (`anura_llamadas.cuenta_id`). Refreshed by
    the `anura.llamadas` sync at most once a day; an account Anura no longer lists keeps its last row."""

    __tablename__ = "anura_cuentas"

    id = Column(BigInteger, primary_key=True, autoincrement=False)
    nombre = Column(String(120), nullable=True)
    extension = Column(String(20), nullable=True)
    tipo = Column(String(40), nullable=True)
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnuraControlDiario(Base):
    """One day's calls in Anura's own report against ours (the "Llamadas" screen warns when they differ). One row per
    finished day, by the `anura.llamadas` sync: `listo` once it is settled, after at most `CONTROL_INTENTOS` failed
    tries (`intentos`, the last one at `controlado_at`). `anura` is NULL when its report could not be read. `internas`
    is the part of Anura's total it reports as internal, to explain a difference."""

    __tablename__ = "anura_control_diario"

    dia = Column(Date, primary_key=True)
    anura = Column(Integer, nullable=True)
    internas = Column(Integer, nullable=True)
    nuestras = Column(Integer, nullable=False)
    intentos = Column(Integer, nullable=False, server_default=text("0"))
    listo = Column(Boolean, nullable=False, server_default=false())
    controlado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnuraCredencial(Base):
    """The refresh token Anura rotated to (one row, id 1; anura-etapa1 S5). Secret: never logged nor returned.
    `origen_env` is the sha256 of the `ANURA_REFRESH_TOKEN` it descends from: when the owner loads a new token in
    the .env, its hash differs and the env token wins over this row. `sesion_desde` is when that session started (NULL
    = unknown): a rotation does not change it, and Anura ends the session at about 20 days."""

    __tablename__ = "anura_credencial"

    id = Column(Integer, primary_key=True)
    refresh_token = Column(Text, nullable=False)
    origen_env = Column(String(64), nullable=False)
    sesion_desde = Column(DateTime(timezone=True), nullable=True)
    actualizado_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (CheckConstraint("id = 1", name="ck_anura_credencial_unica"),)


class AnuraRenovacion(Base):
    """The limits of the offline token request (one row, id 1; `app.services.anura.renovacion`): Anura disables the
    API when it is repeated, so they must survive restarts. `fallos_seguidos` is raised BEFORE each request and
    cleared when the new token works. `candidato` is a new token not tried yet. Secret: never logged nor returned."""

    __tablename__ = "anura_renovacion"

    id = Column(Integer, primary_key=True)
    origen_env = Column(String(64), nullable=False)
    intento_at = Column(DateTime(timezone=True), nullable=True)
    fallos_seguidos = Column(Integer, nullable=False, server_default="0")
    error_codigo = Column(String(80), nullable=True)
    candidato = Column(Text, nullable=True)
    candidato_at = Column(DateTime(timezone=True), nullable=True)
    renovado_at = Column(DateTime(timezone=True), nullable=True)
    alerta = Column(String(20), nullable=True)

    __table_args__ = (CheckConstraint("id = 1", name="ck_anura_renovacion_unica"),)
