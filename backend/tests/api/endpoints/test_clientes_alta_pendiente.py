"""A create whose GBP outcome Pricing could not settle, resolved from the screen (review #2829 R5-1):
`POST /api/clientes/alta/pendiente/revisar` reads GBP live, `.../resolver` links the customer GBP has or releases the
document. GBP is faked; every customer is invented."""

# ruff: noqa: F811 - the imported fixtures are used as arguments

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.auditoria import Auditoria, TipoAccion
from app.models.cliente_contacto import ClienteVendedor
from app.models.odoo_cliente import ALTA_EN_CURSO, ALTA_INCIERTA, AltaClienteEnCurso, OdooCliente
from app.models.tb_customer import TBCustomer
from app.services import clientes_alta
from tests.api.endpoints.test_clientes_alta import (  # noqa: F401 - fixtures
    NUEVO,
    URL,
    VENDEDORA,
    _cuerpo,
    catalogos,
    con_permiso,
    erp,
    gbp,
    habilitada,
    odoo,
    vendedores,
)

DOCUMENTO = "12345678"
REVISAR = f"{URL}/pendiente/revisar"
RESOLVER = f"{URL}/pendiente/resolver"


def _fila(cust_id: int, documento: str = "12.345.678") -> dict:
    return {"comp_id": 1, "cust_id": cust_id, "cust_taxNumber": documento, "cust_name": f"EN GBP {cust_id}"}


def _reclamo(db, estado: str = ALTA_INCIERTA, hace: timedelta = timedelta(hours=2), **datos) -> None:
    """A claim the worker stopped retrying (several matches), as it leaves it."""
    creado = datetime.now(UTC) - hace
    valores = {
        "documento_tipo": "DNI",
        "documento": DOCUMENTO,
        "nombre": "Cliente Inventado",
        "condicion_fiscal_id": 2,
        "condicion_fiscal": "Consumidor Final",
        "direccion": None,
        "localidad": None,
        "codigo_postal": None,
        "provincia_id": None,
        "provincia": None,
        "telefono": None,
        "email": None,
        "sm_id": VENDEDORA,
    }
    db.add(
        AltaClienteEnCurso(
            documento=DOCUMENTO, estado=estado, datos={**valores, **datos}, creado_el=creado, actualizado_el=creado
        )
    )
    db.commit()


def _en_pricing(db, cust_id: int) -> None:
    db.add(
        OdooCliente.desde_gbp(cust_id, origen="alta", nombre="Ya Cargado", documento_tipo="DNI", documento="87654321")
    )
    db.commit()


def _auditorias(db) -> list[Auditoria]:
    tipos = (TipoAccion.CLIENTE_ALTA_VINCULADA, TipoAccion.CLIENTE_ALTA_LIBERADA)
    return db.query(Auditoria).filter(Auditoria.tipo_accion.in_(tipos)).all()


def _bloqueado(db) -> bool:
    db.expire_all()
    return db.get(AltaClienteEnCurso, DOCUMENTO) is not None


@pytest.fixture()
def post(client, auth_headers, con_permiso):
    return lambda url, **cuerpo: client.post(url, json={"documento": "12.345.678", **cuerpo}, headers=auth_headers)


class TestBuscar:
    @pytest.mark.parametrize(
        "estado,hace,pendiente",
        [
            (ALTA_INCIERTA, timedelta(minutes=1), True),
            # The request died: its outcome is unknown.
            (ALTA_EN_CURSO, timedelta(minutes=11), True),
            (ALTA_EN_CURSO, timedelta(minutes=1), False),
        ],
    )
    def test_the_search_tells_an_unconfirmed_create(
        self,
        client,
        db,
        auth_headers,
        con_permiso,
        estado,
        hace,
        pendiente,
    ) -> None:
        _reclamo(db, estado, hace)

        r = client.get(f"{URL}/buscar", params={"documento": DOCUMENTO}, headers=auth_headers)

        assert r.json() == {"documento": DOCUMENTO, "existentes": [], "alta_pendiente": pendiente}


class TestRevisar:
    def test_shows_what_gbp_has_and_changes_nothing(self, db, post, erp) -> None:
        _reclamo(db)
        _en_pricing(db, 50)
        erp.filas = [_fila(NUEVO), _fila(50), _fila(60, "99.999.999")]

        r = post(REVISAR)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "documento": DOCUMENTO,
            "coincidencias": [
                {"cust_id": 50, "nombre": "EN GBP 50", "en_pricing": True},
                {"cust_id": NUEVO, "nombre": f"EN GBP {NUEVO}", "en_pricing": False},
            ],
            "puede_liberar": False,
            "minutos_para_liberar": 0,
            "cust_id_gbp": None,
        }
        assert _bloqueado(db) and _auditorias(db) == []

    def test_nothing_in_gbp_can_be_released_once_the_absence_period_passed(self, db, post, erp) -> None:
        _reclamo(db)

        assert post(REVISAR).json()["puede_liberar"] is True

    def test_too_early_says_how_long_to_wait(self, db, post, erp) -> None:
        _reclamo(db, hace=timedelta(minutes=10))

        datos = post(REVISAR).json()

        assert (datos["puede_liberar"], datos["minutos_para_liberar"]) == (False, 20)


class TestVincular:
    def test_links_the_chosen_customer_without_creating_in_gbp(self, db, post, erp, gbp, active_user) -> None:
        _reclamo(db)
        db.autoflush = False  # as production's SessionLocal: the answer cannot rely on an implicit flush
        erp.filas = [_fila(NUEVO), _fila(NUEVO + 1)]

        r = post(RESOLVER, accion="vincular", cust_id=NUEVO)

        assert r.status_code == 200, r.text
        assert r.json() == {
            "resultado": "vinculado",
            "cliente": {
                "cust_id": NUEVO,
                "nombre": "Cliente Inventado",
                "documento": DOCUMENTO,
                "odoo_estado": "pendiente",
                "chat_vinculado": None,
            },
        }
        assert gbp.altas == []
        assert not _bloqueado(db)
        assert db.get(OdooCliente, NUEVO).documento == DOCUMENTO
        assert db.get(TBCustomer, (1, NUEVO)) is not None
        assert db.get(ClienteVendedor, NUEVO).sm_id == VENDEDORA
        (audit,) = _auditorias(db)
        assert (audit.tipo_accion, audit.usuario_id) == (TipoAccion.CLIENTE_ALTA_VINCULADA, active_user.id)
        assert (audit.entidad_tipo, audit.entidad_id) == ("cliente", NUEVO)
        assert audit.valores_nuevos == {"documento": DOCUMENTO, "cust_id": NUEVO}

    def test_a_customer_pricing_already_holds_only_closes_the_claim(self, db, post, erp) -> None:
        _reclamo(db)
        _en_pricing(db, 50)
        erp.filas = [_fila(50)]

        r = post(RESOLVER, accion="vincular", cust_id=50)

        assert r.status_code == 200, r.text
        assert r.json()["cliente"]["nombre"] == "Ya Cargado"
        assert not _bloqueado(db)
        assert db.query(OdooCliente).count() == 1
        assert db.get(ClienteVendedor, 50) is None
        assert len(_auditorias(db)) == 1

    @pytest.mark.parametrize("cust_id", [999, None])
    def test_a_number_gbp_does_not_have_with_that_document_is_refused(self, db, post, erp, cust_id) -> None:
        _reclamo(db)
        erp.filas = [_fila(NUEVO), _fila(999, "99.999.999")]

        r = post(RESOLVER, accion="vincular", cust_id=cust_id)

        assert (r.status_code, r.json()["codigo"]) == (409, "cliente_no_coincide")
        assert _bloqueado(db) and db.query(OdooCliente).count() == 0 and _auditorias(db) == []


class TestLiberar:
    def test_releases_when_gbp_answers_it_has_none(self, client, db, post, erp, active_user) -> None:
        _reclamo(db)

        r = post(RESOLVER, accion="liberar")

        assert r.status_code == 200, r.text
        assert r.json() == {"resultado": "liberado", "cliente": None}
        assert not _bloqueado(db) and db.query(OdooCliente).count() == 0
        (audit,) = _auditorias(db)
        assert (audit.tipo_accion, audit.usuario_id) == (TipoAccion.CLIENTE_ALTA_LIBERADA, active_user.id)
        assert audit.valores_nuevos == {"documento": DOCUMENTO, "cust_id": None}

    def test_refused_when_gbp_has_the_customer(self, db, post, erp) -> None:
        _reclamo(db)
        erp.filas = [_fila(NUEVO)]

        r = post(RESOLVER, accion="liberar")

        assert (r.status_code, r.json()["codigo"]) == (409, "existe_en_gbp")
        assert _bloqueado(db) and _auditorias(db) == []

    def test_refused_while_gbp_may_still_be_creating_it(self, db, post, erp) -> None:
        _reclamo(db, hace=timedelta(minutes=29))

        r = post(RESOLVER, accion="liberar")

        assert (r.status_code, r.json()["codigo"]) == (409, "liberar_muy_pronto")
        assert _bloqueado(db)

    @pytest.mark.parametrize(
        "filas",
        [RuntimeError("caído"), [{"error": "Token expirado"}], [{"raw": "x"}], [{"Column1": "x"}], {"error": "x"}],
        ids=["exception", "error", "raw", "column1", "not-a-list"],
    )
    @pytest.mark.parametrize("cuerpo", [{"accion": "liberar"}, {"accion": "vincular", "cust_id": NUEVO}, None])
    def test_nothing_is_decided_when_gbp_did_not_answer_ok(self, db, post, erp, filas, cuerpo) -> None:
        _reclamo(db)
        erp.filas = filas

        r = post(REVISAR) if cuerpo is None else post(RESOLVER, **cuerpo)

        assert (r.status_code, r.json()["codigo"]) == (503, "gbp_sin_lectura")
        assert _bloqueado(db) and db.query(OdooCliente).count() == 0 and _auditorias(db) == []

    def test_a_claim_renewed_while_gbp_was_read_is_not_released(self, db, post, erp, monkeypatch) -> None:
        """The read answered for the old claim; a new create took the document meanwhile."""
        _reclamo(db)
        original = clientes_alta.leer_gbp_por_documento

        async def leer(documento, reclamado_el):
            filas = await original(documento, reclamado_el)
            db.query(AltaClienteEnCurso).delete()
            _reclamo(db, ALTA_EN_CURSO, timedelta(0))
            return filas

        monkeypatch.setattr(clientes_alta, "leer_gbp_por_documento", leer)

        r = post(RESOLVER, accion="liberar")

        assert (r.status_code, r.json()["codigo"]) == (404, "alta_no_pendiente")
        assert _bloqueado(db)


class TestSinReclamo:
    @pytest.mark.parametrize("url", [REVISAR, RESOLVER])
    def test_404_without_a_claim(self, post, erp, url) -> None:
        r = post(url, accion="liberar")

        assert (r.status_code, r.json()["codigo"]) == (404, "alta_no_pendiente")
        assert erp.llamadas == []

    @pytest.mark.parametrize("url", [REVISAR, RESOLVER])
    def test_409_while_another_create_is_running(self, db, post, erp, url) -> None:
        _reclamo(db, ALTA_EN_CURSO, timedelta(minutes=1))

        r = post(url, accion="liberar")

        assert (r.status_code, r.json()["codigo"]) == (409, "alta_en_curso")
        assert erp.llamadas == [] and _bloqueado(db)

    def test_400_without_digits(self, post, erp) -> None:
        r = post(REVISAR, documento="sin números")

        assert (r.status_code, r.json()["codigo"]) == (400, "documento_invalido")


class TestGuardadoFallido:
    @pytest.mark.parametrize("error", [ValueError("dato raro"), RuntimeError("otra cosa")])
    def test_any_failure_after_gbp_tells_the_number_and_the_screen_recovers_it(
        self,
        db,
        post,
        erp,
        client,
        auth_headers,
        catalogos,
        habilitada,
        gbp,
        odoo,
        monkeypatch,
        error,
    ) -> None:
        """GBP created it and the local save failed: the user sees the number, and linking it never calls GBP's
        create again."""
        original = clientes_alta.agregar_cliente

        def falla(*_args, **_kwargs):
            raise error

        monkeypatch.setattr(clientes_alta, "agregar_cliente", falla)
        r = client.post(URL, json=_cuerpo(), headers=auth_headers)

        assert (r.status_code, r.json()["codigo"]) == (500, "registro_local_fallido")
        assert str(NUEVO) in r.json()["detail"]
        reclamo = db.get(AltaClienteEnCurso, DOCUMENTO)
        assert (reclamo.estado, reclamo.datos["gbp_cust_id"]) == (ALTA_INCIERTA, NUEVO)

        monkeypatch.setattr(clientes_alta, "agregar_cliente", original)
        erp.filas = [_fila(NUEVO)]
        r = post(RESOLVER, accion="vincular", cust_id=NUEVO)

        assert r.status_code == 200, r.text
        assert db.get(OdooCliente, NUEVO) is not None
        assert len(gbp.altas) == 1


class TestNumeroDeGbpConocido:
    """GBP answered the new number and only the local save failed (review #2834 A1): the customer exists, whatever a
    later read says."""

    @pytest.mark.parametrize("filas", [[], [_fila(777)]], ids=["empty", "another-customer"])
    def test_a_read_without_it_never_releases_nor_links_another(self, db, post, erp, filas) -> None:
        _reclamo(db, gbp_cust_id=NUEVO)
        erp.filas = filas

        assert post(REVISAR).json() == {
            "documento": DOCUMENTO,
            "coincidencias": [],
            "puede_liberar": False,
            "minutos_para_liberar": 0,
            "cust_id_gbp": NUEVO,
        }
        r = post(RESOLVER, accion="liberar")
        assert (r.status_code, r.json()["codigo"]) == (409, "creado_en_gbp")
        assert str(NUEVO) in r.json()["detail"]
        r = post(RESOLVER, accion="vincular", cust_id=777)
        assert (r.status_code, r.json()["codigo"]) == (409, "cliente_no_coincide")
        assert _bloqueado(db) and _auditorias(db) == []

    def test_a_number_kept_while_gbp_was_read_stops_the_release(self, db, post, erp, monkeypatch) -> None:
        _reclamo(db)
        original = clientes_alta.leer_gbp_por_documento

        async def leer(documento, reclamado_el):
            filas = await original(documento, reclamado_el)
            clientes_alta.marcar_incierto(db, documento, RuntimeError(), NUEVO)
            return filas

        monkeypatch.setattr(clientes_alta, "leer_gbp_por_documento", leer)

        assert post(RESOLVER, accion="liberar").status_code == 404
        assert _bloqueado(db)

    def test_it_is_the_one_linked_among_several(self, db, post, erp) -> None:
        _reclamo(db, gbp_cust_id=NUEVO)
        erp.filas = [_fila(777), _fila(NUEVO)]

        assert [c["cust_id"] for c in post(REVISAR).json()["coincidencias"]] == [NUEVO]
        r = post(RESOLVER, accion="vincular", cust_id=NUEVO)

        assert r.status_code == 200, r.text
        assert db.get(OdooCliente, NUEVO) is not None and not _bloqueado(db)
