"""The cost stored on a Tienda Nube shipping line (`ventas.ENVIOS`), on load and with `recostear --envios`.

The document's shipment cost comes from the TN shipping resolver (`tn_envio.costos_envio`, #2556: real Flex label,
real EnvioPack charge or an estimate from earlier shipments to the same place). It goes on ONE shipping line of the
document (2953 "Envio tienda nube" first, else 460 "Gastos de Envio"; the first by renglon), with the line's sign (a
credit note reverses it); any other shipping line of the document stores 0. No resolved cost stores 0 = UNKNOWN.
`costear_envios` recomputes every shipping line in scope, so a rerun replaces an estimate by the real cost once the
Flex label shows up, and it only reports / writes the lines that change. A line with a manual cost is never touched.

The resolver is replaced by a stand-in here (its own tests are #2556's); Real Postgres, every amount INVENTED.

Incident 11/12 A1: metrics read a PDF operation only before VIVO_DESDE (2026-10-01), so this world is dated in
September (`_mundo.doc_pdf` / `reporte_pdf`)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.venta_fuera_pdf import VentaFueraOperacionLinea
from app.services.costo_si.lote import CATEGORIA_SERVICIOS
from app.services.ventas_fuera_pdf import envios, listado, overrides
from app.services.ventas_fuera_pdf.carga import cargar
from app.services.ventas_fuera_pdf.costo_erp import recostear
from app.services.ventas_fuera_pdf.tn_envio import FUENTE_ESTIMADO_CP, FUENTE_REAL_FLEX, SIN_COSTO, CostoEnvio
from tests.services.sell._schema import throwaway_schema
from tests.services.ventas_fuera_pdf._mundo import (
    DESDE_PDF as DESDE,
    EMPRESA,
    HASTA_PDF as HASTA,
    STUBS,
    TABLAS,
    TRUNCATE,
    cambio,
    costo_erp,
    doc_pdf as doc,
    item,
    linea,
    producto,
    reporte_pdf as reporte,
)

pytestmark = pytest.mark.postgres

NB, ENVIO, GASTOS = "7790000000101", "3550", "0460"
ITEM_NB, ITEM_ENVIO, ITEM_GASTOS = 701, 2953, 460
ESTIMADO, REAL = Decimal("5500.00"), Decimal("6000.00")


@pytest.fixture
def engine() -> Iterator[Engine]:
    with throwaway_schema("vf_pdf_envios_costeo", TABLAS, STUBS) as engine:
        yield engine


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, autoflush=False)() as session:
        yield session
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE))


class Resolver:
    """The stand-in for `tn_envio.costos_envio`: a cost per document number, the calls it got."""

    def __init__(self) -> None:
        self.por_numero: dict[int, CostoEnvio] = {}
        self.llamadas: list[list[int]] = []

    def __call__(self, db: Session, operacion_ids) -> dict:
        ids = sorted(operacion_ids)
        self.llamadas.append(ids)
        numeros = dict(
            db.execute(text("SELECT id, numero FROM ventas_fuera_operaciones WHERE id = ANY(:ids)"), {"ids": ids}).all()
        )
        return {op: self.por_numero.get(numeros[op], SIN_COSTO) for op in ids}


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> Resolver:
    stand_in = Resolver()
    monkeypatch.setattr(envios, "costos_envio", stand_in)
    return stand_in


@pytest.fixture
def catalogo(engine: Engine) -> None:
    with engine.begin() as conn:
        producto(conn, ITEM_NB, NB, "NOTEBOOK EJEMPLO")
        for item_id, codigo, descripcion in (
            (ITEM_ENVIO, ENVIO, "Envio tienda nube"),
            (ITEM_GASTOS, GASTOS, "Gastos de Envio"),
        ):
            producto(conn, item_id, codigo, descripcion)
            item(conn, item_id, codigo, descripcion=descripcion, cat_id=CATEGORIA_SERVICIOS)
        costo_erp(conn, ITEM_NB, "1000", datetime(2026, 9, 1))
        cambio(conn, date(2026, 9, 4), 1500)


def _cargar(db: Session) -> None:
    """Invoice 1: notebook + "Envio tienda nube". Invoice 2: notebook + "Gastos de Envio". Invoice 3: notebook +
    both shipping items. Credit note 4: the shipping charge of invoice 1 reversed. Invoice 5: the notebook only."""
    nb = linea(NB, "NOTEBOOK EJEMPLO", precio="1700000")
    cargar(
        db,
        reporte(
            doc(1, [nb, linea(ENVIO, "Envio tienda nube", precio="9000")]),
            doc(2, [nb, linea(GASTOS, "Gastos de Envio", precio="5000")]),
            doc(
                3,
                [nb, linea(GASTOS, "Gastos de Envio", precio="2000"), linea(ENVIO, "Envio tienda nube", precio="9000")],
            ),
            doc(4, [linea(ENVIO, "Envio tienda nube", cantidad="-1", precio="-9000")], tipo="Nc"),
            doc(5, [nb]),
        ),
        None,
        "detallada.pdf",
        None,
        usuario_id=7,
    )


def _costo(engine: Engine, numero: int, renglon: int) -> Decimal:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT l.precio_costo FROM ventas_fuera_operacion_lineas l "
                "JOIN ventas_fuera_operaciones o ON o.id = l.operacion_id WHERE o.numero = :n AND l.renglon = :r"
            ),
            {"n": numero, "r": renglon},
        ).scalar_one()


def _manual(engine: Engine, numero: int, renglon: int, item_id: int, costo: int = 7000) -> None:
    """A manual cost applied on that line, as `overrides.guardar` leaves it."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, "
                "item_id, costo_unitario, articulo, cantidad, precio, estado) "
                "VALUES (:e, 'Fc', 'A', 9, :n, :r, :i, :c, 'Envio', 1, 9000, 'aplicado')"
            ),
            {"e": EMPRESA, "n": numero, "r": renglon, "i": item_id, "c": costo},
        )
        conn.execute(
            text(
                "UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c, override_estado = 'aplicado' "
                "WHERE renglon = :r AND operacion_id = (SELECT id FROM ventas_fuera_operaciones WHERE numero = :n)"
            ),
            {"n": numero, "r": renglon, "c": costo},
        )


class TestCarga:
    def test_the_load_stores_the_resolved_shipment_cost_on_the_shipping_line(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX), 2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP)}

        _cargar(db)

        assert _costo(engine, 1, 2) == REAL
        assert _costo(engine, 2, 2) == ESTIMADO
        assert _costo(engine, 1, 1) == Decimal("1500000.00")  # a product keeps its ERP cost

    def test_an_unresolved_shipment_stores_0_the_unknown_cost(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)

        assert _costo(engine, 1, 2) == Decimal("0.00")

    def test_one_line_carries_the_shipment_envio_tienda_nube_first(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}

        _cargar(db)

        assert (_costo(engine, 3, 2), _costo(engine, 3, 3)) == (Decimal("0.00"), REAL)

    def test_a_credit_note_reverses_the_shipment_cost(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {4: CostoEnvio(REAL, FUENTE_REAL_FLEX)}

        _cargar(db)

        assert _costo(engine, 4, 1) == -REAL

    def test_the_resolver_is_asked_once_for_the_documents_with_a_shipping_line(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)

        assert len(resolver.llamadas) == 1
        with engine.connect() as conn:
            con_envio = (
                conn.execute(text("SELECT id FROM ventas_fuera_operaciones WHERE numero IN (1, 2, 3, 4) ORDER BY id"))
                .scalars()
                .all()
            )
        assert resolver.llamadas[0] == list(con_envio)

    def test_a_failing_resolver_never_blocks_the_load(
        self, engine: Engine, db: Session, catalogo: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The resolver's query fails (here: a missing table): the documents are stored, the shipping line keeps 0
        (unknown) for `recostear --envios` to fill later."""

        def falla(db: Session, operacion_ids) -> dict:
            db.execute(text("SELECT * FROM tabla_que_no_existe"))
            return {}

        monkeypatch.setattr(envios, "costos_envio", falla)

        _cargar(db)

        assert _costo(engine, 1, 2) == Decimal("0.00")
        assert _costo(engine, 1, 1) == Decimal("1500000.00")


class TestRecostearEnvios:
    def test_the_dry_run_reports_the_changes_and_writes_nothing(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}

        cambios = envios.costear_envios(db)

        assert [(c.item_id, c.antes, c.despues) for c in cambios] == [(ITEM_ENVIO, Decimal("0.00"), REAL)]
        assert _costo(engine, 1, 2) == Decimal("0.00")

    def test_a_rerun_replaces_the_estimate_with_the_real_cost_and_only_that_line(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP), 2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP)}
        _cargar(db)
        resolver.por_numero[1] = CostoEnvio(REAL, FUENTE_REAL_FLEX)  # the Flex label showed up
        respaldos: list = []

        cambios = envios.costear_envios(db, aplicar=True, respaldo=respaldos.append)

        assert [(c.antes, c.despues) for c in cambios] == [(ESTIMADO, REAL)]
        assert respaldos == [cambios]
        assert (_costo(engine, 1, 2), _costo(engine, 2, 2)) == (REAL, ESTIMADO)

    def test_a_second_run_with_nothing_new_changes_nothing(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)

        assert envios.costear_envios(db, aplicar=True) == []

    def test_a_line_with_a_manual_cost_is_never_touched(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, "
                    "item_id, costo_unitario, articulo, cantidad, precio, estado) "
                    "VALUES (:e, 'Fc', 'A', 9, 1, 2, :i, 7000, 'Envio tienda nube', 1, 9000, 'aplicado')"
                ),
                {"e": EMPRESA, "i": ITEM_ENVIO},
            )
            conn.execute(
                text(
                    "UPDATE ventas_fuera_operacion_lineas SET precio_costo = 7000, override_estado = 'aplicado' "
                    "WHERE item_id = :i AND operacion_id = (SELECT id FROM ventas_fuera_operaciones WHERE numero = 1)"
                ),
                {"i": ITEM_ENVIO},
            )
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}

        assert envios.costear_envios(db, aplicar=True) == []
        assert _costo(engine, 1, 2) == Decimal("7000.00")

    @pytest.mark.parametrize(
        ("manual", "otra"),
        [(3, 2), (2, 3)],
        ids=["manual-on-envio-tienda-nube", "manual-on-gastos-de-envio"],
    )
    def test_a_manual_cost_on_any_shipping_line_is_the_whole_shipment_cost(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver, manual: int, otra: int
    ) -> None:
        """Document 3 has 460 (renglon 2) and 2953 (renglon 3): one cost per shipment. With a manual cost on either,
        the shipment is costed: the resolved cost never lands on the other line, which holds 0."""
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        assert (_costo(engine, 3, 2), _costo(engine, 3, 3)) == (Decimal("0.00"), REAL)
        _manual(engine, 3, manual, ITEM_ENVIO if manual == 3 else ITEM_GASTOS)

        envios.costear_envios(db, aplicar=True)

        assert (_costo(engine, 3, manual), _costo(engine, 3, otra)) == (Decimal("7000.00"), Decimal("0.00"))
        assert envios.costear_envios(db) == []

    def test_a_rerun_without_a_resolved_cost_keeps_the_real_cost(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        resolver.por_numero = {}  # the resolver finds nothing for it today

        assert envios.costear_envios(db, aplicar=True) == []
        assert _costo(engine, 1, 2) == REAL

    @pytest.mark.parametrize(
        ("precio_costo", "precio_costo_pdf"),
        [("795.75", "795.75"), ("4321.00", None)],
        ids=["the-pdf-cost", "a-line-from-before-the-pdf-column"],
    )
    def test_an_inherited_placeholder_cost_without_a_resolved_one_goes_to_unknown(
        self,
        engine: Engine,
        db: Session,
        catalogo: None,
        resolver: Resolver,
        precio_costo: str,
        precio_costo_pdf: str | None,
    ) -> None:
        """A shipping line stored before this rule with GBP's placeholder (the PDF's Precio Costo, as #2483 left them)
        is never taken for a carrier charge: with no resolved cost it goes to 0 (unknown)."""
        _cargar(db)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE ventas_fuera_operacion_lineas SET precio_costo = :c, precio_costo_pdf = :p "
                    "WHERE renglon = 2 AND operacion_id = (SELECT id FROM ventas_fuera_operaciones WHERE numero = 1)"
                ),
                {"c": precio_costo, "p": precio_costo_pdf},
            )

        envios.costear_envios(db, aplicar=True)

        assert _costo(engine, 1, 2) == Decimal("0.00")

    def test_a_carrier_cost_written_on_a_line_from_before_the_pdf_column_survives_a_rerun_without_one(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        """A line stored before `precio_costo_pdf` (NULL) gets the carrier's charge: its old cost is kept as the PDF's,
        so a later rerun that finds nothing never takes the real cost for GBP's placeholder."""
        _cargar(db)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE ventas_fuera_operacion_lineas SET precio_costo = 4321, precio_costo_pdf = NULL "
                    "WHERE renglon = 2 AND operacion_id = (SELECT id FROM ventas_fuera_operaciones WHERE numero = 1)"
                )
            )
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        envios.costear_envios(db, aplicar=True)
        assert _costo(engine, 1, 2) == REAL
        resolver.por_numero = {}

        envios.costear_envios(db, aplicar=True)

        assert _costo(engine, 1, 2) == REAL

    def test_the_erp_cost_recompute_leaves_the_shipping_lines_alone(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)

        cambios = recostear(db, aplicar=True)

        assert all(c.item_id not in (ITEM_ENVIO, ITEM_GASTOS) for c in cambios)
        assert _costo(engine, 1, 2) == REAL

    def test_the_scope_narrows_to_the_given_documents(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX), 2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP)}
        with engine.connect() as conn:
            op_2 = conn.execute(text("SELECT id FROM ventas_fuera_operaciones WHERE numero = 2")).scalar_one()

        cambios = envios.costear_envios(db, [op_2])

        assert [(c.item_id, c.despues) for c in cambios] == [(ITEM_GASTOS, ESTIMADO)]


class TestFuenteEnElListado:
    """The operations list tells, on the line that carries the shipment, where its cost comes from (read time, for
    the tooltip): real or estimated, or "pendiente" when the stored cost is not today's (rerun --envios)."""

    def _fuentes(self, db: Session) -> dict:
        resultado = listado.listar(db, listado.Filtros(desde=DESDE, hasta=HASTA), ver_ganancia=True)
        return {
            (op["numero"], ln["renglon"]): ln["fuente_costo_envio"]
            for op in resultado.operaciones
            for ln in op["lineas"]
        }

    def test_each_shipment_line_says_real_or_estimated(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {
            1: CostoEnvio(REAL, FUENTE_REAL_FLEX),
            2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP),
            3: CostoEnvio(REAL, FUENTE_REAL_FLEX),
        }
        _cargar(db)

        fuentes = self._fuentes(db)

        assert (fuentes[(1, 2)], fuentes[(2, 2)]) == (FUENTE_REAL_FLEX, FUENTE_ESTIMADO_CP)
        assert (fuentes[(3, 2)], fuentes[(3, 3)]) == (None, FUENTE_REAL_FLEX)  # only the line that carries it
        assert fuentes[(1, 1)] is None  # a product line
        assert fuentes[(5, 1)] is None

    def test_an_unresolved_shipment_says_its_cost_is_unknown(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)

        assert _costo(engine, 1, 2) == 0
        assert self._fuentes(db)[(1, 2)] == envios.FUENTE_DESCONOCIDO

    def test_an_unknown_cost_the_carrier_now_knows_says_pendiente(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        _cargar(db)
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}  # the label showed up, not recomputed yet

        assert self._fuentes(db)[(1, 2)] == envios.FUENTE_PENDIENTE

    def test_the_source_of_one_line_alone_reads_its_whole_document(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        """A fix's answer reads one line (`linea_listado`): with a manual cost on 2953 (renglon 3), the 460 line alone
        still carries nothing, as in the list, never a shipment of its own."""
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        _manual(engine, 3, 3, ITEM_ENVIO)
        envios.costear_envios(db, aplicar=True)
        with engine.connect() as conn:
            gastos = conn.execute(
                text(
                    "SELECT l.id FROM ventas_fuera_operacion_lineas l JOIN ventas_fuera_operaciones o "
                    "ON o.id = l.operacion_id WHERE o.numero = 3 AND l.renglon = 2"
                )
            ).scalar_one()

        sola = listado.linea_listado(db, db.get(VentaFueraOperacionLinea, gastos), ver_ganancia=False)

        assert sola["fuente_costo_envio"] is None

    def test_a_resolver_error_of_any_kind_leaves_the_list_without_sources(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)

        def falla(db: Session, operacion_ids) -> dict:
            raise KeyError("tn order")

        monkeypatch.setattr(envios, "costos_envio", falla)

        assert set(self._fuentes(db).values()) == {None}

    def test_a_stored_cost_that_is_not_todays_says_pendiente(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP)}
        _cargar(db)
        resolver.por_numero[2] = CostoEnvio(REAL, FUENTE_REAL_FLEX)  # the label showed up, not recomputed yet

        assert self._fuentes(db)[(2, 2)] == envios.FUENTE_PENDIENTE

    def test_a_manual_cost_line_says_manual_and_the_other_shipping_line_nothing(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        """Document 3 has 460 (renglon 2) and 2953 (renglon 3). With a manual cost on 2953 the shipment is costed by
        hand: that line says 'manual' and 460, at 0, carries no source (one cost per shipment)."""
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        _manual(engine, 3, 3, ITEM_ENVIO)
        envios.costear_envios(db, aplicar=True)

        fuentes = self._fuentes(db)

        assert _costo(engine, 3, 2) == Decimal("0.00")
        assert (fuentes[(3, 2)], fuentes[(3, 3)]) == (None, envios.FUENTE_MANUAL)

    def test_the_list_asks_the_resolver_once_per_page_for_every_document_with_a_shipment(
        self, engine: Engine, db: Session, catalogo: None, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX), 2: CostoEnvio(ESTIMADO, FUENTE_ESTIMADO_CP)}
        _cargar(db)
        resolver.llamadas.clear()

        self._fuentes(db)

        with engine.connect() as conn:
            con_envio = (
                conn.execute(
                    text(
                        "SELECT DISTINCT o.id FROM ventas_fuera_operaciones o "
                        "JOIN ventas_fuera_operacion_lineas l ON l.operacion_id = o.id "
                        "WHERE l.item_id IN (460, 2953) ORDER BY o.id"
                    )
                )
                .scalars()
                .all()
            )
        assert len(resolver.llamadas) == 1
        assert sorted(resolver.llamadas[0]) == list(con_envio)


class TestCorrecciones:
    """A fix on a shipping line never puts the ERP list cost back on it (GBP keeps a placeholder list cost for those
    items): removing a manual cost, or saving a product-only fix, leaves the shipment's carrier cost."""

    @pytest.fixture(autouse=True)
    def placeholder(self, engine: Engine, catalogo: None) -> None:
        with engine.begin() as conn:
            costo_erp(conn, ITEM_ENVIO, "123", datetime(2026, 9, 1))

    def _id(self, engine: Engine, numero: int, renglon: int) -> int:
        with engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT l.id FROM ventas_fuera_operacion_lineas l JOIN ventas_fuera_operaciones o "
                    "ON o.id = l.operacion_id WHERE o.numero = :n AND l.renglon = :r"
                ),
                {"n": numero, "r": renglon},
            ).scalar_one()

    def test_removing_a_manual_cost_puts_the_carrier_cost_back(
        self, engine: Engine, db: Session, resolver: Resolver
    ) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        linea = self._id(engine, 1, 2)
        overrides.guardar(db, linea, {"costo_unitario": 7000}, False, 7)
        assert _costo(engine, 1, 2) == Decimal("7000.00")

        overrides.quitar(db, linea, 7)

        assert _costo(engine, 1, 2) == REAL

    def test_a_manual_cost_on_the_other_shipping_line_takes_the_shipment_off_the_carrier_line(
        self, engine: Engine, db: Session, resolver: Resolver
    ) -> None:
        """Document 3: 2953 (renglon 3) carries the shipment; a manual cost on 460 (renglon 2) is now its cost."""
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)

        overrides.guardar(db, self._id(engine, 3, 2), {"costo_unitario": 7000}, False, 7)

        assert (_costo(engine, 3, 2), _costo(engine, 3, 3)) == (Decimal("7000.00"), Decimal("0.00"))

    def test_confirming_a_manual_cost_on_the_other_shipping_line_counts_the_shipment_once(
        self, engine: Engine, db: Session, resolver: Resolver
    ) -> None:
        """A fix flagged 'revisar' that puts a manual cost on 460 back: confirming it leaves 2953 at 0."""
        resolver.por_numero = {3: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO ventas_fuera_linea_overrides (empresa, tipo, letra, punto_venta, numero, renglon, "
                    "item_id, costo_unitario, articulo, cantidad, precio, estado) "
                    "VALUES (:e, 'Fc', 'A', 9, 3, 2, :i, 7000, 'Gastos de Envio viejo', 1, 1, 'revisar')"
                ),
                {"e": EMPRESA, "i": ITEM_GASTOS},
            )

        overrides.confirmar(db, self._id(engine, 3, 2), 7)

        assert (_costo(engine, 3, 2), _costo(engine, 3, 3)) == (Decimal("7000.00"), Decimal("0.00"))

    def test_a_product_only_fix_keeps_the_carrier_cost(self, engine: Engine, db: Session, resolver: Resolver) -> None:
        resolver.por_numero = {1: CostoEnvio(REAL, FUENTE_REAL_FLEX)}
        _cargar(db)

        overrides.guardar(db, self._id(engine, 1, 2), {"item_id": ITEM_ENVIO}, False, 7)

        assert _costo(engine, 1, 2) == REAL

    def test_without_a_carrier_cost_the_line_stays_unknown_never_the_erp_cost(
        self, engine: Engine, db: Session, resolver: Resolver
    ) -> None:
        _cargar(db)
        linea = self._id(engine, 1, 2)
        overrides.guardar(db, linea, {"costo_unitario": 7000}, False, 7)

        overrides.quitar(db, linea, 7)

        assert _costo(engine, 1, 2) == Decimal("0.00")
