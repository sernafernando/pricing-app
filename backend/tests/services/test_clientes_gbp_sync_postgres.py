"""No GBP customer is skipped by the customer syncs (clientes-noche).

Every night the customers created between the last run (21:55) and 05:30 were lost: at 06:00 both jobs start, one saves
the customers of the last 30 minutes, and the other, which read "from the highest number we hold", started after them.
GBP is faked at the HTTP call both jobs make; it answers `scriptCustomer` by change date or by number range, as the
real one. Invented data. "Now" is 06:00 of these tests.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.endpoints.erp_sync import sync_customers
from app.core.constants import BUSINESS_TIMEZONE
from app.models.cliente_condicion_iva import ClienteCondicionIva
from app.models.cliente_contacto import ClienteContacto, ClienteVendedor
from app.models.cliente_correccion import ClienteCorreccion
from app.models.odoo_cliente import OdooCliente
from app.models.partner_tax_status import PartnerTaxConfig
from app.models.tb_branch import TBBranch
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass
from app.models.tb_salesman import TBSalesman
from app.models.tb_state import TBState
from app.models.worker_job_state import WorkerJobState
from app.scripts.sync_customers_hybrid import sync_customers_hybrid
from app.scripts.sync_customers_incremental import leer_argumentos, sync_customers_incremental
from app.services import clientes_gbp_sync as servicio
from app.services.clientes_condicion_iva import condicion_iva_efectiva
from tests.services.sell._schema import USUARIOS, throwaway_schema

pytestmark = pytest.mark.postgres

TABLAS = [
    m.__table__
    for m in (
        TBCustomer,
        ClienteCorreccion,
        ClienteContacto,
        ClienteVendedor,
        WorkerJobState,
        ClienteCondicionIva,
        OdooCliente,
        PartnerTaxConfig,
        TBFiscalClass,
        TBState,
        TBBranch,
        TBSalesman,
    )
]
AHORA = datetime.now(ZoneInfo(BUSINESS_TIMEZONE)).replace(tzinfo=None, microsecond=0)
AYER_2155 = AHORA - timedelta(hours=8, minutes=5)


def hace(**kw: int) -> datetime:
    return AHORA - timedelta(**kw)


class Respuesta:
    def __init__(self, datos: Any) -> None:
        self._datos = datos

    def raise_for_status(self) -> None: ...

    def json(self) -> Any:
        return self._datos


class Gbp:
    """GBP's customers. `falla` replaces the answer: an exception is raised, anything else is returned."""

    def __init__(self) -> None:
        self.filas: dict[int, dict[str, Any]] = {}
        self.pedidos: list[dict[str, Any]] = []
        self.falla: Any = None
        self.falla_si: Any = lambda params: True

    def alta(self, cust_id: int, creado: datetime, cambio: Optional[datetime] = None, **campos: Any) -> None:
        self.filas[cust_id] = {
            "comp_id": 1,
            "cust_id": cust_id,
            "cust_name": f"Cliente {cust_id}",
            "cust_email": f"c{cust_id}@example.com",
            "cust_GBPComunityID": f"guid-{cust_id}",
            "cust_cd": creado.isoformat(),
            "cust_LastUpdate": (cambio or creado).isoformat(),
            **campos,
        }

    def editar(self, cust_id: int, cuando: datetime, **campos: Any) -> None:
        # GBP keeps the GUID of an edited customer.
        self.filas[cust_id].update(campos, cust_LastUpdate=cuando.isoformat())

    def responder(self, params: dict[str, Any]) -> Respuesta:
        self.pedidos.append(dict(params))
        if self.falla is not None and self.falla_si(params):
            if isinstance(self.falla, Exception):
                raise self.falla
            return Respuesta(self.falla)
        filas = list(self.filas.values())
        if "lastUpdate" in params:
            desde = datetime.fromisoformat(params["lastUpdate"])
            filas = [f for f in filas if datetime.fromisoformat(f["cust_LastUpdate"]) >= desde]
        if "fromCustID" in params:
            filas = [f for f in filas if int(params["fromCustID"]) <= f["cust_id"] <= int(params["toCustID"])]
        return Respuesta([dict(f) for f in filas] or [{"Column1": "sin datos"}])


@pytest.fixture()
def gbp(monkeypatch: pytest.MonkeyPatch) -> Gbp:
    falso = Gbp()

    async def get(self: Any, url: str, params: Any = None, **_: Any) -> Respuesta:
        return falso.responder(params)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr(servicio, "ARREGLO_DESDE", hace(days=2))
    return falso


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with throwaway_schema(
        "clientes_noche", TABLAS, [USUARIOS, "ALTER TABLE usuarios ADD nombre VARCHAR(255)"]
    ) as engine:
        yield engine


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE " + ", ".join(t.name for t in TABLAS) + " CASCADE"))


def tenemos(db: Session, cust_id: int, cambio: datetime, **campos: Any) -> None:
    db.add(
        TBCustomer(
            **{
                "comp_id": 1,
                "cust_id": cust_id,
                "cust_name": f"Cliente {cust_id}",
                "cust_gbpcomunityid": f"guid-{cust_id}",
                "cust_cd": cambio,
                "cust_lastupdate": cambio,
                **campos,
            }
        )
    )
    db.commit()


def ids(db: Session) -> list[int]:
    db.expire_all()
    return sorted(db.scalars(text("SELECT cust_id FROM tb_customer")))


def cliente(db: Session, cust_id: int) -> TBCustomer:
    db.expire_all()
    return db.get(TBCustomer, (1, cust_id))


def por_cambios(db: Session) -> dict[str, Any]:
    return asyncio.run(sync_customers_hybrid(db, 30))


def por_numero(db: Session) -> tuple[int, int]:
    return asyncio.run(sync_customers_incremental(db, batch_size=1000))


def la_noche(db: Session, gbp: Gbp) -> None:
    """100 was loaded at 21:55; 101-103 were created at night and 104 at 05:45. It is 06:00."""
    gbp.alta(100, AYER_2155)
    tenemos(db, 100, AYER_2155)
    for cust_id, horas in ((101, 7), (102, 4), (103, 1)):
        gbp.alta(cust_id, hace(hours=horas))
    gbp.alta(104, hace(minutes=15))


# --- the 06:00 case ---


@pytest.fixture(params=[BUSINESS_TIMEZONE, "UTC"])
def zona(request: pytest.FixtureRequest) -> Iterator[None]:
    """The cron sets Argentina's time; the worker and the API run in UTC."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TZ", request.param)
        time.tzset()
        yield
    time.tzset()


def test_las_altas_de_la_noche_entran_cuando_gana_el_job_por_cambios(db: Session, gbp: Gbp, zona: None) -> None:
    la_noche(db, gbp)
    por_cambios(db)
    por_numero(db)
    assert ids(db) == [100, 101, 102, 103, 104]


def test_el_job_por_numero_no_parte_del_numero_que_guardo_el_otro(db: Session, gbp: Gbp) -> None:
    """The one by number alone brings the night, though 104 is already here (saved by the other job)."""
    la_noche(db, gbp)
    tenemos(db, 104, hace(minutes=15))
    por_numero(db)
    assert ids(db) == [100, 101, 102, 103, 104]


def test_un_alta_hecha_en_pricing_no_tapa_las_anteriores(db: Session, gbp: Gbp) -> None:
    gbp.alta(200, hace(hours=1))
    tenemos(db, 200, hace(hours=1))
    por_numero(db)
    gbp.alta(201, hace(minutes=3))
    gbp.alta(202, hace(minutes=2))
    tenemos(db, 202, hace(minutes=2), cust_lastupdate=None)
    por_numero(db)
    assert ids(db) == [200, 201, 202]


# --- edits ---


def test_una_edicion_de_la_noche_entra_aunque_el_guid_sea_el_mismo(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30))
    tenemos(db, 100, hace(days=30))
    gbp.editar(100, hace(hours=5), cust_name="Nombre nuevo", sm_id=9)
    assert por_cambios(db)["actualizados"] == 1
    assert (cliente(db, 100).cust_name, cliente(db, 100).sm_id) == ("Nombre nuevo", 9)
    assert cliente(db, 100).cust_lastupdate == hace(hours=5)


EDITADOS = {
    "bra_id": 2,
    "cust_name": "Nombre nuevo",
    "cust_name1": "Razón social nueva",
    "fc_id": 6,
    "cust_taxNumber": "20111111112",
    "tnt_id": 80,
    "cust_address": "Calle nueva 1",
    "cust_city": "Ciudad nueva",
    "cust_zip": "1001",
    "country_id": 54,
    "state_id": 3,
    "cust_phone1": "111",
    "cust_cellPhone": "222",
    "cust_email": "nuevo@example.com",
    "sm_id": 9,
    "sm_id_2": 10,
    "cust_inactive": True,
    "prli_id": 4,
    "cust_MercadoLibreNickName": "NUEVO",
    "cust_MercadoLibreID": "333",
}


@pytest.mark.parametrize("hace_cuanto", [{"minutes": 2}, {"hours": 5}], ids=["de-dia", "de-noche"])
def test_toda_edicion_de_un_cliente_que_ya_estaba_entra_a_cualquier_hora(
    db: Session, gbp: Gbp, zona: None, hace_cuanto: dict[str, int]
) -> None:
    """Every field GBP can edit, twice, on an old customer with its GUID unchanged and both jobs running normally."""
    gbp.alta(100, hace(days=400))
    tenemos(db, 100, hace(days=400))
    por_numero(db)
    por_cambios(db)
    gbp.editar(100, hace(**hace_cuanto), **EDITADOS)
    por_numero(db)
    por_cambios(db)
    fila = cliente(db, 100)
    assert {campo: getattr(fila, campo.lower()) for campo in EDITADOS} == EDITADOS
    gbp.editar(100, hace(minutes=1), cust_name="Otra vez", cust_inactive=False)
    por_cambios(db)
    assert (cliente(db, 100).cust_name, cliente(db, 100).cust_inactive) == ("Otra vez", False)


def test_despues_de_un_corte_largo_retoma_desde_su_ultima_lectura_buena(db: Session, gbp: Gbp, monkeypatch) -> None:
    monkeypatch.setattr(servicio, "ARREGLO_DESDE", hace(days=60))
    gbp.alta(1, hace(days=20))
    por_cambios(db)
    gbp.alta(2, hace(days=19))
    gbp.editar(1, hace(days=10), cust_name="Editado en el corte")
    por_cambios(db)
    assert ids(db) == [1, 2]
    assert cliente(db, 1).cust_name == "Editado en el corte"


def test_una_fila_mas_vieja_que_la_nuestra_no_la_pisa(db: Session, gbp: Gbp) -> None:
    tenemos(db, 100, hace(minutes=5), cust_name="Al día")
    gbp.alta(100, hace(days=3), cambio=hace(minutes=20), cust_name="Vieja")
    assert por_cambios(db)["actualizados"] == 0
    assert cliente(db, 100).cust_name == "Al día"


# --- failed or empty reads ---

FALLAS = [
    pytest.param(httpx.ReadTimeout("lenta"), id="timeout"),
    pytest.param([{"error": "TOKEN Expired"}], id="error"),
    pytest.param([{"raw": "<html>"}], id="raw"),
    pytest.param({"detail": "x"}, id="no-lista"),
    pytest.param([], id="vacia"),
    pytest.param([{"Column1": "sin datos"}], id="column1"),
]


@pytest.mark.parametrize("falla", FALLAS)
def test_una_lectura_fallida_o_vacia_no_mueve_ningun_cursor(db: Session, gbp: Gbp, falla: Any) -> None:
    gbp.alta(100, hace(hours=20))
    por_cambios(db)
    por_numero(db)
    antes = cursores(db)
    assert len(antes) == 2
    gbp.alta(101, hace(hours=10))
    gbp.falla = falla
    por_cambios(db)
    try:
        por_numero(db)
    except Exception:  # noqa: BLE001 - the step may report it; what matters is the cursor
        pass
    assert cursores(db) == antes
    gbp.falla = None
    gbp.alta(102, hace(minutes=1))
    por_cambios(db)
    por_numero(db)
    assert ids(db) == [100, 101, 102]


def test_una_falla_se_informa(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=20))
    por_numero(db)
    gbp.falla = [{"error": "x"}]
    assert por_cambios(db)["error"]
    with pytest.raises(Exception):
        por_numero(db)


def test_un_cliente_que_no_se_puede_guardar_no_frena_a_los_demas_ni_se_saltea(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=20))
    por_cambios(db)
    por_numero(db)
    antes = cursores(db)
    gbp.alta(101, hace(hours=2), sm_id="no es un número")
    gbp.alta(102, hace(hours=1))
    assert por_cambios(db)["error"]
    with pytest.raises(Exception):
        por_numero(db)
    assert ids(db) == [100, 102]
    assert cursores(db) == antes
    gbp.editar(101, hace(hours=2), sm_id=4)
    por_numero(db)
    assert ids(db) == [100, 101, 102]


def test_un_rechazado_no_frena_los_tramos_siguientes(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=20))
    por_numero(db)
    antes = cursores(db)
    gbp.alta(101, hace(hours=2), sm_id="no es un número")
    for cust_id in (1500, 2500):
        gbp.alta(cust_id, hace(hours=1))
    with pytest.raises(servicio.ClientesSinGuardar):
        por_numero(db)
    assert ids(db) == [100, 1500, 2500]
    assert cursores(db) == antes


def test_un_texto_mas_largo_que_la_columna_se_corta(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=1), cust_zip="9" * 50)
    por_cambios(db)
    assert cliente(db, 100).cust_zip == "9" * 20


def test_una_fecha_futura_en_gbp_no_adelanta_el_cursor(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=1), cambio=AHORA + timedelta(days=400))
    por_cambios(db)
    gbp.alta(101, hace(minutes=5))
    por_cambios(db)
    assert ids(db) == [100, 101]


def cursores(db: Session) -> dict[str, Any]:
    db.expire_all()
    return {f.name: f.detail for f in db.query(WorkerJobState) if "cursor" in f.detail}


# --- what was corrected in Pricing ---


def test_la_condicion_de_iva_corregida_sigue_valiendo(db: Session, gbp: Gbp) -> None:
    db.add_all([TBFiscalClass(fc_id=1, fc_desc="Responsable Inscripto"), TBFiscalClass(fc_id=6, fc_desc="Monotributo")])
    db.add(
        ClienteCondicionIva(
            cust_id=100, condicion_fiscal="Responsable Inscripto", fc_id=1, condicion_origen="Monotributo"
        )
    )
    gbp.alta(100, hace(days=30), fc_id=6)
    tenemos(db, 100, hace(days=30), fc_id=6)
    gbp.editar(100, hace(hours=5), cust_name="Nombre nuevo")
    por_cambios(db)
    assert cliente(db, 100).cust_name == "Nombre nuevo"
    assert condicion_iva_efectiva(db, [100]) == {100: "Responsable Inscripto"}
    assert db.get(ClienteCondicionIva, 100).fc_id == 1


def test_los_datos_editados_en_pricing_no_se_pisan_y_el_resto_entra(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30))
    tenemos(db, 100, hace(days=30), created_at=hace(days=30), updated_at=hace(days=30))
    cliente(db, 100).cust_email = "corregido@example.com"  # as Clientes saves it: `updated_at` moves
    db.commit()
    gbp.editar(100, hace(hours=5), cust_email="viejo@example.com", sm_id=9)
    por_cambios(db)
    fila = cliente(db, 100)
    assert (fila.cust_email, fila.sm_id) == ("corregido@example.com", 9)


def test_lo_corregido_en_pricing_minutos_despues_del_alta_tampoco_se_pisa(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=6))
    por_cambios(db)
    db.execute(
        text("UPDATE tb_customer SET cust_email = 'corregido@example.com', updated_at = created_at + interval '5 min'")
    )
    db.commit()
    gbp.editar(100, hace(hours=5), sm_id=9)
    por_cambios(db)
    assert (cliente(db, 100).cust_email, cliente(db, 100).sm_id) == ("corregido@example.com", 9)


@pytest.mark.parametrize("creado", [{"days": 30}, {"hours": 26}, {"minutes": 40}], ids=["viejo", "ayer", "recien"])
@pytest.mark.parametrize("minutos", [15, 31])
def test_los_que_toco_el_sync_viejo_hasta_el_deploy_no_cuentan_como_editados(
    db: Session, gbp: Gbp, creado: dict[str, int], minutos: int
) -> None:
    """Whenever the deploy is: the old sync completed the GUID up to 30 minutes after adding the customer, and that
    moved `updated_at`."""
    alta = datetime.now(timezone.utc) - timedelta(**creado)
    gbp.alta(100, hace(**creado))
    tenemos(db, 100, hace(**creado), created_at=alta, updated_at=alta + timedelta(minutes=minutos))
    gbp.editar(100, hace(minutes=5), cust_name="Nombre nuevo")
    por_cambios(db)
    assert cliente(db, 100).cust_name == "Nombre nuevo"


def test_el_corte_se_anota_en_la_primera_corrida_y_no_se_mueve(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(hours=6))
    por_cambios(db)
    db.expire_all()
    corte = db.get(WorkerJobState, servicio.CORTE).detail
    por_numero(db)
    asyncio.run(servicio.sincronizar_completo(db))
    db.expire_all()
    assert db.get(WorkerJobState, servicio.CORTE).detail == corte


def test_una_edicion_de_gbp_no_marca_al_cliente_como_editado_en_pricing(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30))
    tenemos(db, 100, hace(days=30), created_at=hace(days=30), updated_at=hace(days=30))
    for nombre, horas in (("Uno", 5), ("Dos", 3)):
        gbp.editar(100, hace(hours=horas), cust_name=nombre)
        por_cambios(db)
        assert cliente(db, 100).cust_name == nombre


@pytest.mark.parametrize("dia", ["2025-12-11", "2026-01-13"])
def test_las_cargas_masivas_viejas_no_cuentan_como_edicion_en_pricing(db: Session, gbp: Gbp, dia: str) -> None:
    gbp.alta(100, hace(days=700))
    tenemos(
        db,
        100,
        hace(days=700),
        created_at=datetime(2025, 12, 3, tzinfo=timezone.utc),
        updated_at=datetime.fromisoformat(dia + "T15:00:00+00:00"),
    )
    gbp.editar(100, hace(hours=5), cust_name="Nombre nuevo")
    por_cambios(db)
    assert cliente(db, 100).cust_name == "Nombre nuevo"


# --- the weekly full ---


def completo(db: Session) -> dict[str, Any]:
    return asyncio.run(servicio.sincronizar_completo(db, lote=100))


def test_el_completo_lee_todos_los_clientes_por_tramos(db: Session, gbp: Gbp) -> None:
    gbp.alta(5, hace(days=900))
    tenemos(db, 5, hace(days=900))
    gbp.alta(350, hace(days=1))
    tenemos(db, 350, hace(days=1))
    gbp.editar(5, hace(hours=30), cust_name="Editado")
    gbp.alta(349, hace(days=1))
    gbp.alta(420, hace(hours=20))
    resultado = completo(db)
    assert ids(db) == [5, 349, 350, 420]
    assert cliente(db, 5).cust_name == "Editado"
    assert (resultado["nuevos"], resultado["actualizados"], resultado["error"]) == (2, 1, None)
    tramos = [(p["fromCustID"], p["toCustID"]) for p in gbp.pedidos]
    assert tramos == [(1, 100), (101, 200), (201, 300), (301, 400), (401, 500), (501, 600)]


def test_el_completo_pone_al_dia_a_los_viejos_y_solo_cuenta_los_que_faltan(db: Session, gbp: Gbp) -> None:
    """The ones missing since before the fix are loaded apart."""
    gbp.alta(1, hace(days=20))
    gbp.alta(2, hace(days=30), cambio=hace(days=10), cust_name="Editado hace mucho")
    tenemos(db, 2, hace(days=30))
    gbp.alta(3, hace(days=20))
    tenemos(db, 3, hace(days=20))
    resultado = completo(db)
    assert (resultado["viejos_que_faltan"], resultado["actualizados"]) == (1, 1)
    assert ids(db) == [2, 3]
    assert cliente(db, 2).cust_name == "Editado hace mucho"


def test_un_tramo_que_falla_no_frena_el_completo_y_se_informa(db: Session, gbp: Gbp) -> None:
    tenemos(db, 50, hace(days=3))
    tenemos(db, 250, hace(days=3))
    gbp.alta(50, hace(days=3))
    gbp.alta(250, hace(days=3))
    gbp.alta(251, hace(hours=20))
    gbp.falla, gbp.falla_si = [], lambda params: params["fromCustID"] == 1  # empty where we hold a customer
    resultado = completo(db)
    assert ids(db) == [50, 250, 251]
    assert "1-100" in resultado["error"]


def test_el_completo_no_mueve_los_cursores_de_los_otros(db: Session, gbp: Gbp) -> None:
    gbp.alta(1, hace(hours=20))
    completo(db)
    assert cursores(db) == {}


# --- asked for by hand (the sync button) ---


def test_pedir_un_rango_a_mano_no_pisa_lo_editado_en_pricing_ni_mueve_cursores(db: Session, gbp: Gbp) -> None:
    gbp.alta(100, hace(days=30))
    tenemos(db, 100, hace(days=30), created_at=hace(days=30), updated_at=hace(days=30))
    cliente(db, 100).cust_email = "corregido@example.com"
    db.commit()
    gbp.editar(100, hace(hours=5), cust_email="viejo@example.com", sm_id=9)
    gbp.alta(101, hace(days=20))
    respuesta = asyncio.run(sync_customers(cust_id=None, from_cust_id=100, to_cust_id=101, db=db))
    assert (respuesta["insertados"], respuesta["actualizados"], respuesta["total"]) == (1, 1, 2)
    assert respuesta["rango"] == {"from": 100, "to": 101}
    assert (cliente(db, 100).cust_email, cliente(db, 100).sm_id) == ("corregido@example.com", 9)
    assert cursores(db) == {}


def test_to_id_sin_desde_se_rechaza() -> None:
    """Alone it would be ignored, and the read would go past it."""
    with pytest.raises(SystemExit) as salida:
        leer_argumentos(["--to-id", "500"])
    assert salida.value.code == 2
    assert leer_argumentos(["--from-id", "1", "--to-id", "500"]).to_id == 500
