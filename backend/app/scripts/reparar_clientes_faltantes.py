"""One-off repair: add the GBP customers Pricing never received (handoffs/crons-al-worker-tarea.md; owner 23/12:
"dale", dry run shown to him first).

At 06:00 one customers job made the other skip everyone created during the night, and no job read them again: 4,371
customers of 2026. GBP is their only source, so it is asked, but only for the numbers missing between the ones we have:
they come in runs, a few hundred short reads instead of the 400,000 customers.

It only ADDS customers that are not there. An existing one is never touched, nor any correction made in Pricing: the
IVA condition checked with ARCA lives in its own table (`cliente_condicion_iva`).

    python app/scripts/reparar_clientes_faltantes.py [--desde-id N] [--hasta-id N] [--segundos 50]
        dry-run (default): how many are missing, by month of creation; counts only, writes nothing
    ... --apply
        adds them, one transaction per read, and keeps a copy of each in tb_customer_backup_faltantes_<YYYYMMDDHHMM>
    python app/scripts/reparar_clientes_faltantes.py --rollback <that table>
        removes the ones it added, except those that changed or that something in Pricing uses since

A run ends after `--segundos` and prints the `--desde-id` to go on from. Deploy the fix of the customers jobs first, or
every night leaves more out. Run in prod only with the owner's OK.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.dialects.postgresql import insert  # noqa: E402
from sqlalchemy.exc import DataError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.models.tb_customer import TBCustomer  # noqa: E402

COMP_ID = 1
_BACKUP = re.compile(r"^tb_customer_backup_faltantes_\d{12}$")
MAX_NUMEROS = 2000  # numbers asked per read
SEGUNDOS = 50
PAUSA_SEGUNDOS = 0.5
TIMEOUT_GBP = 30.0
MAX_ERRORES_SEGUIDOS = 3
# Where Pricing keeps what people or jobs attach to a customer. The undo only asks whether a row exists; it shows none.
_USOS = {
    "odoo_clientes": "pricing_cust_id",
    "cliente_condicion_iva": "cust_id",
    "cliente_vendedor": "cust_id",
    "clientes_contactos": "cust_id",
    "cliente_datos_tn": "cust_id",
    "crm_oportunidades": "cust_id",
    "crm_clasificaciones": "cust_id",
    "mail_mensajes": "cliente_cust_id",
    "tn_orders": "cliente_id",
    "whatsapp_chats": "cust_id",
    "whatsapp_accesos_cliente": "cust_id",
    "rma_casos": "cust_id",
    "etiquetas_envio": "manual_cust_id",
}
# GBP fields; our column is the same name in lower case.
_TEXTOS = (
    "cust_name cust_name1 cust_taxNumber cust_address cust_city cust_zip cust_phone1 cust_cellPhone cust_email"
    " cust_MercadoLibreNickName cust_MercadoLibreID cust_GBPComunityID"
).split()
_LARGOS = {campo.lower(): TBCustomer.__table__.c[campo.lower()].type.length for campo in _TEXTOS}
_ENTEROS = "bra_id fc_id tnt_id country_id state_id sm_id sm_id_2 prli_id".split()


class GbpVacio(RuntimeError):
    """GBP answers with nothing even for customers we hold: "nobody is missing" would be false."""


class RespuestaInvalida(RuntimeError):
    """GBP did not answer with the customers of the range asked."""


@dataclass
class Resultado:
    pedidos: int = 0
    encontrados: int = 0
    agregados: int = 0
    rechazados: list[int] = field(default_factory=list)
    por_mes: Counter[str] = field(default_factory=Counter)
    sin_respuesta: list[tuple[int, int]] = field(default_factory=list)
    seguir_desde: int | None = None


def _fecha(valor: Any) -> datetime | None:
    if not valor:
        return None
    for leer in (
        lambda v: datetime.fromisoformat(v.replace("Z", "")),
        lambda v: datetime.strptime(v, "%m/%d/%Y %I:%M:%S %p"),
    ):
        try:
            return leer(str(valor))
        except ValueError:
            continue
    return None


def cliente_desde_gbp(registro: dict[str, Any]) -> dict[str, Any]:
    """The `tb_customer` row of a `scriptCustomer` record, with the columns the customers sync writes. A text longer than
    its column is cut, as that sync does."""
    textos = {campo.lower(): registro.get(campo) for campo in _TEXTOS}
    return {
        "comp_id": COMP_ID,
        "cust_id": int(registro["cust_id"]),
        **{campo: valor if valor is None else str(valor)[: _LARGOS[campo]] for campo, valor in textos.items()},
        **{campo: registro.get(campo) for campo in _ENTEROS},
        "cust_inactive": str(registro.get("cust_inactive")).lower() in ("true", "1", "yes"),
        "cust_cd": _fecha(registro.get("cust_cd")),
        "cust_lastupdate": _fecha(registro.get("cust_LastUpdate")),
    }


def pedir_a_gbp(desde: int, hasta: int) -> list[dict[str, Any]]:
    respuesta = httpx.get(
        settings.GBP_PARSER_URL,
        params={"strScriptLabel": "scriptCustomer", "fromCustID": desde, "toCustID": hasta},
        timeout=TIMEOUT_GBP,
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    if not isinstance(datos, list):
        raise RespuestaInvalida("la respuesta no es una lista")
    if not datos or (len(datos) == 1 and "Column1" in datos[0]):
        return []
    if any(not desde <= int(d.get("cust_id") or 0) <= hasta for d in datos):
        raise RespuestaInvalida("devolvió clientes de otro rango")
    return [d for d in datos if int(d.get("comp_id") or COMP_ID) == COMP_ID]


def huecos(db: Session, desde: int, hasta: int | None) -> list[tuple[int, int]]:
    """The runs of numbers we do not have, up to our highest customer (the sync brings the ones above it)."""
    return [
        (a, b)
        for a, b in db.execute(
            text(
                "SELECT anterior + 1, LEAST(cust_id - 1, :hasta) FROM ("
                " SELECT cust_id, COALESCE(lag(cust_id) OVER (ORDER BY cust_id), :desde - 1) AS anterior"
                " FROM tb_customer WHERE comp_id = :comp AND cust_id >= :desde"
                ") t WHERE cust_id > anterior + 1 AND anterior + 1 <= :hasta ORDER BY 1"
            ),
            {"comp": COMP_ID, "desde": desde, "hasta": hasta or 2**31 - 1},
        )
    ]


def tramos(faltan: Sequence[tuple[int, int]], maximo: int = MAX_NUMEROS) -> Iterator[tuple[int, int]]:
    """The ranges to ask for: close runs share a read, a long one takes several."""
    inicio = fin = None
    for a, b in faltan:
        while a <= b:
            if inicio is None:
                inicio = a
            tope = inicio + maximo - 1
            if a > tope:
                yield inicio, fin
                inicio = None
                continue
            fin = min(b, tope)
            a = fin + 1
    if inicio is not None:
        yield inicio, fin


def _comprobar_vacio(db: Session, desde: int, hasta: int) -> None:
    """GBP answered with nobody: right only if we hold nobody there either and it still knows our nearest customer."""
    adentro, vecino = db.execute(
        text(
            "SELECT count(*) FILTER (WHERE cust_id BETWEEN :a AND :b),"
            " COALESCE(max(cust_id) FILTER (WHERE cust_id < :a), min(cust_id) FILTER (WHERE cust_id > :b))"
            " FROM tb_customer WHERE comp_id = :comp"
        ),
        {"comp": COMP_ID, "a": desde, "b": hasta},
    ).one()
    db.commit()
    if adentro or not pedir_a_gbp(vecino, vecino):
        raise GbpVacio(f"no devolvió a nadie entre {desde} y {hasta}, ni a clientes que ya tenemos")


def _agregar(db: Session, backup: str, filas: list[dict[str, Any]], resultado: Resultado) -> None:
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    db.execute(text("SET LOCAL statement_timeout = '30s'"))
    agregados = []
    for fila in filas:
        try:
            with db.begin_nested():
                alta = insert(TBCustomer).values(fila).on_conflict_do_nothing()
                if db.execute(alta).rowcount:
                    agregados.append(fila["cust_id"])
        except DataError:
            resultado.rechazados.append(fila["cust_id"])
    db.execute(
        text(f"INSERT INTO {backup} SELECT * FROM tb_customer WHERE comp_id = :comp AND cust_id = ANY(:ids)"),
        {"comp": COMP_ID, "ids": agregados},
    )
    db.commit()
    resultado.agregados += len(agregados)


def reparar(
    db: Session,
    *,
    desde: int = 1,
    hasta: int | None = None,
    backup: str | None = None,
    segundos: float = SEGUNDOS,
    pausa: float = PAUSA_SEGUNDOS,
) -> Resultado:
    """Ask GBP for the missing numbers; with `backup` (a table name) add what it returns, without it only count."""
    resultado = Resultado()
    limite = time.monotonic() + segundos
    faltan = huecos(db, desde, hasta)
    if backup:
        db.execute(text(f"CREATE TABLE {backup} (LIKE tb_customer)"))
    db.commit()  # no transaction is held while GBP answers
    if backup:
        print(f"Copia de los que se agregan, para deshacer: --rollback {backup}", flush=True)
    errores = 0
    for a, b in tramos(faltan):
        if time.monotonic() > limite or errores >= MAX_ERRORES_SEGUIDOS:
            resultado.seguir_desde = a
            break
        resultado.pedidos += 1
        try:
            registros = pedir_a_gbp(a, b)
            if not registros:
                _comprobar_vacio(db, a, b)
        except GbpVacio as error:
            print(f"  Se detiene: GBP {error}")
            resultado.sin_respuesta.append((a, b))
            resultado.seguir_desde = a
            break
        except (httpx.HTTPError, ValueError, RespuestaInvalida) as error:
            print(f"  GBP no respondió bien por {a}-{b}: {type(error).__name__}")
            resultado.sin_respuesta.append((a, b))
            errores += 1
            continue
        errores = 0
        filas = [cliente_desde_gbp(r) for r in registros]
        tenemos = set(
            db.scalars(
                text("SELECT cust_id FROM tb_customer WHERE comp_id = :comp AND cust_id BETWEEN :a AND :b"),
                {"comp": COMP_ID, "a": a, "b": b},
            )
        )
        nuevas = sorted((f for f in filas if f["cust_id"] not in tenemos), key=lambda f: f["cust_id"])
        resultado.encontrados += len(nuevas)
        resultado.por_mes.update(f"{f['cust_cd']:%Y-%m}" if f["cust_cd"] else "sin fecha" for f in nuevas)
        if backup and nuevas:
            try:
                _agregar(db, backup, nuevas, resultado)
            except Exception:
                print(f"Se cortó con {resultado.agregados} agregados. Para seguir: --desde-id {a}", flush=True)
                raise
        else:
            db.commit()
        time.sleep(pausa)
    return resultado


def revertir(db: Session, backup: str) -> tuple[int, int]:
    """Remove the added customers. Returns (removed, kept because they changed or are in use)."""
    if not _BACKUP.fullmatch(backup) or not db.scalar(text("SELECT to_regclass(:t)"), {"t": backup}):
        raise ValueError(f"{backup} is not a backup of this script")
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    db.execute(text("SET LOCAL statement_timeout = '60s'"))
    total = db.scalar(text(f"SELECT count(*) FROM {backup}"))
    sin_uso = " ".join(
        f"AND NOT EXISTS (SELECT 1 FROM {tabla} u WHERE u.{columna} = c.cust_id)" for tabla, columna in _USOS.items()
    )
    quitados = db.execute(
        text(
            f"DELETE FROM tb_customer c USING {backup} b WHERE c.comp_id = b.comp_id AND c.cust_id = b.cust_id"
            f" AND to_jsonb(c) = to_jsonb(b) {sin_uso}"
        )
    ).rowcount
    db.commit()
    return quitados, total - quitados


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--desde-id", type=int, default=1, help="first customer number to look at")
    parser.add_argument("--hasta-id", type=int, default=None, help="last customer number (default: our highest)")
    parser.add_argument("--segundos", type=float, default=SEGUNDOS, help="stop after this time and say where to go on")
    accion = parser.add_mutually_exclusive_group()
    accion.add_argument("--apply", action="store_true", help="add the customers (with a copy); default is a dry-run")
    accion.add_argument("--rollback", metavar="TABLE", default=None, help="undo the run that made this table")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, sesion: Callable[[], Session] | None = None) -> None:
    args = parse_args(argv)
    if sesion is None:
        from app.core.database import SessionLocal

        sesion = SessionLocal
    db = sesion()
    try:
        if args.rollback:
            quitados, quedan = revertir(db, args.rollback)
            print(f"Clientes quitados: {quitados}. Se dejan, porque cambiaron o están en uso: {quedan}")
            return
        backup = f"tb_customer_backup_faltantes_{datetime.now():%Y%m%d%H%M}" if args.apply else None
        print("APPLY" if backup else "PRUEBA EN SECO (no escribe nada)")
        r = reparar(db, desde=args.desde_id, hasta=args.hasta_id, backup=backup, segundos=args.segundos)
        for mes, cantidad in sorted(r.por_mes.items()):
            print(f"  alta {mes}: {cantidad}")
        print(f"Consultas a GBP: {r.pedidos}. Clientes que faltan: {r.encontrados}")
        if backup:
            numeros = f" (números {', '.join(map(str, r.rechazados))})" if r.rechazados else ""
            print(f"Agregados: {r.agregados}. Rechazados por la base: {len(r.rechazados)}{numeros}")
        if r.sin_respuesta:
            print("Rangos sin respuesta de GBP, para repetir:", ", ".join(f"{a}-{b}" for a, b in r.sin_respuesta))
        if r.seguir_desde:
            print(f"Falta seguir: --desde-id {r.seguir_desde}")
        elif not r.sin_respuesta:
            print("Rango completo")
        if r.sin_respuesta:
            raise SystemExit(1)
    finally:
        db.rollback()
        db.close()


if __name__ == "__main__":
    main()
