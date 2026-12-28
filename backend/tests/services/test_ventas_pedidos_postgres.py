"""Sales invoiced in Odoo (migration `20270189_ventas_pedidos`) on a real Postgres, with the tables as the migration
makes them: many documents per pedido and never more than was sold, a document saved before it is sent and frozen from
then on, nobody stuck, and the stock on its own. Invented data."""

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
from sqlalchemy import Engine, create_engine, exc, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateTable

from app.models.document_message import DocumentMessage
from app.models.venta_pedido import (
    ANULADO,
    BORRADOR,
    CERRADO,
    CREADO,
    EMITIDO,
    ENVIANDO,
    INCIERTO,
    NO_APLICA,
    PENDIENTE,
    RECHAZADO,
    TRANSICIONES_STOCK,
    VentaDocumento,
    VentaDocumentoLinea,
    VentaPedido,
    VentaPedidoLinea,
)
from app.services import ventas_pedidos as servicio
from app.services.ventas_pedidos import CambioInvalido, PedidoNoEncontrado, Receptor
from tests.migrations.test_migration_mail_buzones_postgres import _DDL
from tests.conftest import POSTGRES_TEST_URL, _postgres_reachable

pytestmark = pytest.mark.postgres

_VERSIONES = Path(__file__).parents[2] / "alembic" / "versions"
_MIGRACIONES = (
    "20270189_ventas_pedidos",
    "20270190_ventas_fuera_enter_orders",
    "20270194_ventas_fuera_invoices",
    "20270205_sale_shipping_item",
)
MODELOS = (VentaPedido, VentaPedidoLinea, VentaDocumento, VentaDocumentoLinea)
RECEPTOR = Receptor("CUIT", "20000000001", "Responsable Inscripto")
GBP = {"gbp_bra_id": 1, "gbp_soh_id": 5000}


def _comprobante(numero: int = 1, **cambios) -> dict:
    return {
        "odoo_move_id": 90 + numero,
        "ambiente": "production",
        "tipo": "1",
        "letra": "A",
        "numero": f"00001-{numero:08d}",
        "fecha": date(2026, 12, 23),
        "cae": "86000000000001",
        "cae_vence": date(2027, 1, 2),
        "neto": Decimal("250.00"),
        "importe_iva": Decimal("47.25"),
        "total": Decimal("297.25"),
        **cambios,
    }


def _migrar(engine: Engine, paso: str, revision: str) -> None:
    spec = importlib.util.spec_from_file_location("mig", _VERSIONES / f"{revision}.py")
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
    schema = f"v_pedidos_{uuid.uuid4().hex[:8]}"
    admin = create_engine(POSTGRES_TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    eng = create_engine(POSTGRES_TEST_URL, connect_args={"options": f"-csearch_path={schema}"})
    try:
        with eng.begin() as conn:
            conn.exec_driver_sql(_DDL)  # users, roles and permissions
            conn.execute(text("CREATE TABLE odoo_clientes (pricing_cust_id int PRIMARY KEY, nombre text)"))
            DocumentMessage.__table__.create(conn)
            conn.execute(text("INSERT INTO odoo_clientes VALUES (501)"))
            conn.execute(text("CREATE TABLE etiquetas_envio (id int PRIMARY KEY)"))
        for revision in _MIGRACIONES:
            _migrar(eng, "upgrade", revision)
        yield eng
        for revision in reversed(_MIGRACIONES):
            _migrar(eng, "downgrade", revision)
        with eng.connect() as conn:
            for modelo in MODELOS:
                assert conn.execute(text(f"SELECT to_regclass('{modelo.__tablename__}')")).scalar() is None
    finally:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    # As the application's sessions: nothing is flushed by itself.
    with sessionmaker(bind=engine, autoflush=False)() as sesion:
        yield sesion
        sesion.rollback()
        sesion.execute(text("DELETE FROM ventas_documentos WHERE origen_id IS NOT NULL"))
        sesion.execute(text("DELETE FROM ventas_documentos"))
        sesion.execute(text("DELETE FROM ventas_pedidos"))
        sesion.execute(text("DELETE FROM document_messages"))
        sesion.commit()


def _pedido(db: Session, confirmado: bool = True, **datos) -> VentaPedido:
    """Two routers at 100 and one cable at 50."""
    lineas = [
        VentaPedidoLinea(renglon=1, item_id=7, descripcion="Router demo", cantidad=2, precio_neto=100, iva=21),
        VentaPedidoLinea(
            renglon=2, item_id=8, descripcion="Cable demo", cantidad=1, precio_neto=50, iva=Decimal("10.5")
        ),
    ]
    pedido = VentaPedido(**{"pricing_cust_id": 501, "sm_id": 3, "creado_por_usuario_id": 1, "lineas": lineas, **datos})
    db.add(pedido)
    db.flush()
    if confirmado:
        servicio.confirmar(db, pedido.id)
    db.commit()
    return pedido


def _facturar(db: Session, pedido: VentaPedido, numero: int = 1, cantidades=None, **cambios) -> VentaDocumento:
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR, cantidades)
    servicio.registrar_emision(db, factura.id, **_comprobante(numero, **cambios))
    db.commit()
    return factura


def _stock(db: Session, pedido: VentaPedido, estado: str) -> None:
    caminos = {
        PENDIENTE: [],
        NO_APLICA: [(NO_APLICA, {})],
        ENVIANDO: [(ENVIANDO, {"gbp_documento": "remito"})],
    }
    caminos[INCIERTO] = [*caminos[ENVIANDO], (INCIERTO, {})]
    caminos[CREADO] = [*caminos[ENVIANDO], (CREADO, GBP)]
    for hacia, datos in caminos[estado]:
        servicio.mover_stock(db, pedido.id, pedido.stock_estado, hacia, **datos)
    db.commit()


def test_the_migration_and_the_models_are_the_same(engine) -> None:
    propias = {modelo.__tablename__ for modelo in MODELOS}

    def solo_propias(objeto, nombre, tipo, reflejado, comparado) -> bool:
        return tipo != "table" or nombre in propias

    with engine.connect() as conn:
        opciones = {"include_object": solo_propias, "compare_type": True}
        assert compare_metadata(MigrationContext.configure(conn, opts=opciones), VentaPedido.metadata) == []
        # What the comparison does not see: the checks. Postgres writes both the same way.
        consulta = text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE contype = 'c' AND conrelid = ANY(CAST(:tablas AS regclass[]))"
        )
        de_la_migracion = dict(conn.execute(consulta, {"tablas": list(propias)}).tuples().all())
        conn.rollback()
        conn.execute(text("SET LOCAL search_path TO pg_temp"))
        conn.execute(text("CREATE TEMP TABLE usuarios (id int PRIMARY KEY)"))
        conn.execute(text("CREATE TEMP TABLE odoo_clientes (pricing_cust_id int PRIMARY KEY)"))
        conn.execute(text("CREATE TEMP TABLE etiquetas_envio (id int PRIMARY KEY)"))
        for modelo in MODELOS:
            ddl = str(CreateTable(modelo.__table__).compile(dialect=conn.dialect))
            conn.exec_driver_sql(ddl.replace("CREATE TABLE", "CREATE TEMP TABLE"))
        del_modelo = dict(conn.execute(consulta, {"tablas": [f"pg_temp.{t}" for t in propias]}).tuples().all())
        conn.rollback()
    assert len(del_modelo) == 24
    assert de_la_migracion == del_modelo


# --- The pedido --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("falta", ["pricing_cust_id", "sm_id", "lineas"])
def test_a_venta_por_fuera_is_confirmed_only_when_complete(db, falta) -> None:
    pedido = _pedido(db, confirmado=False, **{falta: [] if falta == "lineas" else None})
    with pytest.raises(CambioInvalido):
        servicio.confirmar(db, pedido.id)


def test_what_was_edited_is_kept_when_it_is_confirmed(db) -> None:
    pedido = _pedido(db, confirmado=False)
    servicio.abrir_para_editar(db, pedido.id).sm_id = 9
    assert servicio.confirmar(db, pedido.id).sm_id == 9
    with pytest.raises(CambioInvalido):
        servicio.confirmar(db, pedido.id)
    with pytest.raises(PedidoNoEncontrado):
        servicio.confirmar(db, 0)


@pytest.mark.parametrize("accion", [servicio.abrir_para_editar, servicio.anular])
def test_a_pedido_is_corrected_or_abandoned_only_while_nothing_came_out_of_it(db, accion) -> None:
    enviado = _pedido(db)
    factura = servicio.nueva_factura(db, enviado.id, RECEPTOR)
    with pytest.raises(CambioInvalido, match=f"document {factura.id}"):
        accion(db, enviado.id)
    servicio.registrar_rechazo(db, factura.id, "CUIT inválido")
    assert accion(db, enviado.id).estado in (BORRADOR, ANULADO)

    con_stock = _pedido(db, canal="tn", canal_pedido="T1")
    _stock(db, con_stock, INCIERTO)
    with pytest.raises(CambioInvalido, match="stock"):
        accion(db, con_stock.id)


def test_an_abandoned_pedido_does_nothing_else(db) -> None:
    pedido = _pedido(db)
    servicio.anular(db, pedido.id)
    for accion in (
        lambda: servicio.abrir_para_editar(db, pedido.id),
        lambda: servicio.nueva_factura(db, pedido.id, RECEPTOR),
        lambda: servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito"),
        lambda: servicio.reintentar_stock(db, pedido.id, PENDIENTE, "x", datetime.now(UTC)),
    ):
        with pytest.raises(CambioInvalido):
            accion()


def test_a_pedido_with_documents_is_never_deleted(db) -> None:
    pedido = _pedido(db)
    _facturar(db, pedido)
    for tabla, columna in (("ventas_pedidos", "id"), ("odoo_clientes", "pricing_cust_id")):
        with pytest.raises(exc.IntegrityError):
            db.execute(text(f"DELETE FROM {tabla} WHERE {columna} IN (501, :id)"), {"id": pedido.id})
        db.rollback()


# --- Its documents -----------------------------------------------------------------------------------------------


def test_the_whole_pedido_in_one_invoice(db) -> None:
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR, usuario_id=1)
    assert (factura.estado, factura.creado_por_usuario_id) == (ENVIANDO, 1)
    assert isinstance(factura.clave, uuid.UUID)
    assert (factura.receptor_cust_id, factura.receptor_documento, factura.cotizacion) == (501, "20000000001", 1)
    assert [(ln.item_id, ln.cantidad, ln.precio_neto, ln.iva) for ln in factura.lineas] == [
        (7, 2, 100, 21),
        (8, 1, 50, Decimal("10.5")),
    ]
    servicio.registrar_emision(db, factura.id, qr="https://example.com/qr", **_comprobante())
    db.commit()
    assert (factura.estado, factura.total, factura.qr) == (EMITIDO, Decimal("297.25"), "https://example.com/qr")
    assert pedido.documentos == [factura]
    with pytest.raises(CambioInvalido, match="nothing left"):
        servicio.nueva_factura(db, pedido.id, RECEPTOR)


def test_a_pedido_invoiced_in_parts(db) -> None:
    pedido = _pedido(db)
    router, cable = (ln.id for ln in pedido.lineas)
    primera = _facturar(db, pedido, 1, {router: Decimal(1)})
    assert servicio.por_facturar(db, pedido.id) == {router: 1, cable: 1}
    with pytest.raises(CambioInvalido, match="more than"):
        servicio.nueva_factura(db, pedido.id, RECEPTOR, {router: Decimal(2)})
    segunda = servicio.nueva_factura(db, pedido.id, RECEPTOR)  # the rest; it counts from before it is sent
    assert [(ln.pedido_linea_id, ln.cantidad) for ln in segunda.lineas] == [(router, 1), (cable, 1)]
    assert primera.clave != segunda.clave
    assert servicio.por_facturar(db, pedido.id) == {}


@pytest.mark.parametrize("cantidades", [{}, {1: Decimal(0)}, {1: Decimal(-1)}])
def test_a_document_of_nothing_is_not_made(db, cantidades) -> None:
    with pytest.raises(ValueError):
        servicio.nueva_factura(db, _pedido(db).id, RECEPTOR, cantidades)


def test_an_invoice_credited_in_parts(db) -> None:
    pedido = _pedido(db)
    router, cable = (ln.id for ln in pedido.lineas)
    factura = _facturar(db, pedido)
    nota = servicio.nueva_nota_credito(db, factura.id, {router: Decimal(1)})
    assert (nota.origen_id, nota.receptor_documento, nota.cotizacion) == (factura.id, "20000000001", 1)
    assert nota.clave != factura.clave
    # Its answer may be lost: what it has is taken until it is known.
    assert servicio.por_acreditar(db, factura.id) == {router: 1, cable: 1}
    with pytest.raises(CambioInvalido, match="more than"):
        servicio.nueva_nota_credito(db, factura.id, {router: Decimal(2)})
    servicio.registrar_emision(db, nota.id, **_comprobante(1, tipo="3", odoo_move_id=200))
    servicio.registrar_emision(
        db, servicio.nueva_nota_credito(db, factura.id).id, **_comprobante(2, tipo="3", odoo_move_id=201)
    )
    with pytest.raises(CambioInvalido, match="nothing left"):
        servicio.nueva_nota_credito(db, factura.id)
    assert servicio.por_facturar(db, pedido.id) == {router: 2, cable: 1}


def test_only_an_issued_invoice_is_credited(db) -> None:
    factura = servicio.nueva_factura(db, _pedido(db).id, RECEPTOR)
    with pytest.raises(CambioInvalido):
        servicio.nueva_nota_credito(db, factura.id)
    servicio.registrar_emision(db, factura.id, **_comprobante())
    nota = servicio.nueva_nota_credito(db, factura.id)
    servicio.registrar_emision(db, nota.id, **_comprobante(tipo="3", odoo_move_id=200))
    with pytest.raises(CambioInvalido):
        servicio.nueva_nota_credito(db, nota.id)


def test_a_refused_invoice_is_corrected_and_sent_again_with_its_key(db) -> None:
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    clave = factura.clave
    servicio.registrar_rechazo(db, factura.id, "x" * 900)
    assert (factura.estado, len(factura.ultimo_error)) == (RECHAZADO, 500)
    # The same number of line, another product: the pedido was corrected.
    abierto = servicio.abrir_para_editar(db, pedido.id)
    abierto.moneda = "USD"
    abierto.lineas.clear()
    db.flush()
    abierto.lineas.append(
        VentaPedidoLinea(renglon=1, item_id=9, descripcion="Switch demo", cantidad=4, precio_neto=30, iva=21)
    )
    servicio.confirmar(db, pedido.id)
    with pytest.raises(ValueError, match="receiver"):
        servicio.reenviar(db, factura.id)
    servicio.reenviar(db, factura.id, Receptor("CUIT", "20000000002", "Monotributista", Decimal(1200)))
    db.commit()
    assert (factura.clave, factura.estado, factura.ultimo_error) == (clave, ENVIANDO, None)
    assert (factura.moneda, factura.cotizacion, factura.receptor_documento) == ("USD", 1200, "20000000002")
    assert [(ln.item_id, ln.cantidad) for ln in factura.lineas] == [(9, 4)]
    with pytest.raises(CambioInvalido):
        servicio.reenviar(db, factura.id, RECEPTOR)


def test_a_refused_credit_note_is_sent_again(db) -> None:
    factura = _facturar(db, _pedido(db))
    nota = servicio.nueva_nota_credito(db, factura.id)
    servicio.registrar_rechazo(db, nota.id, "fecha")
    with pytest.raises(ValueError, match="invoice's receiver"):
        servicio.reenviar(db, nota.id, RECEPTOR)
    assert servicio.reenviar(db, nota.id).estado == ENVIANDO
    assert len(nota.lineas) == 2


def test_a_document_closed_by_a_person_does_not_stop_the_pedido(db) -> None:
    """Odoo never sends the key of a solved one again (`solve` in the addon): it is invoiced with another."""
    pedido = _pedido(db)
    perdida = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.reintentar_documento(db, perdida.id, "no answer", None)
    with pytest.raises(ValueError):
        servicio.resolver_a_mano(db, perdida.id, "  ", 1)
    servicio.resolver_a_mano(db, perdida.id, "ARCA does not have it", 1)
    assert (perdida.estado, perdida.resuelto_por_usuario_id) == (CERRADO, 1)
    nueva = _facturar(db, pedido)
    assert (nueva.estado, nueva.clave != perdida.clave) == (EMITIDO, True)
    with pytest.raises(CambioInvalido):
        servicio.reenviar(db, perdida.id, RECEPTOR)
    # It had been issued after all: it is never lost, with the other one there too.
    servicio.registrar_emision(db, perdida.id, **_comprobante(2))
    assert (perdida.estado, servicio.por_facturar(db, pedido.id)) == (EMITIDO, {})
    with pytest.raises(CambioInvalido):
        servicio.registrar_emision(db, perdida.id, **_comprobante(3))


def test_the_note_of_an_invoice_whose_sale_was_corrected_since_has_all_its_lines(db) -> None:
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.registrar_rechazo(db, factura.id, "fecha")
    servicio.abrir_para_editar(db, pedido.id).lineas.clear()
    db.flush()
    db.expire_all()
    servicio.registrar_emision(db, factura.id, **_comprobante())
    nota = servicio.nueva_nota_credito(db, factura.id)
    assert [(ln.item_id, ln.cantidad) for ln in nota.lineas] == [(ln.item_id, ln.cantidad) for ln in factura.lineas]
    assert len(nota.lineas) == 2


def test_a_person_finds_out_that_it_had_been_issued(db) -> None:
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.resolver_a_mano(db, factura.id, "It is in ARCA's page", 1, **_comprobante())
    assert (factura.estado, factura.resuelto_nota) == (EMITIDO, "It is in ARCA's page")
    assert servicio.por_facturar(db, pedido.id) == {}


def test_a_lost_answer_is_counted_and_the_document_stays(db) -> None:
    factura = servicio.nueva_factura(db, _pedido(db).id, RECEPTOR)
    cuando = datetime.now(UTC) + timedelta(minutes=5)
    servicio.reintentar_documento(db, factura.id, "timeout", cuando)
    servicio.reintentar_documento(db, factura.id, "timeout", cuando)
    assert (factura.estado, factura.intentos, factura.proximo_intento_el) == (ENVIANDO, 2, cuando)
    servicio.registrar_emision(db, factura.id, **_comprobante())
    assert (factura.intentos, factura.ultimo_error) == (0, None)
    assert factura.proximo_intento_el <= datetime.now(UTC)  # its PDF is asked for now
    for accion in (
        lambda: servicio.registrar_rechazo(db, factura.id, "late"),
        lambda: servicio.reintentar_documento(db, factura.id, "late", None),
        lambda: servicio.resolver_a_mano(db, factura.id, "late", 1),
    ):
        with pytest.raises(CambioInvalido):
            accion()
    with pytest.raises(PedidoNoEncontrado):
        servicio.registrar_rechazo(db, 0, "x")


def test_an_issued_document_has_all_its_data(db) -> None:
    factura = servicio.nueva_factura(db, _pedido(db).id, RECEPTOR)
    sin_cae = _comprobante()
    del sin_cae["cae"]
    for datos in (sin_cae, _comprobante(moneda="USD")):
        with pytest.raises(ValueError):
            servicio.registrar_emision(db, factura.id, **datos)
        assert factura.estado == ENVIANDO
    with pytest.raises(exc.IntegrityError):
        servicio.registrar_emision(db, factura.id, **_comprobante(cae=None))


def test_the_chat_tells_each_document_and_each_failure_once(db) -> None:
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    for _ in range(2):  # not one line per attempt
        servicio.reintentar_documento(db, factura.id, "timeout", None)
    servicio.registrar_rechazo(db, factura.id, "CUIT inválido")
    servicio.reenviar(db, factura.id, RECEPTOR)
    servicio.registrar_emision(db, factura.id, **_comprobante())
    nota = servicio.nueva_nota_credito(db, factura.id)
    servicio.reintentar_documento(db, nota.id, "timeout", None)
    servicio.resolver_a_mano(db, nota.id, "ARCA no la tiene", 1)
    db.flush()
    historial = db.query(DocumentMessage).order_by(DocumentMessage.id).all()
    assert {(m.document_kind, m.document_id, m.kind) for m in historial} == {("sales_order", pedido.id, "event")}
    assert [(m.body, m.author_user_id) for m in historial] == [
        ("Confirmó la venta", None),
        ("La factura de prueba se envió y todavía no hay respuesta", None),
        ("No se pudo emitir la factura de prueba: CUIT inválido", None),
        ("Se emitió la factura A 00001-00000001", None),
        ("La nota de crédito de prueba se envió y todavía no hay respuesta", None),
        ("Cerró la nota de crédito que no tuvo respuesta. ARCA no la tiene", 1),
    ]


def test_two_at_once_do_not_invoice_the_same_thing(db, engine) -> None:
    pedido_id = _pedido(db).id
    with sessionmaker(bind=engine, autoflush=False)() as otra:
        servicio.nueva_factura(otra, pedido_id, RECEPTOR)
        db.execute(text("SET LOCAL lock_timeout = '200ms'"))
        with pytest.raises(exc.OperationalError):
            servicio.nueva_factura(db, pedido_id, RECEPTOR)
        db.rollback()
        otra.commit()
    with pytest.raises(CambioInvalido, match="nothing left"):
        servicio.nueva_factura(db, pedido_id, RECEPTOR)


@pytest.mark.parametrize(
    "cambio",
    [
        "estado = 'emitido'",
        "estado = 'cerrado'",
        "estado = 'otro'",
        "cae = '1'",
        "cotizacion = 1200",  # it is in ARS
        "clase = 'nota_credito'",  # of no invoice
        "origen_id = id",  # an invoice credits nothing
    ],
)
def test_the_database_refuses_a_document_that_makes_no_sense(db, cambio) -> None:
    factura = servicio.nueva_factura(db, _pedido(db).id, RECEPTOR)
    with pytest.raises(exc.IntegrityError):
        db.execute(text(f"UPDATE ventas_documentos SET {cambio} WHERE id = :id"), {"id": factura.id})


def test_the_database_refuses_an_environment_that_does_not_exist(db) -> None:
    with pytest.raises(exc.IntegrityError):
        _facturar(db, _pedido(db), ambiente="test")


def test_a_note_belongs_to_the_pedido_of_its_invoice(db) -> None:
    ajena = _facturar(db, _pedido(db))
    factura = _facturar(db, _pedido(db), 2)
    nota = servicio.nueva_nota_credito(db, factura.id)
    with pytest.raises(exc.IntegrityError):
        db.execute(text("UPDATE ventas_documentos SET origen_id = :o WHERE id = :n"), {"o": ajena.id, "n": nota.id})


@pytest.mark.parametrize("repetido", ["clave", "odoo_move_id", "numero"])
def test_nothing_belongs_to_two_documents(db, repetido) -> None:
    primera, segunda = _facturar(db, _pedido(db)), _facturar(db, _pedido(db), 2)
    with pytest.raises(exc.IntegrityError):
        db.execute(
            text(
                f"UPDATE ventas_documentos SET {repetido} = "
                f"(SELECT {repetido} FROM ventas_documentos WHERE id = :a) WHERE id = :b"
            ),
            {"a": primera.id, "b": segunda.id},
        )


# --- Its stock ---------------------------------------------------------------------------------------------------


def test_an_order_of_the_channel_is_in_gbp_before_it_is_invoiced(db) -> None:
    """Tienda Nube's and ML's: no seller, and the customer comes later."""
    pedido = _pedido(db, canal="tn", canal_pedido="T1", pricing_cust_id=None, sm_id=None)
    servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="pedido")
    servicio.mover_stock(db, pedido.id, ENVIANDO, CREADO, **GBP)
    with pytest.raises(CambioInvalido, match="customer"):
        servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.asignar_cliente(db, pedido.id, 501)
    factura = _facturar(db, pedido)
    with pytest.raises(CambioInvalido, match="document"):
        servicio.asignar_cliente(db, pedido.id, 501)
    assert (pedido.stock_estado, pedido.gbp_soh_id, factura.estado) == (CREADO, 5000, EMITIDO)


def _acreditar(db: Session, factura: VentaDocumento, numero: int, cantidades=None) -> VentaDocumento:
    nota = servicio.nueva_nota_credito(db, factura.id, cantidades)
    servicio.registrar_emision(db, nota.id, **_comprobante(numero, tipo="3", odoo_move_id=200 + numero))
    db.commit()
    return nota


def test_a_credited_channel_order_is_invoiced_again(db) -> None:
    """It comes in once, so there is no new order to make: the buyer asked for the invoice with other data."""
    db.execute(text("INSERT INTO odoo_clientes VALUES (502) ON CONFLICT DO NOTHING"))
    pedido = _pedido(db, canal="ml", canal_pedido="2000001")
    router, cable = (ln.id for ln in pedido.lineas)
    factura = _facturar(db, pedido)
    nota = servicio.nueva_nota_credito(db, factura.id, {router: Decimal(1)})
    # A note whose answer is missing frees nothing: it may not exist.
    assert servicio.por_facturar(db, pedido.id) == {}
    servicio.registrar_emision(db, nota.id, **_comprobante(1, tipo="3", odoo_move_id=201))
    assert servicio.por_facturar(db, pedido.id) == {router: 1}
    with pytest.raises(CambioInvalido, match="document"):
        servicio.asignar_cliente(db, pedido.id, 502)  # part of it is still invoiced to the first one
    _acreditar(db, factura, 2)
    assert servicio.por_facturar(db, pedido.id) == {router: 2, cable: 1}

    servicio.asignar_cliente(db, pedido.id, 502)
    otra = _facturar(db, pedido, 2)
    assert (otra.receptor_cust_id, factura.receptor_cust_id) == (502, 501)
    assert servicio.por_facturar(db, pedido.id) == {}
    assert servicio.por_acreditar(db, factura.id) == {}
    assert servicio.por_acreditar(db, otra.id) == {router: 2, cable: 1}


def test_a_credited_order_is_not_reassigned_while_something_is_being_sent(db) -> None:
    pedido = _pedido(db, canal="ml", canal_pedido="2000001")
    _acreditar(db, _facturar(db, pedido), 1)
    servicio.nueva_factura(db, pedido.id, RECEPTOR, {pedido.lineas[0].id: Decimal(1)})
    with pytest.raises(CambioInvalido, match="document"):
        servicio.asignar_cliente(db, pedido.id, 501)


def test_the_customer_of_a_confirmed_venta_por_fuera_is_changed_by_correcting_it(db) -> None:
    db.execute(text("INSERT INTO odoo_clientes VALUES (502) ON CONFLICT DO NOTHING"))
    pedido = _pedido(db)
    with pytest.raises(CambioInvalido, match="borrador"):
        servicio.asignar_cliente(db, pedido.id, 502)
    servicio.abrir_para_editar(db, pedido.id)
    assert servicio.asignar_cliente(db, pedido.id, 502).pricing_cust_id == 502


def test_a_credited_venta_por_fuera_is_corrected_and_invoiced_again(db) -> None:
    pedido = _pedido(db)
    factura = _facturar(db, pedido)
    nota = servicio.nueva_nota_credito(db, factura.id)
    for accion in (servicio.abrir_para_editar, servicio.anular):  # the note may still be refused
        with pytest.raises(CambioInvalido, match="document"):
            accion(db, pedido.id)
    servicio.registrar_emision(db, nota.id, **_comprobante(1, tipo="3", odoo_move_id=201))
    servicio.abrir_para_editar(db, pedido.id)
    pedido.lineas.clear()
    db.flush()
    pedido.lineas.append(
        VentaPedidoLinea(renglon=1, item_id=7, descripcion="Router demo", cantidad=5, precio_neto=100, iva=21)
    )
    servicio.confirmar(db, pedido.id)
    assert servicio.por_facturar(db, pedido.id) == {pedido.lineas[0].id: 5}
    otra = _facturar(db, pedido, 2)
    assert servicio.en_vigor(db, pedido.id) == {otra.id}
    with pytest.raises(CambioInvalido, match="document"):
        servicio.anular(db, pedido.id)
    # The first invoice and its note are out of the way of the stock.
    assert servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito").stock_estado == ENVIANDO


def test_an_invoice_found_issued_after_its_pedido_was_corrected_is_in_force(db) -> None:
    """Its lines have no line of the pedido any more, so it looks as if nothing had been invoiced."""
    pedido = _pedido(db)
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.registrar_rechazo(db, factura.id, "ARCA said no")
    servicio.abrir_para_editar(db, pedido.id)
    pedido.lineas.clear()
    db.flush()
    servicio.registrar_emision(db, factura.id, **_comprobante(1))
    assert servicio.en_vigor(db, pedido.id) == {factura.id}
    with pytest.raises(CambioInvalido, match="document"):
        servicio.anular(db, pedido.id)
    _acreditar(db, factura, 1)
    assert servicio.en_vigor(db, pedido.id) == set()
    assert servicio.anular(db, pedido.id, motivo="Demo").estado == ANULADO


def test_an_invoice_credited_in_part_is_in_force(db) -> None:
    pedido = _pedido(db)
    factura = _facturar(db, pedido)
    nota = _acreditar(db, factura, 1, {pedido.lineas[0].id: Decimal(1)})
    assert servicio.en_vigor(db, pedido.id) == {factura.id, nota.id}
    with pytest.raises(CambioInvalido, match="document"):
        servicio.abrir_para_editar(db, pedido.id)


def test_a_corrected_pedido_discounts_its_stock_again(db) -> None:
    pedido = _pedido(db)
    servicio.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA)
    assert servicio.abrir_para_editar(db, pedido.id).stock_estado == PENDIENTE
    servicio.confirmar(db, pedido.id)
    _facturar(db, pedido)
    servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito")


@pytest.mark.parametrize("cantidad", [None, Decimal(1)])
def test_a_channel_order_invoiced_again_keeps_what_a_person_said_of_its_stock(db, cantidad) -> None:
    """Other invoice data does not change the goods: GBP may have that sale by another way, and it would go down twice."""
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    primera = _facturar(db, pedido)
    servicio.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA)
    _acreditar(db, primera, 1, cantidad and {pedido.lineas[0].id: cantidad})
    _facturar(db, pedido, 2)
    assert pedido.stock_estado == NO_APLICA


def test_a_channel_order_without_gbp_document_stays_so_when_first_invoiced(db) -> None:
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    servicio.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA)
    _facturar(db, pedido)
    assert pedido.stock_estado == NO_APLICA


def test_a_stock_marked_by_mistake_goes_back(db) -> None:
    pedido = _pedido(db)
    _facturar(db, pedido)
    servicio.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA)
    assert servicio.mover_stock(db, pedido.id, NO_APLICA, PENDIENTE).stock_intentos == 0


def test_a_channel_order_comes_in_once(db) -> None:
    _pedido(db, canal="ml", canal_pedido="2000001")
    _pedido(db, canal="tn", canal_pedido="2000001")
    with pytest.raises(exc.IntegrityError):
        _pedido(db, canal="ml", canal_pedido="2000001")
    db.rollback()
    with pytest.raises(exc.IntegrityError):
        _pedido(db, canal="ml")


def test_por_fuera_the_stock_goes_after_the_whole_invoice(db) -> None:
    pedido = _pedido(db)
    router = pedido.lineas[0].id

    def descontar() -> VentaPedido:
        return servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito")

    with pytest.raises(CambioInvalido, match="wholly"):
        descontar()
    _facturar(db, pedido, 1, {router: Decimal(1)})
    with pytest.raises(CambioInvalido, match="wholly"):
        descontar()
    resto = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    with pytest.raises(CambioInvalido, match="not issued yet"):
        descontar()
    servicio.registrar_emision(db, resto.id, **_comprobante(2))
    assert descontar().stock_estado == ENVIANDO


def test_a_test_invoice_or_a_credited_one_does_not_discount_real_stock(db) -> None:
    """And neither of them leaves the pedido pending for ever."""
    de_prueba = _pedido(db)
    _facturar(db, de_prueba, ambiente="homologation")
    acreditado = _pedido(db)
    servicio.nueva_nota_credito(db, _facturar(db, acreditado, 2).id)
    for pedido in (de_prueba, acreditado):
        with pytest.raises(CambioInvalido, match="homologation"):
            servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito")
        assert servicio.mover_stock(db, pedido.id, PENDIENTE, NO_APLICA).stock_estado == NO_APLICA


@pytest.mark.parametrize("desde", list(TRANSICIONES_STOCK))
def test_only_the_drawn_changes_of_stock_are_possible(db, desde) -> None:
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    _stock(db, pedido, desde)
    for hacia in set(TRANSICIONES_STOCK) - set(TRANSICIONES_STOCK[desde]):
        with pytest.raises(CambioInvalido):
            servicio.mover_stock(db, pedido.id, desde, hacia)
    assert pedido.stock_estado == desde


def test_an_uncertain_gbp_document_is_never_sent_again_without_looking(db) -> None:
    assert ENVIANDO not in TRANSICIONES_STOCK[INCIERTO]
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    _stock(db, pedido, INCIERTO)
    servicio.reintentar_stock(db, pedido.id, INCIERTO, "GBP is down", datetime.now(UTC))
    servicio.mover_stock(db, pedido.id, INCIERTO, PENDIENTE, error="GBP does not have it")
    servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO)
    servicio.mover_stock(db, pedido.id, ENVIANDO, PENDIENTE, error="GBP said no")
    assert (pedido.stock_intentos, pedido.stock_ultimo_error) == (3, "GBP said no")


@pytest.mark.parametrize("estado", [ENVIANDO, CREADO, NO_APLICA])
def test_the_stock_is_not_retried_where_that_is_not_safe(db, estado) -> None:
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    _stock(db, pedido, estado)
    with pytest.raises(CambioInvalido):
        servicio.reintentar_stock(db, pedido.id, estado, "x", datetime.now(UTC))


@pytest.mark.parametrize(
    ("desde", "hacia", "datos"),
    [
        (PENDIENTE, ENVIANDO, {}),  # nobody chose the GBP document
        (PENDIENTE, ENVIANDO, {"gbp_documento": "nota"}),
        (ENVIANDO, CREADO, {"gbp_soh_id": 5000}),
    ],
)
def test_no_stock_state_without_its_data(db, desde, hacia, datos) -> None:
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    _stock(db, pedido, desde)
    with pytest.raises(exc.IntegrityError):
        servicio.mover_stock(db, pedido.id, desde, hacia, **datos)


def test_a_stock_step_does_not_write_what_is_not_its_own(db) -> None:
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    with pytest.raises(ValueError, match="gbp_soh_id"):
        servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito", gbp_soh_id=1)


def test_a_gbp_document_belongs_to_one_pedido(db) -> None:
    for numero in ("T1", "T2"):
        pedido = _pedido(db, canal="tn", canal_pedido=numero)
        if numero == "T1":
            _stock(db, pedido, CREADO)
    with pytest.raises(exc.IntegrityError):
        _stock(db, pedido, CREADO)


def test_an_interrupted_step_does_not_stay_forgotten(db) -> None:
    """The process may die right after it was written down that it is being sent."""
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    servicio.mover_stock(db, pedido.id, PENDIENTE, ENVIANDO, gbp_documento="remito")
    assert timedelta(minutes=4) < pedido.stock_proximo_intento_el - datetime.now(UTC) <= timedelta(minutes=5)
    # A document waits for its worker, and who takes it is given the same 5 minutes.
    ahora = datetime.now(UTC)
    assert factura.proximo_intento_el <= ahora
    assert servicio.apartar(db, factura.id, ahora)
    db.refresh(factura)
    assert factura.proximo_intento_el == ahora + timedelta(minutes=5)
    servicio.registrar_rechazo(db, factura.id, "CUIT inválido")
    # Not to be sent: to look whether it was issued after all.
    assert timedelta(minutes=9) < factura.proximo_intento_el - datetime.now(UTC) <= timedelta(minutes=10)
    assert servicio.reenviar(db, factura.id, RECEPTOR).proximo_intento_el <= datetime.now(UTC)


def test_dollars_are_never_sent_without_their_rate(db) -> None:
    pedido = _pedido(db, moneda="USD")
    with pytest.raises(ValueError, match="rate"):
        servicio.nueva_factura(db, pedido.id, RECEPTOR)
    con_cotizacion = Receptor("CUIT", "20000000001", "Responsable Inscripto", Decimal(1200))
    assert servicio.nueva_factura(db, pedido.id, con_cotizacion).cotizacion == 1200


def test_a_qr_without_the_rest_does_not_close_the_document(db) -> None:
    factura = servicio.nueva_factura(db, _pedido(db).id, RECEPTOR)
    with pytest.raises(ValueError):
        servicio.resolver_a_mano(db, factura.id, "It is there", 1, qr="https://example.com/qr")
    assert factura.estado == ENVIANDO


# --- Its lines ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cambio",
    [{"cantidad": 0}, {"precio_neto": -1}, {"iva": 0}, {"iva": 20}, {"renglon": 1}]
    + [{"price_mode": "a_ojo", "price_entered": 1}, {"price_mode": "markup"}, {"price_entered": 1}],
)
def test_a_line_the_invoice_would_refuse_is_not_saved(db, cambio) -> None:
    pedido = servicio.abrir_para_editar(db, _pedido(db).id)
    linea = {"renglon": 3, "item_id": 9, "descripcion": "Switch demo", "cantidad": 1, "precio_neto": 1, "iva": 21}
    pedido.lineas.append(VentaPedidoLinea(**{**linea, **cambio}))
    with pytest.raises(exc.IntegrityError):
        db.flush()


def test_a_price_without_vat_keeps_ten_decimals(db) -> None:
    pedido = _pedido(db, confirmado=False)
    pedido.lineas[0].precio_neto = Decimal("82.6446280992")  # 100 with 21 %
    db.commit()
    db.expire_all()
    assert pedido.lineas[0].precio_neto == Decimal("82.6446280992")


def test_a_real_document_is_never_called_a_test(db, monkeypatch) -> None:
    monkeypatch.setattr(servicio.settings, "ODOO_ARCA_AMBIENTE", "production")
    pedido = _pedido(db, canal="tn", canal_pedido="T1")
    factura = servicio.nueva_factura(db, pedido.id, RECEPTOR)
    assert servicio.nombre(factura) == "factura"
    factura.ambiente = "homologation"  # what it was issued in rules over what is set now
    assert servicio.nombre(factura) == "factura de prueba"
