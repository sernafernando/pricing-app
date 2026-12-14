"""`acceso_canal`: what each Métricas canal needs, shared by the Métricas board (`ml_metricas`) and the stock audit
(`ml_publications_view._fuera_view`) so neither reaches into the other's privates (metricas-auditoria S1)."""

from __future__ import annotations

from types import SimpleNamespace

from app.routers import ml_metricas, ventas_fuera_pdf
from app.services.ml_daily_metrics import acceso_canal


class FakePermisos:
    def __init__(self, *codes: str) -> None:
        self.codes = set(codes)

    def tiene_permiso(self, user, codigo: str) -> bool:
        return codigo in self.codes


USER = SimpleNamespace(id=1)


def test_the_board_uses_the_same_requirements() -> None:
    assert ml_metricas.PERMISOS_CANAL is acceso_canal.PERMISOS_CANAL
    assert ml_metricas.GANANCIA_CANAL is acceso_canal.GANANCIA_CANAL
    assert acceso_canal.PERMISO_FUERA == ventas_fuera_pdf.PERMISO_VER


def test_one_alternative_with_all_its_codes_meets_a_requirement() -> None:
    assert acceso_canal.cumple(FakePermisos("ml_metricas.ver"), USER, acceso_canal.VER_ML)
    assert acceso_canal.cumple(FakePermisos("ventas_ml.ver_dashboard"), USER, acceso_canal.VER_ML)
    assert not acceso_canal.cumple(FakePermisos(), USER, acceso_canal.VER_ML)


def test_faltan_fuera_is_none_on_ml_and_the_missing_figures_elsewhere() -> None:
    assert acceso_canal.faltan_fuera(FakePermisos(), USER, "ml") == frozenset()
    assert acceso_canal.faltan_fuera(FakePermisos(), USER, "fuera")
