"""Shared steps of the two sell in factura items repair scripts (design `handoffs/sell-in-factura-items-diseno.md` §6,
owner L3: "crea un script si querés para hacerlo, pero no lo ejecutemos, esperemos que me lo confirmen"):

- `sell_in_factura_items_corcisa` (tactical 41 to one invoice line with a % per item);
- `sell_in_factura_items_l3350` (the Epson L3350 at 8 % on bonuses 60 and 100).

Both share one safety shape: dry run by DEFAULT (it prints the plan, read only, and then plays the write inside a
transaction that is rolled back, so the services' own checks run); `--apply` writes only with `--confirmado`; before
writing it saves a JSON backup of what it will change; `--rollback <backup>` restores it. Every write goes through the
app's services (tactical full edit, bonus edit), so the audit rows, "pendiente de aprobación" and the recompute
queues behave as a manual edit.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Optional

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models.tactical import Tactical
from app.schemas.tacticals import TacticalIn

# What a tactical line takes back from a serialized child (`tacticals.serializar`).
_CAMPOS_LINEA = ("alcance", "marca", "categoria", "pedido_compra_id", "modo_monto", "valor", "tope_unidades",
                 "tope_monto", "reparto_criterio", "facturas_ct", "grupos", "items")  # fmt: skip
_CABECERA = ("tipo", "nombre", "marca", "referencia", "fecha_desde", "fecha_hasta", "moneda", "tc_modo",
             "tipo_cambio", "incluye_iva", "acumulable", "todas_tiendas", "tope_compartido", "nota")  # fmt: skip
SIN_CONFIRMAR = "--apply escribe solo con --confirmado (el dueño confirmó el caso): no se escribió nada."


class RepairRechazado(Exception):
    """The run cannot go on; the message (Spanish) is what the operator reads. Nothing was written."""


def _limpio(valor: Any) -> Any:
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, dict):
        return {k: _limpio(v) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_limpio(v) for v in valor]
    return valor


def sin_catalogo(filas: list[dict]) -> list[dict]:
    """An item list's rows as an edit body takes them (the catalog's code and description are read-only)."""
    return [{k: v for k, v in fila.items() if k not in ("codigo", "descripcion")} for fila in filas]


def definicion_guardada(db: Session, tactical_id: int) -> TacticalIn:
    """The tactical's stored definition as a full-edit body: its header and one line per line number (the children of
    a per-product line join back into one line, its products in order)."""
    from app.services import tacticals as service  # lazy: the scripts' --help needs no app import

    tactical = db.get(Tactical, tactical_id)
    if tactical is None:
        raise RepairRechazado(f"No existe el tactical {tactical_id}")
    fila = service.serializar(db, [tactical])[0]
    por_linea: dict[int, list[dict]] = defaultdict(list)
    for hijo in fila["lineas"]:
        if hijo["estado"] != "anulada":
            por_linea[hijo["linea"]].append(hijo)
    lineas = []
    for numero in sorted(por_linea):
        hijos = por_linea[numero]
        linea = {c: hijos[0].get(c) for c in _CAMPOS_LINEA}
        linea["grupos"] = linea["grupos"] or []
        linea["items"] = sin_catalogo(linea["items"] or [])
        productos = [p["item_id"] for h in hijos for p in h.get("productos", [])]
        linea["item_ids"] = productos if linea["alcance"] == "productos" else []
        linea["tope_por_producto"] = linea["alcance"] == "productos" and len(hijos) > 1
        lineas.append(linea)
    return TacticalIn(
        **{c: getattr(tactical, c) for c in _CABECERA},
        marcas=[m.marca for m in tactical.marcas],
        tiendas=[{"tipo": t.tipo, "store_id": t.store_id} for t in tactical.tiendas],
        lineas=lineas,
    )


@contextmanager
def descartada(engine: Engine) -> Iterator[Session]:
    """A session whose every write, commits included (they become savepoints), is rolled back at the end."""
    conn = engine.connect()
    trans = conn.begin()
    db = Session(bind=conn, join_transaction_mode="create_savepoint", autoflush=False)
    try:
        yield db
    finally:
        db.close()
        trans.rollback()
        conn.close()


def guardar_backup(directorio: Path, nombre: str, contenido: dict) -> Path:
    directorio.mkdir(parents=True, exist_ok=True)
    ruta = directorio / f"{nombre}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    ruta.write_text(json.dumps(_limpio(contenido), indent=2, default=str, ensure_ascii=False))
    return ruta


def leer_backup(ruta: Path, script: str) -> dict:
    contenido = json.loads(Path(ruta).read_text())
    if contenido.get("script") != script:
        raise RepairRechazado(f"El backup {ruta} no es de este script ({script})")
    return contenido


def argumentos(descripcion: str, argv: Optional[list[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=descripcion)
    parser.add_argument("--usuario-id", type=int, required=True, help="Who the edit is audited as.")
    parser.add_argument("--apply", action="store_true", help="Write; without it nothing is written (dry run).")
    parser.add_argument("--confirmado", action="store_true", help="Required with --apply: the owner confirmed it.")
    parser.add_argument("--rollback", type=Path, help="Restore what a backup of this script holds, then exit.")
    parser.add_argument("--backup-dir", type=Path, default=Path("."), help="Where --apply writes its JSON backup.")
    args = parser.parse_args(argv)
    if (args.apply or args.rollback) and not args.confirmado:
        parser.error(SIN_CONFIRMAR)
    return args


def imprimir(salida: dict) -> None:
    print(json.dumps(_limpio(salida), indent=2, default=str, ensure_ascii=False))
