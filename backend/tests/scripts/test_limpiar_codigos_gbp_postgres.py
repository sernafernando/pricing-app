"""`limpiar_codigos_gbp`: cleans the edges of the stored codes, dry-run by default, only the plan somebody saw, with a
copy and an undo. The product rankings give one row per product and the same figures before, during and after the
cleanup. Invented data."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401
from app.api.deps import get_current_user
from app.api.endpoints import (
    dashboard_ml,
    dashboard_tplink,
    rentabilidad_buscar,
    rentabilidad_dashboard,
    rentabilidad_fuera,
    rentabilidad_tienda_nube,
    ventas_fuera_ml,
    ventas_ml,
    ventas_tienda_nube,
)
from app.core.database import Base, get_async_db, get_db
from app.scripts import limpiar_codigos_gbp as limpiar
from app.scripts.sync_ageing import _resolve_codigo_map
from app.services.ventas_fuera_pdf.carga import productos_por_codigo
from tests.services.sell._schema import throwaway_schema

pytestmark = pytest.mark.postgres

EAN = "7790000000017"
SUCIO = f"{EAN}    "
RANGO = {"from_date": "2026-10-01", "to_date": "2026-10-31"}
FECHAS = {"fecha_desde": "2026-10-01", "fecha_hasta": "2026-10-31"}
AHORA = datetime(2026, 12, 30, 16, 0, 0)
TODAS = limpiar.DATOS + limpiar.VENTAS


def _columnas(tabla: str) -> str:
    """The model's columns without its constraints: these tests write only the columns they read."""
    dialecto, columnas = postgresql.dialect(), []
    for c in Base.metadata.tables[tabla].columns:
        tipo = "TEXT" if type(c.type).__name__ in ("Enum", "Vector") else c.type.compile(dialect=dialecto)
        columnas.append(f'"{c.name}" {tipo}')
    return ", ".join(columnas)


TABLAS = {tabla for tabla, _, _ in TODAS} | {
    "productos_erp",
    "marcas_pm",
    "usuarios",
    "tb_commercial_transactions",
    "offsets_ganancia",
    "offset_grupo_filtros",
    "offset_grupo_consumo",
    "offset_individual_consumo",
    "pricing_constants",
    "vendedores_excluidos",
}


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    stubs = [f"CREATE TABLE IF NOT EXISTS {t} ({_columnas(t)})" for t in sorted(TABLAS)]
    with throwaway_schema("limpiar_codigos", [], stubs) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with engine.begin() as conn:
        for nombre in conn.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")).all():
            if "_backup_" in nombre:
                conn.execute(text(f"DROP TABLE {nombre}"))
            elif nombre in TABLAS:
                conn.execute(text(f"DELETE FROM {nombre}"))
    with sessionmaker(bind=engine)() as session:
        yield session


def _alta(db: Session, tabla: str, **valores: Any) -> None:
    columnas = ", ".join(valores)
    db.execute(text(f"INSERT INTO {tabla} ({columnas}) VALUES ({', '.join(f':{c}' for c in valores)})"), valores)
    db.commit()


def _venta(db: Session, n: int, codigo: str) -> None:
    """The sale `n` of product 501 in every sales copy: 1 unit of $1000 with cost 600."""
    fecha = datetime(2026, 10, 10 + n, 12, tzinfo=UTC)
    comun = {"item_id": 501, "codigo": codigo, "descripcion": "DEMO", "marca": "MARCA", "cantidad": 1}
    comun |= {"monto_total": 1000, "fecha_venta": fecha}
    ml = comun | {
        "id": n,
        "categoria": "CAT",
        "ganancia": 400,
        "costo_total_sin_iva": 600,
        "monto_limpio": 1000,
        "is_cancelled": False,
    }
    _alta(db, "ml_ventas_metricas", **ml)
    _alta(db, "tplink_ventas_metricas", **ml)
    _alta(db, "ventas_fuera_ml_metricas", **comun, id=n, signo=1, categoria="CAT")
    _alta(db, "ventas_tienda_nube_metricas", **comun, id=n, signo=1)
    _alta(
        db,
        "ventas_ml",
        id_venta=n,
        item_id=501,
        codigo_item=codigo,
        descripcion="DEMO",
        marca="MARCA",
        cantidad=1,
        monto_total=1000,
        fecha=fecha,
    )


def _datos(db: Session, codigo: str) -> None:
    _alta(db, "tb_item", comp_id=1, item_id=501, item_code=codigo)
    _alta(db, "rma_caso_items", id=1, ean=codigo)
    _alta(db, "rma_control_deposito_items", id=1, ean=codigo)
    _alta(db, "markups_tienda_producto", id=1, codigo="MGN-000 BK")
    _alta(db, "calculos_pricing", id=1, ean=f"\u00a0{EAN}")


def _cliente(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app = FastAPI()
    routers = (
        dashboard_ml,
        dashboard_tplink,
        rentabilidad_buscar,
        rentabilidad_dashboard,
        rentabilidad_fuera,
        rentabilidad_tienda_nube,
        ventas_fuera_ml,
        ventas_ml,
        ventas_tienda_nube,
    )
    for modulo in routers:
        app.include_router(modulo.router, prefix="/api")
    monkeypatch.setattr(dashboard_tplink, "require_store_ids_for_clave", lambda *_a, **_k: [1])

    def sesion() -> Iterator[Session]:
        with sessionmaker(bind=engine)() as session:
            yield session

    app.dependency_overrides[get_db] = app.dependency_overrides[get_async_db] = sesion
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=7, es_superadmin=True, activo=True, sm_id=None, rol_codigo="SUPERADMIN", _permisos_cache=set()
    )
    return TestClient(app)


LECTURAS = {
    "/dashboard-ml/top-productos": FECHAS,
    "/dashboard-tplink/top-productos": FECHAS,
    "/ventas-ml/detalladas": RANGO,
    "/ventas-tienda-nube/top-productos": RANGO,
    "/ventas-fuera-ml/top-productos": RANGO,
    "/rentabilidad": FECHAS | {"productos": "501"},
    "/rentabilidad/buscar-productos": FECHAS | {"q": EAN},
    "/rentabilidad-fuera": FECHAS | {"productos": "501"},
    "/rentabilidad-fuera/buscar-productos": FECHAS | {"q": EAN},
    "/rentabilidad-tienda-nube": FECHAS | {"productos": "501"},
    "/rentabilidad-tienda-nube/buscar-productos": FECHAS | {"q": EAN},
}


def _lecturas(cliente: TestClient) -> dict[str, Any]:
    respuestas = {}
    for path, params in LECTURAS.items():
        respuesta = cliente.get(f"/api{path}", params=params)
        assert respuesta.status_code == 200, (path, respuesta.text)
        respuestas[path] = respuesta.json()
    return respuestas


def _valores(db: Session) -> list[tuple]:
    db.rollback()
    return [tuple(f) for t, c, k in TODAS for f in db.execute(text(f"SELECT '{t}', {k[-1]}, {c} FROM {t} ORDER BY 2"))]


def _aplicar(db: Session, tablas=TODAS, ahora: datetime = AHORA) -> str:
    return limpiar.aplicar(db, tablas, limpiar.codigo_del_plan(limpiar.planear(db, tablas)), ahora)


def test_the_rankings_say_the_same_before_during_and_after(engine: Engine, db: Session, monkeypatch) -> None:
    cliente = _cliente(engine, monkeypatch)
    # A fixed $100 of the product: counted once, however many rows its codes would make.
    _alta(
        db,
        "offsets_ganancia",
        id=1,
        item_id=501,
        monto=100,
        tipo_offset="monto_fijo",
        moneda="ARS",
        fecha_desde=datetime(2026, 10, 1).date(),
        estado="activa",
        aplica_ml=True,
        aplica_fuera=True,
        aplica_tienda_nube=True,
    )
    for n in (1, 2):
        _venta(db, n, SUCIO)
    antes = _lecturas(cliente)

    # During: the entry is already clean and the old sales are not.
    db.execute(text("DELETE FROM ml_ventas_metricas WHERE id = 2"))
    for tabla in ("tplink_ventas_metricas", "ventas_fuera_ml_metricas", "ventas_tienda_nube_metricas"):
        db.execute(text(f"DELETE FROM {tabla} WHERE id = 2"))
    db.execute(text("DELETE FROM ventas_ml WHERE id_venta = 2"))
    db.commit()
    _venta(db, 2, EAN)
    durante = _lecturas(cliente)

    backup = _aplicar(db)
    despues = _lecturas(cliente)
    limpiar.deshacer(db, backup)

    assert antes == durante == despues == _lecturas(cliente)
    for path in LECTURAS:
        filas = antes[path]["cards"] if "cards" in antes[path] else antes[path]
        assert len(filas) == 1, path
        assert EAN in str(filas) and SUCIO not in str(filas), path
    for path in ("/rentabilidad", "/rentabilidad-fuera", "/rentabilidad-tienda-nube"):
        assert antes[path]["totales"]["offset_total"] == 100, path
    assert antes["/ventas-fuera-ml/top-productos"][0]["monto_total"] == 2000


@pytest.mark.parametrize("producto", [SUCIO, EAN, f"{EAN}\t"])
@pytest.mark.parametrize("linea", [SUCIO, EAN, f"{EAN}\u00a0"])
def test_a_line_of_a_sale_finds_its_product_whatever_side_has_the_spaces(db: Session, producto, linea) -> None:
    _alta(db, "productos_erp", item_id=501, codigo=producto, marca="MARCA")

    productos = productos_por_codigo(db, {linea, "OTRO"})

    assert {codigo: p.item_id for codigo, p in productos.items()} == {linea: 501}


@pytest.mark.parametrize("producto", [SUCIO, EAN, f"{EAN}\u00a0"])
def test_the_ageing_query_finds_a_product_not_cleaned_yet(db: Session, producto) -> None:
    _alta(db, "productos_erp", item_id=501, codigo=producto)

    assert _resolve_codigo_map(db, {SUCIO}) == {EAN: 501}


def test_the_dry_run_shows_the_plan_and_writes_nothing(engine: Engine, db: Session, capsys) -> None:
    _datos(db, SUCIO)
    _venta(db, 1, SUCIO)
    antes = _valores(db)

    limpiar.main([], sessionmaker(bind=engine))
    datos = capsys.readouterr().out
    assert _valores(db) == antes

    db.execute(text("UPDATE tb_item SET item_code = :limpio"), {"limpio": EAN})
    db.commit()
    antes = _valores(db)
    limpiar.main(["--ventas"], sessionmaker(bind=engine))
    ventas = capsys.readouterr().out
    assert _valores(db) == antes

    assert "Valores a limpiar: 4" in datos and "ml_ventas_metricas" not in datos
    assert f"{SUCIO!r} -> {EAN!r}" in datos
    assert "--ventas --aplicar --codigo" in ventas and "--ventas" not in datos
    assert "Valores a limpiar: 5" in ventas and "tb_item" not in ventas


def test_it_writes_the_plan_it_showed_and_the_undo_puts_everything_back(engine: Engine, db: Session, capsys) -> None:
    _datos(db, SUCIO)
    _venta(db, 1, SUCIO)
    antes = _valores(db)
    limpiar.main([], sessionmaker(bind=engine))
    codigo = capsys.readouterr().out.split("--codigo ")[1].strip()

    limpiar.main(["--aplicar", "--codigo", codigo], sessionmaker(bind=engine))
    backup = capsys.readouterr().out.split("--deshacer ")[1].strip()

    ahora = {tabla: valor for tabla, _, valor in _valores(db)}
    assert ahora["tb_item"] == ahora["rma_caso_items"] == ahora["rma_control_deposito_items"] == EAN
    assert ahora["calculos_pricing"] == EAN
    assert ahora["markups_tienda_producto"] == "MGN-000 BK"  # the space in the middle is the code's
    assert ahora["ml_ventas_metricas"] == SUCIO  # the sales copies need their own option
    assert limpiar.planear(db, limpiar.DATOS) == []

    limpiar.main(["--deshacer", backup], sessionmaker(bind=engine))
    assert "Valores devueltos: 4." in capsys.readouterr().out
    assert _valores(db) == antes


def test_the_undo_leaves_what_changed_since(db: Session) -> None:
    _datos(db, SUCIO)
    backup = _aplicar(db, limpiar.DATOS)
    db.execute(text("UPDATE rma_caso_items SET ean = 'OTRO'"))
    db.commit()

    assert limpiar.deshacer(db, backup) == (3, 1)
    assert db.scalar(text("SELECT ean FROM rma_caso_items")) == "OTRO"


def test_it_refuses_a_plan_that_is_not_the_one_shown(db: Session) -> None:
    _datos(db, SUCIO)
    codigo = limpiar.codigo_del_plan(limpiar.planear(db, limpiar.DATOS))
    _alta(db, "rma_caso_items", id=2, ean=SUCIO)
    antes = _valores(db)

    with pytest.raises(limpiar.NoSePuede, match="cambiaron"):
        limpiar.aplicar(db, limpiar.DATOS, codigo, AHORA)
    assert _valores(db) == antes


def test_the_sales_copies_wait_for_the_item_copy(engine: Engine, db: Session, capsys) -> None:
    """New sales copy the code from `tb_item`: cleaned first, the sales copies would get dirty again."""
    _datos(db, SUCIO)
    _venta(db, 1, SUCIO)
    antes = _valores(db)

    limpiar.main(["--ventas"], sessionmaker(bind=engine))
    salida = capsys.readouterr().out
    assert "tb_item todavía tiene 1" in salida and "--codigo" not in salida
    with pytest.raises(limpiar.NoSePuede, match="tb_item"):
        _aplicar(db, limpiar.VENTAS)
    assert _valores(db) == antes

    _aplicar(db, limpiar.DATOS)
    _aplicar(db, limpiar.VENTAS, datetime(2026, 12, 30, 16, 5, 0))
    assert limpiar.planear(db, TODAS) == []


def test_a_value_that_changes_while_it_writes_leaves_everything_as_it_was(db: Session, monkeypatch) -> None:
    _datos(db, SUCIO)
    antes, escribir = _valores(db), limpiar._escribir
    monkeypatch.setattr(limpiar, "_escribir", lambda db, tabla, *a: tabla == "tb_item" and escribir(db, tabla, *a))

    with pytest.raises(limpiar.NoSePuede, match="no se guardó nada"):
        _aplicar(db, limpiar.DATOS)

    assert _valores(db) == antes
    assert (
        db.scalar(
            text(
                "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'codigos_gbp_backup_%'"
                " AND schemaname = current_schema()"
            )
        )
        == 0
    )


def test_a_code_of_only_spaces_ends_empty_like_in_the_syncs(db: Session) -> None:
    _alta(db, "rma_caso_items", id=1, ean="   ")
    _aplicar(db, limpiar.DATOS)
    assert db.scalar(text("SELECT ean FROM rma_caso_items")) == ""


def test_it_refuses_while_the_products_still_have_the_spaces(engine: Engine, db: Session, capsys) -> None:
    """The entry fix is not deployed, or the product sync has not run since: GBP's copy would get dirty again."""
    _datos(db, SUCIO)
    _alta(db, "productos_erp", item_id=501, codigo=SUCIO)
    antes = _valores(db)

    limpiar.main([], sessionmaker(bind=engine))
    salida = capsys.readouterr().out
    assert "productos_erp todavía tiene 1" in salida and "--codigo" not in salida
    with pytest.raises(limpiar.NoSePuede, match="productos_erp"):
        _aplicar(db, limpiar.DATOS)
    assert _valores(db) == antes


def test_it_refuses_when_two_products_would_end_with_the_same_code(engine: Engine, db: Session, capsys) -> None:
    _datos(db, SUCIO)
    _alta(db, "tb_item", comp_id=1, item_id=502, item_code=EAN)
    antes = _valores(db)

    limpiar.main([], sessionmaker(bind=engine))
    salida = capsys.readouterr().out
    assert "TODAVÍA NO SE PUEDE APLICAR" in salida and "--codigo" not in salida
    with pytest.raises(limpiar.NoSePuede, match="repetidos"):
        _aplicar(db, limpiar.DATOS)
    assert _valores(db) == antes


@pytest.mark.parametrize(
    "tabla", ["", "ml_ventas_metricas", "codigos_gbp_backup_1; DROP TABLE x", f"codigos_gbp_backup_{'1' * 14}"]
)
def test_the_undo_only_takes_a_copy_of_this_script(engine: Engine, db: Session, tabla: str, capsys) -> None:
    with pytest.raises(SystemExit):
        limpiar.main(["--deshacer", tabla], sessionmaker(bind=engine))
    assert "no es una copia" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["--aplicar"],
        ["--codigo", "x"],
        ["--aplicar", "--codigo", "x", "--deshacer", "t"],
        ["--ventas", "--deshacer", "t"],
    ],
)
def test_applying_needs_the_code_of_the_dry_run(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        limpiar.parse_args(argv)
