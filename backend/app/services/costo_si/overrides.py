"""Costo SI overrides of a product (owner L69-L74): read them with what can be excluded, load one, remove one.

Only `costo_si_overrides` is written, never a GBP/ERP-synced table. Its trigger (`overrides_sql`) requeues the
product's costo SI from the override's day and the sell out campaigns that reach it; the recompute and the sell out
allocator then apply it (`fuentes`, `overrides_vigentes`). One more requeue is done here: an override that takes the
product out of a capped sell in line (by load mode, by line, or fijo: every line) changes how that line's cap goes
to its OTHER products. A sale-cost line's cap is walked by costo SI: its products are requeued from the line's first
day through `costo_si_encolar_bono`, the same function the line's own trigger uses (`queue._BONO`). An invoice-based
line's (base 'factura') is allocated by its reconcile (`sell_in.bonos`): the line is queued for it in
`sell_in_bono_dirty` (`bono_queue`), and the purchases it regenerates requeue their products' costo SI. Every override
of the product counts, not only the one loaded or removed: a new one ends an earlier one's window (and removing it
gives the window back), so the lines the earlier one excludes move too. Without this, the daily 06:00 requeue would
catch them.

Every check answers `OverrideInvalido` with a Spanish message the ficha shows as is.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, Iterable, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.models.costo_si import CostoSiOverride
from app.services.costo_si import fuentes, overrides_vigentes
from app.services.sell_in import bono_queue
from app.services.costo_si.overrides_vigentes import ALCANCE_COMPRA, ALCANCE_DE_BONO, SELL_IN_ALCANCES, SELL_OUT_TIPOS


class ProductoNoEncontrado(LookupError):
    pass


class OverrideNoEncontrado(LookupError):
    pass


class OverrideYaAnulado(ValueError):
    pass


class OverrideInvalido(ValueError):
    """A load or removal the API refuses (422); the message is for the user."""


_PRODUCTO_SQL = text("SELECT 1 FROM productos_erp WHERE item_id = :i")

# The costo SI in force on a day, as the readers resolve it (`lote`): the last step dated on or before it.
_COSTO_SI_SQL = text("""
    SELECT promedio_usd FROM costo_si_pasos
    WHERE item_id = :i AND (CAST(:d AS date) IS NULL OR fecha <= :d)
    ORDER BY fecha DESC, orden DESC LIMIT 1
""")

_USUARIOS_SQL = text("SELECT id, nombre FROM usuarios WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))

_BONOS_SQL = text("""
    SELECT b.id, b.descripcion, t.nombre, b.tactical_linea
    FROM sell_in_bonos_marca b LEFT JOIN tacticals t ON t.id = b.tactical_id
    WHERE b.id IN :ids
""").bindparams(bindparam("ids", expanding=True))

_COMPRAS_SQL = text("SELECT id, descripcion FROM sell_in_compras WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)

# Active campaigns reaching the product that end on or after its costo SI start (a back-dated override may need
# them): the reach rule the override trigger and the allocator use (`sell_out_alcance`).
_CAMPANAS_SQL = text("""
    SELECT c.id, c.nombre, c.tipo, c.fecha_desde, c.fecha_hasta
    FROM productos_erp p
    CROSS JOIN LATERAL sell_out_alcance(p.item_id, p.marca, p.categoria, p.subcategoria_id) a
    JOIN sell_out_campanas c ON c.id = a.campana_id
    WHERE p.item_id = :i AND (CAST(:desde AS date) IS NULL OR c.fecha_hasta >= :desde)
    ORDER BY c.fecha_desde, c.id
""")

_ENCOLAR_BONOS_SQL = text(
    "SELECT costo_si_encolar_bono(b) FROM sell_in_bonos_marca b WHERE b.id IN :ids ORDER BY b.id"
).bindparams(bindparam("ids", expanding=True))

# The active capped invoice-based lines (base 'factura') that reach the product: the scope rule of their reconcile
# (`sell_in.bonos._alcanzadas`; an invoice line reaches the products its operation invoiced).
_LINEAS_FACTURA_SQL = text("""
    SELECT b.id, b.alcance FROM sell_in_bonos_marca b
    JOIN productos_erp p ON p.item_id = :i
    WHERE b.estado = 'activa' AND b.base = 'factura' AND (b.tope_unidades IS NOT NULL OR b.tope_monto IS NOT NULL)
      AND ((b.alcance = 'marca' AND p.marca = b.marca AND (b.categoria IS NULL OR p.categoria = b.categoria))
        OR (b.alcance = 'categoria' AND p.categoria = b.categoria)
        OR (b.alcance = 'modelos'
            AND EXISTS (SELECT 1 FROM sell_in_bono_items bi WHERE bi.bono_id = b.id AND bi.item_id = p.item_id))
        OR (b.alcance = 'factura' AND EXISTS (
            SELECT 1 FROM pedido_compra_lineas_facturadas l WHERE l.pedido_id = b.pedido_id AND l.item_id = p.item_id)))
    ORDER BY b.id
""")

# One line for its reconcile: the queue's own upsert (`bono_queue`), as every trigger of that queue writes it.
_ENCOLAR_RECONCILE_SQL = text(bono_queue._UPSERT.format(tipo="'bono'", ref=":b"))
_NOTIFICAR_RECONCILE_SQL = text("SELECT pg_notify(:canal, '')")


def hoy() -> date:
    return datetime.now(fuentes.ZONA).date()


def _num(valor) -> Optional[float]:
    return float(valor) if valor is not None else None


def _lista(valor) -> list:
    return list(valor) if isinstance(valor, (list, tuple)) else []


def _costo_si(db: Session, item_id: int, dia: Optional[date]) -> Optional[Decimal]:
    valor = db.execute(_COSTO_SI_SQL, {"i": item_id, "d": dia}).scalar()
    return Decimal(valor) if valor is not None and valor > 0 else None  # never a 0 as a cost


def _usuarios(db: Session, ids: Iterable[Optional[int]]) -> Dict[int, Optional[str]]:
    ids = sorted({i for i in ids if i is not None})
    return dict(db.execute(_USUARIOS_SQL, {"ids": ids}).all()) if ids else {}


def _ref(usuario_id: Optional[int], nombres: Dict[int, Optional[str]]) -> Optional[dict]:
    return {"id": usuario_id, "nombre": nombres.get(usuario_id)} if usuario_id is not None else None


def _fila(f: CostoSiOverride, nombres: Dict[int, Optional[str]]) -> dict:
    return {
        "id": f.id,
        "fecha_desde": f.fecha_desde,
        "costo": _num(f.costo),
        "moneda": f.moneda,
        "se_actualiza": f.se_actualiza,
        "sell_in_alcances_excluidos": _lista(f.sell_in_alcances_excluidos),
        "sell_in_bonos_excluidos": _lista(f.sell_in_bonos_excluidos),
        "sell_in_compras_excluidas": _lista(f.sell_in_compras_excluidas),
        "sell_out_tipos_excluidos": _lista(f.sell_out_tipos_excluidos),
        "sell_out_campanas_excluidas": _lista(f.sell_out_campanas_excluidas),
        "motivo": f.motivo,
        "costo_si_anterior": _num(f.costo_si_anterior),
        "usuario": _ref(f.usuario_id, nombres),
        "created_at": f.created_at,
        "anulado": (
            {"por": _ref(f.anulado_por, nombres), "at": f.anulado_at, "motivo": f.anulado_motivo}
            if f.anulado_at is not None
            else None
        ),
    }


def _serializar(db: Session, filas: List[CostoSiOverride]) -> List[dict]:
    nombres = _usuarios(db, [i for f in filas for i in (f.usuario_id, f.anulado_por)])
    return [_fila(f, nombres) for f in filas]


def _existe(db: Session, item_id: int) -> None:
    if db.execute(_PRODUCTO_SQL, {"i": item_id}).first() is None:
        raise ProductoNoEncontrado(item_id)


def _moneda(db: Session, item_id: int) -> Optional[str]:
    try:
        return fuentes.moneda_de_producto(db, item_id)
    except fuentes.MonedaNoSoportada:
        return None


def _lineas_sell_in(db: Session, item_id: int, bonos: List[fuentes.Bono]) -> List[dict]:
    """The sell in lines that reach the product, named as the app names them: a tactical's line as
    '<tactical> · línea N', else its description. A sale-cost line and an invoice-based one (offered once, by the line
    that generated its purchases, with that line's own Alcance) are a 'bono'; a sell in loaded directly in Compras is
    a 'compra' (Factura)."""
    compras = fuentes.sell_ins_compras(db, item_id)
    de_linea: Dict[int, str] = {}  # invoice-based line -> its stored Alcance
    for c in compras:
        if c.bono_id is not None and c.bono_id not in de_linea:
            de_linea[c.bono_id] = c.alcance or ""
    lineas = [(b.id, b.alcance) for b in bonos] + [
        (bid, a) for bid, a in de_linea.items() if bid not in {b.id for b in bonos}
    ]
    out = []
    if lineas:
        nombres = {
            bid: (desc, tac, linea)
            for bid, desc, tac, linea in db.execute(_BONOS_SQL, {"ids": [bid for bid, _ in lineas]})
        }
        for bid, alcance in lineas:
            desc, tac, linea = nombres.get(bid, (None, None, None))
            label = f"{tac} · línea {linea}" if tac and linea else (desc or f"Sell in #{bid}")
            out.append({"tipo": "bono", "id": bid, "label": label, "alcance": ALCANCE_DE_BONO.get(alcance, alcance)})
    directas = [c for c in compras if c.bono_id is None]
    if directas:
        desc = dict(db.execute(_COMPRAS_SQL, {"ids": [c.id for c in directas]}).all())
        for c in directas:
            label = desc.get(c.id) or f"Sell in de compra #{c.id}"
            out.append({"tipo": "compra", "id": c.id, "label": label, "alcance": ALCANCE_COMPRA})
    return out


def leer(db: Session, item_id: int, puede_editar: bool) -> dict:
    """The product's overrides (newest first), the one governing today, its costo SI start and current value, and
    the options to exclude."""
    _existe(db, item_id)
    inicio = fuentes.inicio_de(db, item_id)
    filas = (
        db.query(CostoSiOverride)
        .filter(CostoSiOverride.item_id == item_id)
        .order_by(CostoSiOverride.fecha_desde.desc(), CostoSiOverride.id.desc())
        .all()
    )
    vigente = overrides_vigentes.vigente(overrides_vigentes.ventanas(filas), hoy())
    bonos = fuentes.bonos_de(db, item_id) if inicio is not None else []
    campanas = db.execute(_CAMPANAS_SQL, {"i": item_id, "desde": inicio}).all()
    return {
        "item_id": item_id,
        "moneda": _moneda(db, item_id),
        "inicio": inicio,
        "costo_si_actual": _num(_costo_si(db, item_id, None)),
        "puede_editar": puede_editar,
        "vigente_id": vigente.id if vigente is not None else None,
        "overrides": _serializar(db, filas),
        "opciones": {
            "sell_in_alcances": [{"valor": k, "label": v} for k, v in SELL_IN_ALCANCES.items()],
            "sell_in_lineas": _lineas_sell_in(db, item_id, bonos) if inicio is not None else [],
            "sell_out_tipos": [{"valor": k, "label": v} for k, v in SELL_OUT_TIPOS.items()],
            "sell_out_campanas": [
                {"id": cid, "label": nombre or f"Campaña #{cid}", "tipo": tipo, "fecha_desde": d, "fecha_hasta": h}
                for cid, nombre, tipo, d, h in campanas
            ],
        },
    }


def _excluye_linea(f: CostoSiOverride, bono_id: int, alcance: str) -> bool:
    """`OverrideVigente.no_aplica_bono` on a stored row (removed ones included: what they excluded moves back)."""
    return (
        not f.se_actualiza
        or bono_id in _lista(f.sell_in_bonos_excluidos)
        or ALCANCE_DE_BONO.get(alcance) in _lista(f.sell_in_alcances_excluidos)
    )


def encolar_lineas(db: Session, f: CostoSiOverride) -> None:
    """Requeue the other products of every capped sell in line the product's overrides take it out of (module doc):
    `f`, just loaded or removed, and the product's other active ones, whose windows `f` cut or gave back."""
    filas = [f] + [
        o
        for o in db.query(CostoSiOverride).filter(
            CostoSiOverride.item_id == f.item_id, CostoSiOverride.anulado_at.is_(None), CostoSiOverride.id != f.id
        )
    ]

    def excluida(bono_id: int, alcance: str) -> bool:
        return any(_excluye_linea(o, bono_id, alcance) for o in filas)

    ids = [
        b.id
        for b in fuentes.bonos_de(db, f.item_id)
        if (b.tope_unidades is not None or b.tope_monto is not None) and excluida(b.id, b.alcance)
    ]
    if ids:
        db.execute(_ENCOLAR_BONOS_SQL, {"ids": ids})
    de_factura = [bid for bid, alcance in db.execute(_LINEAS_FACTURA_SQL, {"i": f.item_id}) if excluida(bid, alcance)]
    for bid in de_factura:
        db.execute(_ENCOLAR_RECONCILE_SQL, {"b": bid})
    if de_factura:
        db.execute(_NOTIFICAR_RECONCILE_SQL, {"canal": bono_queue.CHANNEL})


def crear(db: Session, item_id: int, datos: dict, usuario_id: Optional[int]) -> dict:
    """Load an override (validated, module doc). Does not commit."""
    _existe(db, item_id)
    inicio = fuentes.inicio_de(db, item_id)
    if inicio is None:
        raise OverrideInvalido("El producto no tiene costo SI propio (combo o PC)")
    moneda = _moneda(db, item_id)
    if moneda is None:
        raise OverrideInvalido("La moneda de costo del producto no es ARS ni USD")
    costo = datos.get("costo")
    if costo is None or Decimal(costo) <= 0:
        raise OverrideInvalido("El costo SI es obligatorio y debe ser mayor que cero")
    desde = datos.get("fecha_desde")
    if desde is None:
        raise OverrideInvalido("La fecha desde es obligatoria")
    if desde < inicio:
        raise OverrideInvalido(
            f"La fecha desde no puede ser anterior al inicio del costo SI ({inicio.strftime('%d/%m/%Y')})"
        )
    if desde > hoy():
        raise OverrideInvalido("La fecha desde no puede ser posterior a hoy")
    motivo = (datos.get("motivo") or "").strip()
    if not motivo:
        raise OverrideInvalido("El motivo es obligatorio")
    alcances = list(dict.fromkeys(datos.get("sell_in_alcances_excluidos") or []))
    for a in alcances:
        if a not in SELL_IN_ALCANCES:
            raise OverrideInvalido(f"Modo de carga de sell in desconocido: {a}")
    tipos = list(dict.fromkeys(datos.get("sell_out_tipos_excluidos") or []))
    for t in tipos:
        if t not in SELL_OUT_TIPOS:
            raise OverrideInvalido(f"Tipo de sell out desconocido: {t}")
    bonos = sorted(set(datos.get("sell_in_bonos_excluidos") or []))
    compras = sorted(set(datos.get("sell_in_compras_excluidas") or []))
    se_actualiza = bool(datos.get("se_actualiza", True))
    if not se_actualiza and (alcances or bonos or compras):
        raise OverrideInvalido("Un costo SI fijo no aplica ningún sell in: no se eligen exclusiones de sell in")
    fila = CostoSiOverride(
        item_id=item_id,
        fecha_desde=desde,
        costo=Decimal(costo),
        moneda=moneda,
        se_actualiza=se_actualiza,
        sell_in_alcances_excluidos=alcances,
        sell_in_bonos_excluidos=bonos,
        sell_in_compras_excluidas=compras,
        sell_out_tipos_excluidos=tipos,
        sell_out_campanas_excluidas=sorted(set(datos.get("sell_out_campanas_excluidas") or [])),
        motivo=motivo,
        costo_si_anterior=_costo_si(db, item_id, desde),
        usuario_id=usuario_id,
    )
    db.add(fila)
    db.flush()
    encolar_lineas(db, fila)
    db.refresh(fila)
    return _serializar(db, [fila])[0]


def anular(db: Session, item_id: int, override_id: int, motivo: Optional[str], usuario_id: Optional[int]) -> dict:
    """Remove an override, softly: the history is recomputed as if it never existed. Does not commit."""
    fila = db.get(CostoSiOverride, override_id)
    if fila is None or fila.item_id != item_id:
        raise OverrideNoEncontrado(override_id)
    motivo = (motivo or "").strip()
    if not motivo:
        raise OverrideInvalido("El motivo es obligatorio")
    if fila.anulado_at is not None:
        raise OverrideYaAnulado(override_id)
    fila.anulado_por = usuario_id
    fila.anulado_at = datetime.now(timezone.utc)
    fila.anulado_motivo = motivo
    db.flush()
    encolar_lineas(db, fila)
    db.refresh(fila)
    return _serializar(db, [fila])[0]
