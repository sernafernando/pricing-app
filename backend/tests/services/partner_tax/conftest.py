"""Shared pieces of the own-tax-registry tests. Every name and CUIT here is invented."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.models.commercial_transaction import CommercialTransaction
from app.models.odoo_cliente import ORIGENES, OdooCliente
from app.models.partner_tax_status import CONFIG_ID, PartnerTaxConfig
from app.models.proveedor import OrigenProveedor, Proveedor
from app.models.proveedor_datos_fiscales import ProveedorDatosFiscales
from app.models.tb_customer import TBCustomer
from app.models.tb_fiscal_class import TBFiscalClass

NOW = datetime(2026, 12, 23, 5, 0, tzinfo=UTC)
TODAY = date(2026, 12, 23)
CUIT = "20999999999"
CUIT_2 = "27888888883"
CUIT_3 = "27777777772"
FC = {"RI": 1, "CF": 2, "MONO": 3, "EXENTO": 4}

RI: dict[str, Any] = {
    "estadoClave": "ACTIVO",
    "impuesto": [{"idImpuesto": 30, "estado": "AC"}, {"idImpuesto": 10, "estado": "ACTIVO"}],
    "constancia": {"regimenGeneral": True, "monotributo": False, "errores": []},
}
MONO: dict[str, Any] = {
    "estadoClave": "ACTIVO",
    "impuesto": [{"idImpuesto": 20, "estado": "AC"}],
    "categoria": [{"idImpuesto": 20, "descripcionCategoria": "D LOCACIONES DE SERVICIO"}],
    "constancia": {"regimenGeneral": False, "monotributo": True, "errores": []},
}


class FakeAfip:
    """Answers `get_persona` from a dict and records every CUIT asked."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    async def get_persona(self, cuit: str) -> tuple[dict[str, Any], str]:
        self.asked.append(cuit)
        answer = self.answers[cuit]
        if isinstance(answer, Exception):
            raise answer
        return answer, "ws_sr_constancia_inscripcion"


@pytest.fixture()
def fiscal_classes(db) -> None:
    db.add_all(
        [
            TBFiscalClass(fc_id=FC["RI"], fc_desc="IVA Responsable Inscripto"),
            TBFiscalClass(fc_id=FC["CF"], fc_desc="Consumidor Final"),
            TBFiscalClass(fc_id=FC["MONO"], fc_desc="Responsable Monotributo"),
            TBFiscalClass(fc_id=FC["EXENTO"], fc_desc="IVA Sujeto Exento"),
        ]
    )
    db.flush()


@pytest.fixture()
def open_session(db):
    @contextmanager
    def _open():
        yield db

    return _open


def switch_on(db, **periods: int) -> None:
    db.merge(PartnerTaxConfig(id=CONFIG_ID, enabled=True, **{"ttl_days": 30, "active_days": 90, **periods}))
    db.flush()


def customer(db, cust_id: int, number: str | None = CUIT, *, fc: str = "MONO", tnt_id: int = 1, **extra: Any) -> None:
    db.add(
        TBCustomer(
            comp_id=1,
            cust_id=cust_id,
            cust_name=f"Cliente {cust_id}",
            cust_taxnumber=number,
            tnt_id=tnt_id,
            fc_id=FC[fc],
            **extra,
        )
    )
    db.flush()


def own_record(db, cust_id: int, number: str) -> None:
    """Pricing's own record of a customer, a copy: what the GBP mirror has wins, and this fills what it lacks."""
    db.add(
        OdooCliente.desde_gbp(
            cust_id,
            nombre=f"Cliente {cust_id}",
            documento_tipo="CUIT",
            documento=number,
            condicion_fiscal="Responsable Monotributo",
            origen=ORIGENES[0],
        )
    )
    db.flush()


def supplier(db, supp_id: int, number: str | None = CUIT, *, condition: str | None = "Monotributista") -> Proveedor:
    row = Proveedor(supp_id=supp_id, comp_id=1, nombre=f"Proveedor {supp_id}", cuit=number, origen=OrigenProveedor.ERP)
    db.add(row)
    db.flush()
    if condition:
        db.add(ProveedorDatosFiscales(proveedor_id=row.id, condicion_iva=condition))
        db.flush()
    return row


def document(db, ct_id: int, *, days_ago: int = 1, df_id: int = 105, **partner: int) -> None:
    when = datetime.combine(TODAY, datetime.min.time()) - timedelta(days=days_ago)
    db.add(CommercialTransaction(comp_id=1, ct_transaction=ct_id, ct_date=when, df_id=df_id, **partner))
    db.flush()
