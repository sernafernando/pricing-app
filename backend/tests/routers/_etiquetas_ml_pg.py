"""A throwaway Postgres schema with the tables the Preparación labels tab and the ZPL uploads touch (from the ORM,
without foreign keys), and a TestClient bound to it as a user with the given permissions."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import Engine, Enum, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.main import app
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.etiqueta_envio_logistica_historial import EtiquetaEnvioLogisticaHistorial
from app.models.logistica import Logistica
from app.models.logistica_cp_apagado import LogisticaCpApagado
from app.models.ml_publicaciones_preset import MlPublicacionesPreset
from app.models.ml_orders_ops import MlOpsSyncCursor, MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig, PreparacionEtiquetasConfigHistorial
from app.models.preparacion_impresion_lote import PreparacionImpresionLote
from app.models.operador import Operador
from app.models.tb_item import TBItem
from app.models.transporte import Transporte
from app.models.usuario import Usuario
from app.services.etiquetas import logistica_historial_sql
from tests.conftest import _patch_pg_types_for_sqlite, _restore_pristine_pg_types
from tests.services.sell._schema import throwaway_schema

TABLES = [
    MlShipmentOps.__table__,
    MlOrdersOps.__table__,
    MlOrderItemOps.__table__,
    TBItem.__table__,
    PreparacionEtiquetasConfig.__table__,
    PreparacionEtiquetasConfigHistorial.__table__,
    # The zone of each shipment comes from its zip code, same table Envíos Flex uses.
    CodigoPostalCordon.__table__,
    # `etiquetas_envio` loads its logística, transporte and operador with the row.
    Logistica.__table__,
    # The zones each mensajería does not do.
    LogisticaCpApagado.__table__,
    Transporte.__table__,
    Operador.__table__,
    Usuario.__table__,
    EtiquetaEnvio.__table__,
    Colecta.__table__,
    EtiquetaColecta.__table__,
    # The mensajería of the active preset (S6) and the history its assignment leaves.
    MlPublicacionesPreset.__table__,
    EtiquetaEnvioLogisticaHistorial.__table__,
    PreparacionImpresionLote.__table__,
    # The activity drain's cursor: a print trusts our shipment rows only while it is up to date.
    MlOpsSyncCursor.__table__,
]
USUARIO_ID = 7


def _create_tables(engine: Engine) -> None:
    _restore_pristine_pg_types(TABLES)
    try:
        with engine.begin() as conn:
            for table in TABLES:
                for column in table.columns:
                    if isinstance(column.type, Enum):
                        column.type.create(bind=conn, checkfirst=True)
                conn.execute(CreateTable(table, include_foreign_key_constraints=[]))
            # The live history trigger of `etiquetas_envio.logistica_id`: every assignment is audited by it.
            for sql in logistica_historial_sql.UPGRADE_SQL:
                conn.execute(text(sql))
    finally:
        _patch_pg_types_for_sqlite()


@contextmanager
def pg_session(prefix: str) -> Iterator[Session]:
    with throwaway_schema(prefix, [], after=_create_tables) as engine:
        # The ORM writes UUID/JSONB columns with their real Postgres types while the test runs; the SQLite tests of
        # the same session get their patched types back afterwards.
        _restore_pristine_pg_types(TABLES)
        session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
        try:
            yield session
        finally:
            session.close()
            app.dependency_overrides.clear()
            _patch_pg_types_for_sqlite()


def cliente(db: Session, permisos: set[str], usuario_id: int = USUARIO_ID) -> TestClient:
    user = Usuario()
    user.id = usuario_id
    user._permisos_cache = set(permisos)

    def _db():
        yield db

    async def _adb():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_async_db] = _adb
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, raise_server_exceptions=False)
