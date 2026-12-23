"""Pedidos de ventas por fuera (migration `20270189_ventas_fuera_pedidos`) on a real Postgres, with the tables as the
migration makes them: no state without its data, one invoice and one GBP document per pedido, nothing edited once
sent, and two workers never moving the same one. Invented data."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, MetaData, create_engine, exc, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.models.venta_fuera_pedido import (
    BORRADOR,
    ERROR,
    FACTURADO,
    GBP_CREADO,
    GBP_ENVIANDO,
    GBP_INCIERTO,
    ODOO_ENVIANDO,
    TRANSICIONES,
    VentaFueraPedido,
    VentaFueraPedidoLinea,
)
from app.services import ventas_fuera_pedidos as servicio
from app.services.ventas_fuera_pedidos import CambioInvalido, PedidoNoEncontrado, cambiar_estado
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_MIGRACION = Path(__file__).parents[2] / "alembic" / "versions" / "20270189_ventas_fuera_pedidos.py"
RECEPTOR = {
    "cotizacion": Decimal(1),
    "receptor_documento_tipo": "CUIT",
    "receptor_documento": "20000000001",
    "receptor_condicion_iva": "Responsable Inscripto",
}
FACTURA = {
    "odoo_move_id": 90,
    "factura_ambiente": "homologation",
    "factura_tipo": "1",
    "factura_letra": "A",
    "factura_numero": "00001-00000001",
    "factura_fecha": date(2026, 12, 23),
    "cae": "86000000000001",
    "cae_vence": date(2027, 1, 2),
}
OTRA_FACTURA = {**FACTURA, "odoo_move_id": 91, "factura_numero": "00001-00000002"}
GBP = {"gbp_bra_id": 1, "gbp_soh_id": 5000}


def _migrar(engine: Engine, paso: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _MIGRACION)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    with engine.connect() as conn:
        contexto = MigrationContext.configure(conn)
        with contexto.begin_transaction(), Operations.context(contexto):
            getattr(modulo, paso)()


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    if not _postgres_reachable():
        pytest.skip(f"PostgreSQL not reachable at {POSTGRES_TEST_URL}")
    schema = f"vf_pedidos_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE usuarios (id serial PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE odoo_clientes (pricing_cust_id int PRIMARY KEY)"))
            conn.execute(text("INSERT INTO usuarios VALUES (1)"))
            conn.execute(text("INSERT INTO odoo_clientes VALUES (501)"))
        _migrar(eng, "upgrade")
        yield eng
        _migrar(eng, "downgrade")
        with eng.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('ventas_fuera_pedidos')")).scalar() is None
            assert conn.execute(text("SELECT to_regclass('ventas_fuera_pedido_lineas')")).scalar() is None
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine)() as sesion:
        yield sesion
        sesion.rollback()
        sesion.execute(text("DELETE FROM ventas_fuera_pedidos"))
        sesion.commit()


def _pedido(db: Session, estado: str = BORRADOR, factura: dict = FACTURA) -> int:
    """A pedido taken to `estado` through the service."""
    linea = VentaFueraPedidoLinea(
        renglon=1, item_id=7, descripcion="Router demo", cantidad=2, precio_neto=Decimal("100.00"), iva=Decimal(21)
    )
    pedido = VentaFueraPedido(pricing_cust_id=501, sm_id=3, creado_por_usuario_id=1, lineas=[linea])
    db.add(pedido)
    db.commit()
    pasos = [
        (ODOO_ENVIANDO, RECEPTOR),
        (FACTURADO, factura),
        (GBP_ENVIANDO, {"gbp_documento": "remito"}),
        (GBP_INCIERTO, {}),
        (GBP_CREADO, GBP),
    ]
    if estado == ERROR:
        pasos = [pasos[0], (ERROR, {})]
    for hacia, datos in pasos:
        if pedido.estado == estado:
            break
        cambiar_estado(db, pedido.id, pedido.estado, hacia, **datos)
    db.commit()
    assert pedido.estado == estado
    return pedido.id


def test_the_migration_and_the_model_are_the_same(engine) -> None:
    propias = {VentaFueraPedido.__tablename__, VentaFueraPedidoLinea.__tablename__}

    def solo_propias(objeto, nombre, tipo, reflejado, comparado) -> bool:
        return tipo != "table" or nombre in propias

    metadata: MetaData = VentaFueraPedido.metadata
    with engine.connect() as conn:
        opciones = {"include_object": solo_propias, "compare_type": True}
        assert compare_metadata(MigrationContext.configure(conn, opts=opciones), metadata) == []
        # What the comparison does not see: the checks. Postgres writes both the same way.
        consulta = text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE contype = 'c' AND conrelid IN (CAST(:p AS regclass), CAST(:l AS regclass))"
        )
        tablas = {"p": "ventas_fuera_pedidos", "l": "ventas_fuera_pedido_lineas"}
        de_la_migracion = dict(conn.execute(consulta, tablas).tuples().all())
        conn.rollback()
        conn.execute(text("SET LOCAL search_path TO pg_temp"))
        conn.execute(text("CREATE TEMP TABLE usuarios (id int PRIMARY KEY)"))
        conn.execute(text("CREATE TEMP TABLE odoo_clientes (pricing_cust_id int PRIMARY KEY)"))
        for modelo in (VentaFueraPedido, VentaFueraPedidoLinea):
            ddl = str(CreateTable(modelo.__table__).compile(dialect=conn.dialect))
            conn.exec_driver_sql(ddl.replace("CREATE TABLE", "CREATE TEMP TABLE"))
        del_modelo = dict(conn.execute(consulta, {k: f"pg_temp.{t}" for k, t in tablas.items()}).tuples().all())
        conn.rollback()
    assert len(del_modelo) == 11
    assert de_la_migracion == del_modelo


def test_a_pedido_goes_from_the_draft_to_both_systems(db) -> None:
    pedido = db.get(VentaFueraPedido, _pedido(db, FACTURADO))
    assert isinstance(pedido.clave, uuid.UUID)
    assert (pedido.cae, pedido.receptor_documento, pedido.gbp_documento) == ("86000000000001", "20000000001", None)

    cambiar_estado(db, pedido.id, FACTURADO, GBP_ENVIANDO, gbp_documento="factura")
    cambiar_estado(db, pedido.id, GBP_ENVIANDO, GBP_CREADO, **GBP)
    db.commit()
    assert (pedido.estado, pedido.gbp_soh_id) == (GBP_CREADO, 5000)


@pytest.mark.parametrize("desde", list(TRANSICIONES))
def test_only_the_drawn_changes_are_possible(db, desde) -> None:
    pedido_id = _pedido(db, desde)
    for hacia in set(TRANSICIONES) - set(TRANSICIONES[desde]):
        with pytest.raises(CambioInvalido):
            cambiar_estado(db, pedido_id, desde, hacia)
    db.rollback()
    assert db.get(VentaFueraPedido, pedido_id).estado == desde


def test_an_uncertain_gbp_document_is_never_sent_again_without_looking(db) -> None:
    assert GBP_ENVIANDO not in TRANSICIONES[GBP_INCIERTO]
    pedido_id = _pedido(db, GBP_INCIERTO)
    cambiar_estado(db, pedido_id, GBP_INCIERTO, FACTURADO, error="GBP does not have it")
    cambiar_estado(db, pedido_id, FACTURADO, GBP_ENVIANDO)
    pedido = cambiar_estado(db, pedido_id, GBP_ENVIANDO, FACTURADO, error="GBP is down")
    assert (pedido.intentos, pedido.ultimo_error) == (2, "GBP is down")


def test_who_arrives_late_does_not_move_it(db) -> None:
    pedido_id = _pedido(db, ODOO_ENVIANDO)
    cambiar_estado(db, pedido_id, ODOO_ENVIANDO, FACTURADO, **FACTURA)
    with pytest.raises(CambioInvalido):
        cambiar_estado(db, pedido_id, ODOO_ENVIANDO, ERROR)
    with pytest.raises(PedidoNoEncontrado):
        cambiar_estado(db, 0, BORRADOR, ODOO_ENVIANDO)


def test_the_row_is_locked_and_read_again(db, engine) -> None:
    pedido_id = _pedido(db)
    viejo = db.get(VentaFueraPedido, pedido_id)
    assert viejo.estado == BORRADOR
    with sessionmaker(bind=engine)() as otra:
        cambiar_estado(otra, pedido_id, BORRADOR, ODOO_ENVIANDO, **RECEPTOR)
        db.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(exc.OperationalError):
            cambiar_estado(db, pedido_id, BORRADOR, ODOO_ENVIANDO, **RECEPTOR)
        db.rollback()
        otra.commit()
    with pytest.raises(CambioInvalido):
        cambiar_estado(db, pedido_id, BORRADOR, ODOO_ENVIANDO, **RECEPTOR)


@pytest.mark.parametrize("estado", list(TRANSICIONES))
def test_the_content_changes_only_before_it_is_sent_or_after_a_refusal(db, estado) -> None:
    pedido_id = _pedido(db, estado)
    if estado in (BORRADOR, ERROR):
        assert servicio.abrir_para_editar(db, pedido_id).estado == BORRADOR
    else:
        with pytest.raises(CambioInvalido):
            servicio.abrir_para_editar(db, pedido_id)


def test_a_failed_attempt_is_counted_and_stays_where_it_was(db) -> None:
    pedido_id = _pedido(db, ODOO_ENVIANDO)
    cuando = datetime.now(UTC) + timedelta(minutes=5)
    servicio.reintentar_despues(db, pedido_id, ODOO_ENVIANDO, "x" * 900, cuando)
    servicio.reintentar_despues(db, pedido_id, ODOO_ENVIANDO, "no answer", None)
    pedido = db.get(VentaFueraPedido, pedido_id)
    assert (pedido.estado, pedido.intentos, pedido.ultimo_error) == (ODOO_ENVIANDO, 2, "no answer")
    assert pedido.proximo_intento_el is None

    cambiar_estado(db, pedido_id, ODOO_ENVIANDO, FACTURADO, **FACTURA)
    assert (pedido.intentos, pedido.ultimo_error) == (0, None)
    with pytest.raises(CambioInvalido):
        servicio.reintentar_despues(db, pedido_id, ODOO_ENVIANDO, "late", None)


@pytest.mark.parametrize(
    ("desde", "hacia", "datos"),
    [
        (BORRADOR, ODOO_ENVIANDO, {**RECEPTOR, "receptor_documento": None}),
        (BORRADOR, ODOO_ENVIANDO, {**RECEPTOR, "cotizacion": Decimal(1200)}),  # it is in ARS
        (ODOO_ENVIANDO, FACTURADO, {}),
        (ODOO_ENVIANDO, FACTURADO, {**FACTURA, "cae": None}),
        (ODOO_ENVIANDO, FACTURADO, {**FACTURA, "factura_ambiente": None}),
        (ODOO_ENVIANDO, FACTURADO, {**FACTURA, "factura_ambiente": "test"}),
        (FACTURADO, GBP_ENVIANDO, {}),  # nobody chose the GBP document
        (FACTURADO, GBP_ENVIANDO, {"gbp_documento": "nota"}),
        (GBP_ENVIANDO, GBP_CREADO, {"gbp_soh_id": 5000}),
    ],
)
def test_no_state_without_its_data(db, desde, hacia, datos) -> None:
    pedido_id = _pedido(db, desde)
    with pytest.raises(exc.IntegrityError):
        cambiar_estado(db, pedido_id, desde, hacia, **datos)


def test_a_step_does_not_write_what_is_not_its_own(db) -> None:
    pedido_id = _pedido(db, ODOO_ENVIANDO)
    with pytest.raises(ValueError, match="receptor_documento"):
        cambiar_estado(db, pedido_id, ODOO_ENVIANDO, FACTURADO, **FACTURA, receptor_documento="1")


def test_a_pedido_without_lines_is_not_sent(db) -> None:
    pedido_id = _pedido(db)
    pedido = servicio.abrir_para_editar(db, pedido_id)
    pedido.lineas.clear()
    with pytest.raises(CambioInvalido, match="no lines"):
        cambiar_estado(db, pedido_id, BORRADOR, ODOO_ENVIANDO, **RECEPTOR)


@pytest.mark.parametrize("repetido", ["clave", "odoo_move_id", "factura", "gbp"])
def test_nothing_belongs_to_two_pedidos(db, repetido) -> None:
    primero = db.get(VentaFueraPedido, _pedido(db, GBP_CREADO))
    sentencia = "UPDATE ventas_fuera_pedidos SET {} WHERE id = :id"
    segundo = _pedido(db, GBP_ENVIANDO, OTRA_FACTURA)
    cambios = {
        "clave": f"clave = '{primero.clave}'",
        "odoo_move_id": "odoo_move_id = 90",
        "factura": "factura_numero = '00001-00000001'",
        "gbp": "estado = 'gbp_creado', gbp_bra_id = 1, gbp_soh_id = 5000",
    }
    with pytest.raises(exc.IntegrityError):
        db.execute(text(sentencia.format(cambios[repetido])), {"id": segundo})


@pytest.mark.parametrize("cambio", [{"cantidad": 0}, {"precio_neto": -1}, {"iva": 0}, {"iva": 20}, {"renglon": 1}])
def test_a_line_the_invoice_would_refuse_is_not_saved(db, cambio) -> None:
    pedido = servicio.abrir_para_editar(db, _pedido(db))
    linea = {"renglon": 2, "item_id": 8, "descripcion": "Switch demo", "cantidad": 1, "precio_neto": 1, "iva": 21}
    pedido.lineas.append(VentaFueraPedidoLinea(**{**linea, **cambio}))
    with pytest.raises(exc.IntegrityError):
        db.flush()


def test_a_customer_with_pedidos_is_not_deleted(db) -> None:
    _pedido(db)
    with pytest.raises(exc.IntegrityError):
        db.execute(text("DELETE FROM odoo_clientes WHERE pricing_cust_id = 501"))


@pytest.mark.parametrize("desde", [GBP_ENVIANDO, GBP_INCIERTO])
def test_an_issued_invoice_is_never_replaced(db, desde) -> None:
    pedido_id = _pedido(db, desde)
    with pytest.raises(ValueError, match="cae"):
        cambiar_estado(db, pedido_id, desde, FACTURADO, **OTRA_FACTURA)


def test_a_corrected_pedido_brings_its_receiver_and_rate_again(db) -> None:
    pedido_id = _pedido(db, ERROR)
    with pytest.raises(ValueError, match="cotizacion"):
        cambiar_estado(db, pedido_id, ERROR, ODOO_ENVIANDO)
    pedido = servicio.abrir_para_editar(db, pedido_id)
    assert (pedido.cotizacion, pedido.receptor_documento) == (None, None)
    pedido.moneda = "USD"
    cambiar_estado(db, pedido_id, BORRADOR, ODOO_ENVIANDO, **{**RECEPTOR, "cotizacion": Decimal(1200)})
    assert pedido.cotizacion == 1200


@pytest.mark.parametrize("estado", [BORRADOR, ERROR, GBP_ENVIANDO, GBP_CREADO])
def test_nothing_is_retried_by_itself_where_that_is_not_safe(db, estado) -> None:
    pedido_id = _pedido(db, estado)
    with pytest.raises(CambioInvalido):
        servicio.reintentar_despues(db, pedido_id, estado, "x", datetime.now(UTC))


def test_what_was_edited_is_kept_in_a_session_without_autoflush(db, engine) -> None:
    """The application's sessions are like this."""
    pedido_id = _pedido(db)
    with sessionmaker(bind=engine, autoflush=False)() as sesion:
        servicio.abrir_para_editar(sesion, pedido_id).sm_id = 9
        assert cambiar_estado(sesion, pedido_id, BORRADOR, ODOO_ENVIANDO, **RECEPTOR).sm_id == 9
