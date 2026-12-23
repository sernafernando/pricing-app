"""`tplink.solo` is pinned to the TP store group: no store request widens it (the UI hides the store filter)."""

from unittest.mock import patch

from app.routers import ml_metricas, ml_ventas_ops
from app.services import tplink_solo

TP_IDS = [111, 222]


def _lock(requested):
    with patch.object(tplink_solo, "require_store_ids_for_clave", return_value=TP_IDS):
        return tplink_solo.lock_stores(None, tuple(requested))


def test_no_store_requested_means_the_whole_tp_group_never_every_store():
    assert _lock(()) == ("111", "222")


def test_another_store_is_dropped_and_matches_nothing():
    assert _lock(("999",)) == (tplink_solo.NO_STORE_MATCH,)


def test_a_mixed_request_keeps_only_the_tp_stores():
    assert _lock(("999", "222")) == ("222",)


def test_the_tp_user_export_headers_carry_no_tp_wording():
    assert not [name for name in ml_ventas_ops.EXPORT_HEADER_TP if "tp" in name.lower()]
    assert "costo" in ml_ventas_ops.EXPORT_HEADER_TP and "total" in ml_ventas_ops.EXPORT_HEADER_TP


def test_the_other_users_ventas_export_header_keeps_its_tp_free_gauss_columns():
    assert "total_gauss" in ml_ventas_ops.EXPORT_HEADER


def test_the_metricas_csv_renames_for_tp_solo_are_neutral():
    assert ml_metricas.TP_SOLO_CSV_RENAMES == {
        "Costo TP": "Costo",
        "Total TP": "Total",
        "TP incompletas": "Incompletas",
    }
    assert not any("TP" in new for new in ml_metricas.TP_SOLO_CSV_RENAMES.values())
