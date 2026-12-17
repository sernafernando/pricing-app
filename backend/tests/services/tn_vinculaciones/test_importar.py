"""The GBP links import (tn-vinculaciones S1, S2): one row per TN variant, the state recomputed on every import.

A manual correction (its item, reason, user) and the pilot flag are never overwritten. An active TN variant with no
link gets a "sin vincular" row. Our TN mirror's `item_id` is never written (L4).
"""

from __future__ import annotations

import threading
from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.tn_vinculaciones import TnVinculoVariante
from app.services.tn_vinculaciones.gbp import RelacionGbp
from app.services.tn_vinculaciones.importar import IMPORT_LOCK_KEY, ImportEnCurso, importar_desde_gbp
from tests.services.tn_vinculaciones.conftest import item, variante

pytestmark = pytest.mark.postgres


def relacion(variant_id: int, item_id: int, *, product_id: int = 1, ceros: bool = False, rel: int = 0) -> RelacionGbp:
    valor = Decimal("0") if ceros else Decimal("5")
    return RelacionGbp(
        tn_product_id=product_id,
        tn_variant_id=variant_id,
        gbp_relation_id=rel or variant_id + 1000,
        item_id=item_id,
        last_price=valor,
        last_promo=Decimal("0"),
        last_stock=valor,
        last_update=None,
        disabled=False,
    )


@pytest.fixture()
def catalogo(vinc_pg):
    """Variants 11 (ok), 12 (all zeros), 13 (ambiguous EAN), 14 (active, no GBP), 15 (inactive, no GBP),
    16 (open box: `-OB` kept), 17 (own EAN wins over the ERP code)."""
    with vinc_pg.begin() as conn:
        item(conn, 10, "7790001")
        item(conn, 20, "7790002")
        item(conn, 30, "7790003")
        item(conn, 31, "07790003")
        item(conn, 40, "649528900470-OB")
        item(conn, 41, "649528900470")
        item(conn, 50, "INTERNO", ean="7790005")
        variante(conn, 1, 11, "7790001", item_id=10)
        variante(conn, 1, 12, "7790002", item_id=20)
        variante(conn, 2, 13, "7790003")
        variante(conn, 3, 14, "oculto")
        variante(conn, 3, 15, "oculto", activo=False)
        variante(conn, 4, 16, "649528900470-OB")
        variante(conn, 5, 17, "7790005")
    return vinc_pg


RELACIONES = [
    relacion(11, 10),
    relacion(12, 20, ceros=True),
    relacion(13, 30, product_id=2),
    relacion(16, 40, product_id=4),
    relacion(17, 50, product_id=5),
]


def filas(engine) -> dict[int, tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT tn_variant_id, tn_product_id, item_id, origen, estado, motivo_estado, gbp_item_id "
                "FROM tn_vinculos_variante"
            )
        ).all()
    return {r[0]: tuple(r[1:]) for r in rows}


def importar(engine, relaciones=RELACIONES):
    with Session(engine) as db:
        resumen = importar_desde_gbp(db, relaciones)
        db.commit()
    return resumen


def test_new_rows_get_their_state_and_sin_vincular_only_for_active_variants(catalogo) -> None:
    resumen = importar(catalogo)

    assert filas(catalogo) == {
        11: (1, 10, "gbp", "ok", None, 10),
        12: (1, 20, "gbp", "falla_gbp", "ultimos_en_cero", 20),
        13: (2, 30, "gbp", "duda", "ean_ambiguo", 30),
        14: (3, None, "gbp", "sin_vincular", None, None),
        16: (4, 40, "gbp", "ok", None, 40),
        17: (5, 50, "gbp", "ok", None, 50),
    }
    assert resumen.nuevas == 6 and resumen.eliminadas == 0
    assert resumen.por_estado == {"ok": 3, "falla_gbp": 1, "duda": 1, "sin_vincular": 1}
    with catalogo.connect() as conn:
        snapshot = conn.execute(
            text(
                "SELECT gbp_relation_id, gbp_last_price, gbp_last_stock, gbp_disabled, gbp_leido_el IS NOT NULL "
                "FROM tn_vinculos_variante WHERE tn_variant_id = 11"
            )
        ).one()
    assert tuple(snapshot) == (1011, Decimal("5.00"), Decimal("5.0000"), False, True)


def test_reimport_is_idempotent(catalogo) -> None:
    importar(catalogo)
    antes = filas(catalogo)

    resumen = importar(catalogo)

    assert filas(catalogo) == antes
    assert resumen.nuevas == 0 and resumen.eliminadas == 0


def test_manual_correction_and_pilot_flag_are_never_overwritten(catalogo) -> None:
    importar(catalogo)
    with catalogo.begin() as conn:
        conn.execute(text("INSERT INTO usuarios (id, nombre) VALUES (7, 'Revisor')"))
        conn.execute(
            text(
                "UPDATE tn_vinculos_variante SET origen = 'manual', item_id = 31, motivo = 'EAN repetido', "
                "updated_by = 7 WHERE tn_variant_id = 13"
            )
        )
        conn.execute(text("UPDATE tn_vinculos_variante SET en_piloto = true WHERE tn_variant_id = 12"))
        conn.execute(
            text(
                "UPDATE tn_vinculos_variante SET origen = 'manual', item_id = NULL, estado = 'no_vincular' "
                "WHERE tn_variant_id = 14"
            )
        )

    importar(catalogo)

    actual = filas(catalogo)
    assert actual[13] == (2, 31, "manual", "duda", "gbp_distinto_de_manual", 30)
    assert actual[14] == (3, None, "manual", "no_vincular", None, None)
    with catalogo.connect() as conn:
        assert conn.execute(
            text("SELECT motivo, updated_by FROM tn_vinculos_variante WHERE tn_variant_id = 13")
        ).one() == ("EAN repetido", 7)
        assert conn.execute(text("SELECT en_piloto FROM tn_vinculos_variante WHERE tn_variant_id = 12")).scalar()


def test_a_doubt_marked_by_hand_survives_the_import(catalogo) -> None:
    importar(catalogo)
    with catalogo.begin() as conn:
        conn.execute(
            text(
                "UPDATE tn_vinculos_variante SET estado = 'duda', motivo_estado = 'marcado_a_mano' "
                "WHERE tn_variant_id = 11"
            )
        )

    importar(catalogo)

    assert filas(catalogo)[11] == (1, 10, "gbp", "duda", "marcado_a_mano", 10)


def test_a_link_gbp_drops_goes_back_to_sin_vincular_or_away(catalogo) -> None:
    importar(catalogo)
    with catalogo.begin() as conn:
        conn.execute(text("UPDATE tienda_nube_productos SET activo = false WHERE variant_id = 16"))

    resumen = importar(catalogo, [r for r in RELACIONES if r.tn_variant_id not in (11, 16)])

    actual = filas(catalogo)
    assert actual[11] == (1, None, "gbp", "sin_vincular", None, None)
    assert 16 not in actual
    assert resumen.eliminadas == 1


def test_duplicate_gbp_rows_keep_the_enabled_one(catalogo) -> None:
    desactivada = replace(relacion(11, 20, rel=1), disabled=True)

    importar(catalogo, [desactivada, relacion(11, 10, rel=2)])

    assert filas(catalogo)[11][1] == 10


def test_an_empty_gbp_answer_writes_nothing(catalogo) -> None:
    with pytest.raises(ValueError, match="GBP"):
        importar(catalogo, [])

    assert filas(catalogo) == {}


def test_our_tn_mirror_links_are_never_written(catalogo) -> None:
    with catalogo.connect() as conn:
        antes = conn.execute(text("SELECT variant_id, item_id FROM tienda_nube_productos ORDER BY 1")).all()

    importar(catalogo)

    with catalogo.connect() as conn:
        assert conn.execute(text("SELECT variant_id, item_id FROM tienda_nube_productos ORDER BY 1")).all() == antes


def test_the_model_reads_the_rows(catalogo) -> None:
    importar(catalogo)

    with Session(catalogo) as db:
        fila = db.get(TnVinculoVariante, 12)
        assert (fila.estado, fila.en_piloto, fila.gbp_disabled) == ("falla_gbp", False, False)


def test_a_correction_committed_while_the_import_runs_is_not_overwritten(catalogo) -> None:
    """The import locks its rows like a correction does, so it waits for an open correction and reads it."""
    importar(catalogo)
    correccion = catalogo.connect()
    tx = correccion.begin()
    correccion.execute(text("SELECT 1 FROM tn_vinculos_variante WHERE tn_variant_id = 13 FOR UPDATE"))
    correccion.execute(text("UPDATE tn_vinculos_variante SET origen = 'manual', item_id = 31 WHERE tn_variant_id = 13"))

    errores: list[BaseException] = []

    # Meanwhile GBP moved variant 13 to another item: an import working on a stale row would write that item.
    otra = [relacion(13, 20, product_id=2) if r.tn_variant_id == 13 else r for r in RELACIONES]

    def correr() -> None:
        try:
            importar(catalogo, otra)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errores.append(exc)

    hilo = threading.Thread(target=correr)
    hilo.start()
    hilo.join(timeout=1)
    assert hilo.is_alive(), "the import must wait for the open correction"
    tx.commit()
    correccion.close()
    hilo.join(timeout=20)

    assert not hilo.is_alive() and errores == []
    assert filas(catalogo)[13][1:3] == (31, "manual")


def test_an_import_already_running_makes_a_second_one_skip_without_writing(catalogo) -> None:
    """Two imports (the hourly job, a future "Releer GBP") never overlap: the second neither waits nor writes."""
    otra = catalogo.connect()
    tx = otra.begin()
    otra.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": IMPORT_LOCK_KEY})

    with pytest.raises(ImportEnCurso):
        importar(catalogo)
    assert filas(catalogo) == {}

    tx.rollback()
    otra.close()
    assert importar(catalogo).nuevas == 6


def test_two_concurrent_imports_insert_each_new_variant_once(catalogo) -> None:
    resultados: list[object] = []

    def correr() -> None:
        try:
            resultados.append(importar(catalogo).nuevas)
        except ImportEnCurso as exc:
            resultados.append(exc)

    hilos = [threading.Thread(target=correr) for _ in range(2)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=20)

    assert len(resultados) == 2
    assert sorted(filas(catalogo)) == [11, 12, 13, 14, 16, 17]
