"""Commission groups (owner 18/12): "no tengo forma de crear grupos nuevos … Error al crear grupo".

Creating a group must work like the 13 loaded with explicit ids (prod's sequence lagged behind them: 500), take its
classic % and write it into every existing version (the ML metrics cron re-aggregates past sales with the version valid
at the sale date), and versions must accept every group, not exactly 13. Runs in a throwaway Postgres schema."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.database import get_db
from app.main import app
from app.models.comision_config import GrupoComision, SubcategoriaGrupo
from app.models.comision_versionada import ComisionAdicionalCuota, ComisionBase, ComisionVersion
from app.models.usuario import RolUsuario
from tests.services.ml_ads.test_contributions_migration import run_migration, throwaway_schema

pytestmark = pytest.mark.postgres

MIGRATION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "20270160_commission_groups_sequence.py"
TABLES = [
    GrupoComision.__table__,
    SubcategoriaGrupo.__table__,
    ComisionVersion.__table__,
    ComisionBase.__table__,
    ComisionAdicionalCuota.__table__,
]
ADICIONALES = [{"cuotas": c, "adicional": a} for c, a in ((3, 4.0), (6, 7.5), (9, 10.0), (12, 12.5))]


def _build(eng) -> None:
    GrupoComision.metadata.create_all(eng, tables=TABLES)
    with Session(eng) as db:
        # Like prod: the 13 groups were loaded with explicit ids, so the id sequence never moved.
        db.add_all(GrupoComision(id=i, nombre=f"Grupo {i}", activo=True) for i in range(1, 14))
        for vid, desde, hasta, activo in (
            (1, date(2026, 6, 1), date(2026, 9, 1), False),
            (2, date(2026, 9, 2), None, True),
        ):
            db.add(ComisionVersion(id=vid, nombre=f"v{vid}", fecha_desde=desde, fecha_hasta=hasta, activo=activo))
            db.flush()
            db.add_all(ComisionBase(version_id=vid, grupo_id=i, comision_base=12.5) for i in range(1, 14))
            db.add_all(ComisionAdicionalCuota(version_id=vid, **a) for a in ADICIONALES)
        db.commit()
        db.execute(text("SELECT setval('comisiones_versiones_id_seq', 2)"))
        db.commit()


@pytest.fixture()
def pg():
    with throwaway_schema(_build) as eng:
        session = sessionmaker(bind=eng)()
        try:
            yield session
        finally:
            session.close()
            app.dependency_overrides.clear()


@pytest.fixture()
def migrado(pg):
    run_migration(pg.get_bind(), "upgrade", MIGRATION)
    return pg


def _cliente(db) -> TestClient:
    admin = SimpleNamespace(id=1, rol=RolUsuario.ADMIN, rol_codigo="ADMIN", email="admin@example.com")

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: admin
    return TestClient(app, raise_server_exceptions=False)


def _bases(db, grupo_id):
    db.expire_all()
    filas = db.query(ComisionBase).filter(ComisionBase.grupo_id == grupo_id).order_by(ComisionBase.version_id)
    return [(f.version_id, float(f.comision_base)) for f in filas]


def _crear(c, nombre="Grupo 14", rate=12.5):
    return c.post("/api/admin/grupos-comision", json={"nombre": nombre, "commission_rate": rate})


def test_crear_un_grupo_le_da_el_siguiente_id_y_su_porcentaje_en_todas_las_versiones(migrado):
    resp = _crear(_cliente(migrado))
    assert resp.status_code == 201, resp.text
    assert resp.json()["id"] == 14
    assert _bases(migrado, 14) == [(1, 12.5), (2, 12.5)]


def test_con_la_secuencia_atrasada_avisa_claro_y_no_escribe_nada(pg):
    db = pg
    resp = _crear(_cliente(db))
    assert resp.status_code == 409
    assert "Grupo 14" in resp.text
    db.expire_all()
    assert db.query(GrupoComision).count() == 13
    assert db.query(ComisionBase).count() == 26


@pytest.mark.parametrize(
    "nombre, rate, codigo",
    [
        ("Grupo 3", 13.0, 409),
        ("   ", 13.0, 422),
        ("Grupo 14", -1, 422),
        ("Grupo 14", 101, 422),
        ("Grupo 14", None, 422),
    ],
)
def test_nombre_repetido_o_datos_invalidos_dan_4xx_y_no_escriben_nada(migrado, nombre, rate, codigo):
    resp = _cliente(migrado).post(
        "/api/admin/grupos-comision", json={"nombre": nombre, **({} if rate is None else {"commission_rate": rate})}
    )
    assert resp.status_code == codigo, resp.text
    migrado.expire_all()
    assert migrado.query(GrupoComision).count() == 13
    assert migrado.query(ComisionBase).count() == 26


def _version(grupos, rate=13.0, desde="2026-12-17"):
    return {
        "nombre": "Dic 2026",
        "fecha_desde": desde,
        "comisiones_base": [{"grupo_id": g, "comision_base": rate} for g in grupos],
        "adicionales_cuota": ADICIONALES,
    }


def test_una_version_nueva_acepta_los_14_grupos(migrado):
    c = _cliente(migrado)
    assert _crear(c).status_code == 201
    resp = c.post("/api/comisiones/nueva-version", json=_version(range(1, 15)))
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["comisiones_base"]) == 14
    assert _bases(migrado, 14)[-1] == (resp.json()["id"], 13.0)


def test_editar_la_version_activa_acepta_los_14_grupos(migrado):
    c = _cliente(migrado)
    assert _crear(c).status_code == 201
    resp = c.patch("/api/comisiones/version/2", json=_version(range(1, 15), rate=13.5, desde="2026-09-02"))
    assert resp.status_code == 200, resp.text
    assert _bases(migrado, 14) == [(1, 12.5), (2, 13.5)]


@pytest.mark.parametrize(
    "grupos",
    [list(range(1, 14)), [*range(1, 15), 14], [*range(1, 15), 99]],
    ids=["falta-el-14", "repetido", "inexistente"],
)
def test_una_version_sin_todos_los_grupos_se_rechaza_y_no_escribe(migrado, grupos):
    c = _cliente(migrado)
    assert _crear(c).status_code == 201
    resp = c.post("/api/comisiones/nueva-version", json=_version(grupos))
    assert resp.status_code == 400, resp.text
    migrado.expire_all()
    assert migrado.query(ComisionVersion).count() == 2
    assert migrado.get(ComisionVersion, 2).activo is True


# ── Item 5, owner: "no puedo asignarle comisiones nuevas tampoco no solo viejas, no las trae el asignador" ──
# A group created before this fix exists with no % in any version.


def _grupo_sin_porcentaje(db, gid=14):
    db.add(GrupoComision(id=gid, nombre=f"Grupo {gid}", activo=True))
    db.commit()


def test_un_grupo_sin_porcentaje_entra_en_una_version_nueva(migrado):
    _grupo_sin_porcentaje(migrado)
    resp = _cliente(migrado).post("/api/comisiones/nueva-version", json=_version(range(1, 15)))
    assert resp.status_code == 200, resp.text
    assert _bases(migrado, 14) == [(resp.json()["id"], 13.0)]


def test_su_porcentaje_se_completa_en_las_versiones_pasadas_sin_tocar_las_que_ya_lo_tienen(migrado):
    _grupo_sin_porcentaje(migrado)
    c = _cliente(migrado)
    nueva = c.post("/api/comisiones/nueva-version", json=_version(range(1, 15))).json()["id"]
    resp = c.post("/api/admin/grupos-comision/14/commission-rate", json={"commission_rate": 12.5})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"grupo_id": 14, "versions_filled": [1, 2]}
    assert _bases(migrado, 14) == [(1, 12.5), (2, 12.5), (nueva, 13.0)]
    # Nothing left to fill: a second call writes nothing.
    assert c.post("/api/admin/grupos-comision/14/commission-rate", json={"commission_rate": 99}).json() == {
        "grupo_id": 14,
        "versions_filled": [],
    }
    assert _bases(migrado, 14) == [(1, 12.5), (2, 12.5), (nueva, 13.0)]


@pytest.mark.parametrize(
    "gid, body, codigo", [(99, {"commission_rate": 12.5}, 404), (14, {"commission_rate": 101}, 422)]
)
def test_completar_el_porcentaje_de_un_grupo_inexistente_o_invalido_da_4xx(migrado, gid, body, codigo):
    _grupo_sin_porcentaje(migrado)
    assert _cliente(migrado).post(f"/api/admin/grupos-comision/{gid}/commission-rate", json=body).status_code == codigo
    assert _bases(migrado, 14) == []


# ── Item 6, owner: "y que me haga un editor de nombre de grupo que hoy no tiene" ──


def _renombrar(c, gid, nombre):
    return c.patch(f"/api/admin/grupos-comision/{gid}", json={"nombre": nombre})


def test_renombrar_un_grupo_guarda_el_nombre_sin_espacios_de_mas(migrado):
    resp = _renombrar(_cliente(migrado), 4, "  Computación  ")
    assert resp.status_code == 200, resp.text
    assert resp.json()["nombre"] == "Computación"
    migrado.expire_all()
    assert migrado.get(GrupoComision, 4).nombre == "Computación"


@pytest.mark.parametrize("nombre, codigo", [("Grupo 3", 409), (" Grupo 3 ", 409), ("   ", 422), ("", 422)])
def test_renombrar_con_un_nombre_repetido_o_vacio_da_4xx_y_no_cambia(migrado, nombre, codigo):
    assert _renombrar(_cliente(migrado), 4, nombre).status_code == codigo
    migrado.expire_all()
    assert migrado.get(GrupoComision, 4).nombre == "Grupo 4"


def test_renombrar_un_grupo_inexistente_da_404(migrado):
    assert _renombrar(_cliente(migrado), 99, "Nuevo").status_code == 404
