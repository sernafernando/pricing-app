"""Deleting a purchase order (or a payment order) that other tables point to, on real foreign keys.

Order 434, 23/12: its OC-match jobs blocked the deletion and the user got an error 500, twice. On Postgres for its
locks, and for the ON DELETE rules as production has them. Invented data.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Iterator

import pytest
from fastapi import HTTPException
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.cc_proveedor_movimiento import CCProveedorMovimiento
from app.models.cheque import OrdenPagoCheque
from app.models.compra_adjunto import CompraAdjunto
from app.models.compra_evento import CompraEvento
from app.models.compras_papelera import ComprasPapelera
from app.models.configuracion import Configuracion
from app.models.dinero_a_cuenta import DineroACuenta
from app.models.imputacion import Imputacion
from app.models.oc_match_job import OcMatchJob, OcMatchRenglon
from app.models.orden_pago import OrdenPago
from app.models.pedido_compra import PedidoCompra
from app.models.pedido_compra_arribo_progreso import PedidoCompraArriboProgreso
from app.models.pedido_compra_factura import PedidoCompraFactura
from app.models.pedido_compra_ingresos import PedidoCompraIngreso
from app.models.pedido_compra_oc import PedidoCompraOc
from app.models.pedido_factura_documento import PedidoFacturaDocumento
from app.models.rol import Rol
from app.models.sell_in import SellInBonoMarca, SellInCompra, SellInCompraItem, SellInCompraPedido
from app.models.tactical import Tactical, TacticalCobranza, TacticalFacturaPendiente
from app.models.usuario import Usuario
from app.services import compras_papelera_service as papelera
from app.services.oc_match import worker
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

PARENTS = ("empresas", "proveedores", "cajas", "caja_movimientos", "caja_documentos", "bancos_empresa",
           "banco_movimientos", "cheques")  # fmt: skip
STUBS = [
    *[f"CREATE TABLE {t} (id INTEGER PRIMARY KEY)" for t in PARENTS],
    *[f"INSERT INTO {t} (id) VALUES (1)" for t in PARENTS],
    "CREATE TABLE productos_erp (item_id INTEGER PRIMARY KEY)",
]
TABLES = [
    m.__table__
    for m in (
        Rol, Usuario, OrdenPago, PedidoCompra, PedidoCompraOc, PedidoCompraFactura, PedidoFacturaDocumento, PedidoCompraIngreso,
        PedidoCompraArriboProgreso, CompraAdjunto, OcMatchJob, OcMatchRenglon, CompraEvento, ComprasPapelera,
        Configuracion, Imputacion, CCProveedorMovimiento, DineroACuenta, OrdenPagoCheque,
        Tactical, TacticalCobranza, SellInBonoMarca, SellInCompra, SellInCompraItem, SellInCompraPedido,
        TacticalFacturaPendiente,
    )
]  # fmt: skip
# etiquetas_envio belongs to Envíos and drags its whole module: only the columns this reads, with the real constraint.
LABELS = (
    "CREATE TABLE etiquetas_envio (id SERIAL PRIMARY KEY,"
    " pedido_compra_id BIGINT REFERENCES pedidos_compra(id) ON DELETE RESTRICT)"
)
# A table that nobody taught this service about.
UNKNOWN = "CREATE TABLE tabla_nueva (pedido_id BIGINT REFERENCES pedidos_compra(id), op_id BIGINT REFERENCES ordenes_pago(id))"


@pytest.fixture(scope="module")
def pg() -> Iterator[Engine]:
    with throwaway_schema("eliminar_compra", TABLES, STUBS) as engine:
        with engine.begin() as conn:
            conn.execute(text(LABELS))
            conn.execute(text(UNKNOWN))
        with sessionmaker(bind=engine)() as session:
            rol = Rol(codigo="DEMO", nombre="Demo")
            session.add(rol)
            session.flush()
            session.add(Usuario(id=1, username="demo", nombre="Demo", rol_id=rol.id))
            session.commit()
        yield engine


@pytest.fixture()
def db(pg: Engine) -> Iterator[Session]:
    with sessionmaker(bind=pg)() as session:
        yield session
        session.rollback()
    with pg.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE tabla_nueva, etiquetas_envio, pedidos_compra, ordenes_pago, compras_adjuntos, compras_papelera CASCADE"
            )
        )


def _pedido(db: Session, numero: str = "P-01-2026-00434") -> int:
    p = PedidoCompra(
        numero=numero,
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto=Decimal("100"),
        estado="borrador",
        creado_por_id=1,
    )
    db.add(p)
    db.commit()
    return int(p.id)


def _op(db: Session) -> int:
    op = OrdenPago(
        numero="OP-01-2026-00001",
        empresa_id=1,
        proveedor_id=1,
        moneda="ARS",
        monto_total=Decimal("100"),
        modo_imputacion="a_cuenta",
        estado="anulado",
        creado_por_id=1,
    )
    db.add(op)
    db.flush()
    db.execute(text("UPDATE ordenes_pago SET updated_at = :d"), {"d": datetime.now(UTC) - timedelta(days=60)})
    db.commit()
    db.expire_all()
    return int(op.id)


def _job(db: Session, pedido_id: int, status: str) -> OcMatchJob:
    adj = CompraAdjunto(
        entidad_tipo="pedido_compra", entidad_id=pedido_id, nombre_archivo="a.pdf", path_archivo="a.pdf"
    )
    db.add(adj)
    db.flush()
    started = datetime.now(UTC) if status == "running" else None
    job = OcMatchJob(pedido_id=pedido_id, attachment_id=adj.id, status=status, started_at=started)
    db.add(job)
    db.flush()
    db.add(OcMatchRenglon(job_id=job.id, indice=0))
    db.commit()
    return job


def _count(db: Session, table: str) -> int:
    return int(db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def _eliminar_pedido(db: Session, pedido_id: int) -> ComprasPapelera:
    return papelera.eliminar_pedido(db, pedido_id=pedido_id, user_id=1, motivo="prueba")


def test_match_jobs_go_with_the_order_whatever_their_status(db: Session) -> None:
    pedido_id = _pedido(db)
    for status in ("done", "error", "skipped", "queued", "running"):
        _job(db, pedido_id, status)
    row = _eliminar_pedido(db, pedido_id)
    db.commit()
    assert row.entidad_id_original == pedido_id
    assert [_count(db, t) for t in ("pedidos_compra", "compras_oc_match_jobs", "compras_oc_match_renglones")] == [
        0,
        0,
        0,
    ]
    assert _count(db, "compras_adjuntos") == 5  # the files are not the job's: as before


def test_only_the_jobs_of_that_order_go(db: Session) -> None:
    pedido_id = _pedido(db)
    _job(db, pedido_id, "done")
    otro = _pedido(db, "P-01-2026-00435")
    _job(db, otro, "done")
    _eliminar_pedido(db, pedido_id)
    db.commit()
    assert db.execute(text("SELECT pedido_id FROM compras_oc_match_jobs")).scalars().all() == [otro]


def test_the_worker_of_a_deleted_job_drops_its_result(
    db: Session, pg: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job was reading the file when its order was deleted: nothing comes back and its workbook goes."""
    from contextlib import contextmanager

    @contextmanager
    def background() -> Iterator[Session]:
        with sessionmaker(bind=pg)() as session:
            yield session
            session.commit()

    monkeypatch.setattr(worker, "get_background_db", background)
    monkeypatch.setattr(worker.settings, "COMPRAS_OC_MATCH_DIR", str(tmp_path))
    (tmp_path / "r.xlsx").write_bytes(b"x")
    pedido_id = _pedido(db)
    job = _job(db, pedido_id, "running")
    job_id, started = job.id, job.started_at
    _eliminar_pedido(db, pedido_id)
    db.commit()
    worker._write_progress_phase(job_id, "matching", started)
    worker._persist(job_id, {"renglones": []}, "acta", "r.xlsx", None, claimed_started_at=started, extracted={})
    assert _count(db, "compras_oc_match_jobs") == 0
    assert not (tmp_path / "r.xlsx").exists()


def test_a_worker_saving_right_then_neither_deadlocks_nor_fails(db: Session, pg: Engine) -> None:
    """The worker holds its job and then wants the order; the deletion takes them in the same sequence."""
    pedido_id = _pedido(db)
    job_id = _job(db, pedido_id, "running").id
    db.rollback()
    outcome: list[object] = []
    pids: list[int] = []

    def delete() -> None:
        with sessionmaker(bind=pg)() as other:
            try:
                other.execute(text("SET LOCAL lock_timeout = '15s'"))
                pids.append(other.execute(text("SELECT pg_backend_pid()")).scalar_one())
                _eliminar_pedido(other, pedido_id)
                other.commit()
                outcome.append("deleted")
            except Exception as exc:  # noqa: BLE001 — the test reads it
                outcome.append(exc)

    with sessionmaker(bind=pg)() as saving:
        saving.execute(text("UPDATE compras_oc_match_jobs SET status = 'done' WHERE id = :id"), {"id": job_id})
        thread = threading.Thread(target=delete)
        thread.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:  # until the deletion waits for the worker
            with pg.connect() as conn:
                waiting = conn.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND pid = ANY(:pids)"),
                    {"pids": pids},
                ).scalar_one()
            if waiting:
                break
            time.sleep(0.05)
        assert waiting, "the deletion never waited for the worker"
        saving.execute(text("SELECT id FROM pedidos_compra WHERE id = :id FOR UPDATE"), {"id": pedido_id})
        saving.commit()
        thread.join(20)
    assert outcome == ["deleted"]


@pytest.mark.parametrize(
    ("sql", "says"),
    [
        ("INSERT INTO etiquetas_envio (pedido_compra_id) VALUES (:id)", "etiqueta de retiro"),
        (
            "INSERT INTO pedido_compra_ingresos (pedido_id, cantidad_recibida, usuario_id) VALUES (:id, 1, 1)",
            "mercadería recibida",
        ),
        (
            "INSERT INTO pedido_compra_arribo_progreso (pedido_id, pod_id, cantidad, usuario_id) VALUES (:id, 1, 1, 1)",
            "retiros o recepciones parciales",
        ),
        ("INSERT INTO tabla_nueva (pedido_id) VALUES (:id)", "otros datos"),
    ],
)
def test_what_must_block_an_order_says_so_and_deletes_nothing(db: Session, sql: str, says: str) -> None:
    pedido_id = _pedido(db)
    _job(db, pedido_id, "done")
    db.execute(text(sql), {"id": pedido_id})
    db.commit()
    with pytest.raises(HTTPException) as error:
        _eliminar_pedido(db, pedido_id)
    db.rollback()
    assert error.value.status_code == 409
    assert says in error.value.detail
    assert [_count(db, t) for t in ("pedidos_compra", "compras_oc_match_jobs", "compras_papelera")] == [1, 1, 0]


@pytest.mark.parametrize(
    ("sql", "says"),
    [
        (
            "INSERT INTO dinero_a_cuenta (proveedor_id, empresa_id, monto, moneda, origen_op_id, creado_por_id)"
            " VALUES (1, 1, 5, 'ARS', :id, 1)",
            "dinero a cuenta",
        ),
        (
            "INSERT INTO orden_pago_cheque (orden_pago_id, cheque_id, monto_op_moneda, created_at) VALUES (:id, 1, 5, now())",
            "cheques",
        ),
        ("INSERT INTO tabla_nueva (op_id) VALUES (:id)", "otros datos"),
    ],
)
def test_what_must_block_a_payment_order_says_so_and_deletes_nothing(db: Session, sql: str, says: str) -> None:
    op_id = _op(db)
    db.execute(text(sql), {"id": op_id})
    db.commit()
    with pytest.raises(HTTPException) as error:
        papelera.eliminar_op(db, op_id=op_id, user_id=1, motivo="prueba")
    db.rollback()
    assert error.value.status_code == 409
    assert says in error.value.detail
    assert [_count(db, t) for t in ("ordenes_pago", "compras_papelera")] == [1, 0]


def test_a_payment_order_with_nothing_related_is_deleted(db: Session) -> None:
    papelera.eliminar_op(db, op_id=_op(db), user_id=1, motivo="prueba")
    db.commit()
    assert _count(db, "ordenes_pago") == 0
