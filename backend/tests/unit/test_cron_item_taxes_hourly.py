"""The full item-taxes sync runs every hour of the working day, not only once a night.

A tax change in GBP (for example 10.5% -> 21%) does not move `item_LastUpdate`, so the incremental item sync never
sees it; only the full `sync_item_taxes` (one `scriptItemTaxes` call that replaces every item's taxes) brings it.
Run once a night, a change made in the morning stayed wrong in Pricing until the next day.
"""

from pathlib import Path

CRON = Path(__file__).resolve().parents[3] / "deploy" / "cron.d" / "pricing-app-faltantes"
# The container's clock is UTC: 06-21 ART = 9-23,0 UTC (see the file's header).
HORAS_LABORALES = set(range(9, 24)) | {0}


def _horas(campo: str) -> set[int]:
    horas: set[int] = set()
    for parte in campo.split(","):
        if parte == "*":
            return set(range(24))
        if "-" in parte:
            desde, hasta = parte.split("-")
            horas |= set(range(int(desde), int(hasta) + 1))
        else:
            horas.add(int(parte))
    return horas


def _lineas_sync_item_taxes() -> list[list[str]]:
    lineas = []
    for linea in CRON.read_text().splitlines():
        if linea.startswith("#") or "-m app.scripts.sync_item_taxes " not in f"{linea} ":
            continue
        lineas.append(linea.split())
    return lineas


def test_the_full_item_taxes_sync_runs_every_working_hour() -> None:
    cubiertas: set[int] = set()
    for campos in _lineas_sync_item_taxes():
        assert not campos[1].startswith("*/"), campos
        cubiertas |= _horas(campos[1])
    assert HORAS_LABORALES <= cubiertas


def test_the_nightly_run_stays() -> None:
    assert any(campos[:2] == ["0", "7"] for campos in _lineas_sync_item_taxes())
