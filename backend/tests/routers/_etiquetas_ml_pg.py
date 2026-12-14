"""A throwaway Postgres schema with the tables the Preparación labels tab and the ZPL uploads touch (from the ORM,
without foreign keys), and a TestClient bound to it as a user with the given permissions."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import Engine, Enum
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.api.deps import get_current_user
from app.core.database import get_async_db, get_db
from app.main import app
from app.models.codigo_postal_cordon import CodigoPostalCordon
from app.models.colecta import Colecta
from app.models.etiqueta_colecta import EtiquetaColecta
from app.models.etiqueta_envio import EtiquetaEnvio
from app.models.logistica import Logistica
from app.models.ml_orders_ops import MlOrderItemOps, MlOrdersOps, MlShipmentOps
from app.models.preparacion_etiquetas_config import PreparacionEtiquetasConfig, PreparacionEtiquetasConfigHistorial
from app.models.operador import Operador
from app.models.tb_item import TBItem
from app.models.transporte import Transporte
from app.models.usuario import Usuario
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
    Transporte.__table__,
    Operador.__table__,
    Usuario.__table__,
    EtiquetaEnvio.__table__,
    Colecta.__table__,
    EtiquetaColecta.__table__,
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


def cliente(db: Session, permisos: set[str]) -> TestClient:
    user = Usuario()
    user.id = USUARIO_ID
    user._permisos_cache = set(permisos)

    def _db():
        yield db

    async def _adb():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_async_db] = _adb
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, raise_server_exceptions=False)
