"""Serials from a file (odoo-roadmap I, captures 3 to 6): a TXT or an Excel of one product, or an Excel with a product
per column, its EAN on top.

The preview is the load itself, undone at the end: what it shows is what confirming does. Which purchase the units came
in is never guessed: the only one that waits for serials of that product, the one the screen was opened from, or a
question.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, NamedTuple, Optional
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ERROR_CODES
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.pedido_compra import PedidoCompra
from app.models.producto import ProductoERP
from app.models.proveedor import Proveedor
from app.models.serial_unit import SerialUnit
from app.models.supplier_order import SupplierOrder, TrialSupplier
from app.models.tb_item import TBItem
from app.models.usuario import Usuario
from app.schemas.serial_units import Choice, FileColumn, FileOut, LeftOut, ProductOption, PurchaseId, PurchaseOption
from app.services import recepcion_service, serial_loading, serial_units, supplier_order_reception, trial_products
from app.services.serial_units import LineUnits, NewOrder, Purchase, SerialsRefused, TooManySerials

MAX_BYTES = 5 * 1024 * 1024
# An .xlsx is a zip: a small one can be huge once opened, and its texts are read whole.
MAX_OPENED_BYTES = 50 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 100
# Excel keeps a whole number exact up to 15 digits; a longer one has lost some.
_EXACT = 10**15
_SCIENTIFIC = re.compile(r"^\d([.,]\d+)?E\+\d+$", re.IGNORECASE)
_TITLES = {
    *("serie", "series", "serial", "serials", "sn", "serialnumber", "nserie", "nroserie", "numeroserie"),
    *("ndeserie", "nrodeserie", "numerodeserie"),
}
_LOST_DIGITS = "Perdió dígitos en Excel. Poné la celda como texto y volvé a escribirla"
# One file at a time: two of them with the same serials in different columns would wait for each other for ever.
_TURN = text("SELECT pg_advisory_xact_lock(hashtext('serial_files'))")


class Cell(NamedTuple):
    serial: str
    number: bool = False
    # Why it can't be a serial, when the file already says so.
    code: Optional[str] = None
    reason: str = ""


@dataclass
class Column:
    cells: list[Cell]
    letter: Optional[str] = None
    ean: str = ""


@dataclass
class _Target:
    """Where a column goes, or why it doesn't go in."""

    column: Column
    out: FileColumn
    lines: list[LineUnits] = field(default_factory=list)
    units: list[SerialUnit] = field(default_factory=list)
    # The new serials it brought when they were more than the units.
    excess: int = 0


def load_file(
    db: Session,
    name: str,
    content: bytes,
    user: Usuario,
    *,
    item_id: Optional[int] = None,
    pedido_id: Optional[PurchaseId] = None,
    choices: Optional[Mapping[int, Choice]] = None,
    operador_id: Optional[int] = None,
    save: bool = False,
) -> FileOut:
    """With `item_id`, the only column is all of that product; without it, each column brings its EAN. Nothing stays
    unless `save`."""
    columns = read(name, content, multiple=item_id is None)
    db.execute(_TURN)
    targets = _targets(db, columns, item_id, pedido_id, choices or {}, serial_loading.sees_new(db, user))
    # All the purchases before any serial, and in the same order for everyone (a scan locks its purchase first too).
    for purchase in serial_units.in_turn({target.lines[0].line.purchase for target in targets if target.lines}):
        serial_units.lock_purchase(db, purchase)
    seen: dict[str, str] = {}
    gone: dict[tuple[Optional[Purchase], int], int] = defaultdict(int)
    for target in targets:
        if target.lines:  # an earlier column can be of the same product
            line = target.lines[0].line
            target.out.waiting -= gone[line.purchase, line.item_id]
        _load(db, target, seen, user, operador_id)
        if target.lines:
            gone[line.purchase, line.item_id] += target.out.enters
    for pedido, item in gone:
        same = [t for t in targets if t.lines and (t.lines[0].line.purchase, t.lines[0].line.item_id) == (pedido, item)]
        _refuse_together(db, same)
    if save:
        for purchase in serial_units.in_turn(
            {target.lines[0].line.purchase for target in targets if target.out.enters}
        ):
            settle(db, purchase, user)
        db.commit()
    else:
        db.rollback()
    return FileOut(saved=save, columns=[target.out for target in targets])


def settle(db: Session, purchase: Purchase, user: Usuario) -> None:
    """The state of a purchase after its serials changed, each kind with its own reception."""
    if isinstance(purchase, NewOrder):
        supplier_order_reception.settle_serials(db, purchase.id, user.id)
    else:
        recepcion_service.settle_serials(db, purchase, user)


# --- Reading the file --------------------------------------------------------------------------------------------


def read(name: str, content: bytes, multiple: bool) -> list[Column]:
    kind = name.lower().rpartition(".")[2]
    if len(content) > MAX_BYTES:
        raise SerialsRefused("El archivo pesa más de 5 MB")
    if kind == "txt" and not multiple:
        columns = [Column(_read_txt(content))]
    elif kind == "xlsx":
        columns = _read_xlsx(content, multiple)
    else:
        raise SerialsRefused(
            "La subida múltiple va en un Excel (.xlsx)" if kind == "txt" else "El archivo tiene que ser .txt o .xlsx"
        )
    if not any(column.cells for column in columns):
        raise SerialsRefused("El archivo no tiene ninguna serie")
    for column in columns:
        if _numbers_the_rows(column.cells):
            where = f"La columna {column.letter} tiene" if column.letter else "El archivo tiene"
            raise SerialsRefused(f"{where} 1, 2, 3…: es el número de fila, no las series. Sacalo y volvé a subirlo")
    return columns


def _numbers_the_rows(cells: Sequence[Cell]) -> bool:
    """1, 2, 3… under a title or not."""
    serials = [cell.serial for cell in cells]
    if serials and not serials[0].isdigit():
        serials = serials[1:]
    return len(serials) > 1 and serials == [str(n) for n in range(1, len(serials) + 1)]


def _read_txt(content: bytes) -> list[Cell]:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):  # Notepad's "Unicode"
        plain = content.decode("utf-16", errors="replace")
    else:
        try:
            plain = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            plain = content.decode("latin-1")
    # Not `splitlines`: it also cuts at the characters nobody sees, which have to be refused.
    rows = re.split(r"\r\n|\r|\n", plain)
    if len(rows) > MAX_ROWS + 1:
        raise SerialsRefused(f"El archivo tiene más de {MAX_ROWS} renglones")
    return _titled([cell for row in rows if (cell := _cell(row))])


def _read_xlsx(content: bytes, multiple: bool) -> list[Column]:
    try:
        with ZipFile(BytesIO(content)) as parts:
            if sum(part.file_size for part in parts.infolist()) > MAX_OPENED_BYTES:
                raise SerialsRefused("El Excel es demasiado grande. Dejá solo las series y volvé a subirlo")
        book = load_workbook(BytesIO(content), read_only=True, data_only=True)
        sheet = book.worksheets[0]
        sheet.reset_dimensions()  # what the file says about its size can be wrong
        rows = list(sheet.iter_rows(max_row=MAX_ROWS + 2, max_col=MAX_COLUMNS + 1, values_only=True))
    except (
        *(BadZipFile, InvalidFileException, ZlibError, KeyError, ValueError, IndexError, OSError),
        *(SyntaxError, TypeError),  # a broken XML inside, or another program's styles
    ) as exc:
        raise SerialsRefused(
            "No se pudo leer el Excel. Abrilo, guardalo de nuevo como .xlsx y volvé a subirlo"
        ) from exc
    # The reader fills with empty cells up to what it was asked for.
    filled = [(row, index) for row, cells in enumerate(rows) for index, value in enumerate(cells) if value is not None]
    if any(row > MAX_ROWS for row, _ in filled):
        raise SerialsRefused(f"El archivo tiene más de {MAX_ROWS} filas")
    width = max((index + 1 for _, index in filled), default=0)
    if width > MAX_COLUMNS:
        raise SerialsRefused(f"El archivo tiene más de {MAX_COLUMNS} columnas")
    if not multiple and width > 1:
        raise SerialsRefused(
            "El Excel tiene más de una columna. Dejá solo la de las series, en la primera, o marcá «Subida múltiple» si "
            "son varios productos"
        )
    columns = []
    for index in range(width):
        values = [row[index] if index < len(row) else None for row in rows]
        ean = _cell(values[0]) if multiple else None
        cells = _titled([cell for value in (values[1:] if multiple else values) if (cell := _cell(value))])
        if cells or ean:
            letter = get_column_letter(index + 1) if multiple else None
            columns.append(Column(cells, letter, ean.serial if ean else ""))
    return columns


def _cell(value: Any) -> Optional[Cell]:
    """None for an empty one."""
    if value is None:
        return None
    if isinstance(value, str):
        shown = value.replace("\ufeff", "").strip()
        if not shown:
            return None
        if _SCIENTIFIC.match(shown):
            return Cell(shown, code="digits", reason=_LOST_DIGITS)
        if shown in ERROR_CODES:
            return Cell(shown, code="cell", reason="Es un error de Excel, no una serie")
        return Cell(value.strip())
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 and value == int(value):
        if value < _EXACT:
            return Cell(str(int(value)), number=True)
        return Cell(f"{value:.5E}".replace(".", ","), code="digits", reason=_LOST_DIGITS)
    return Cell(str(value), code="cell", reason="No es un texto ni un número entero. Poné la celda como texto")


def _titled(cells: list[Cell]) -> list[Cell]:
    """The first one can be the column's title."""
    if cells:
        plain = unicodedata.normalize("NFKD", cells[0].serial.lower())
        if "".join(char for char in plain if char.isalnum()) in _TITLES:
            cells[0] = cells[0]._replace(code="title", reason="Es el título de la columna, no una serie")
    return cells


# --- Which product and which purchase ----------------------------------------------------------------------------


def _targets(
    db: Session,
    columns: Sequence[Column],
    item_id: Optional[int],
    pedido_id: Optional[PurchaseId],
    choices: Mapping[int, Choice],
    new: bool,
) -> list[_Target]:
    eans = {column.ean.upper() for column in columns if column.ean}
    found_by = (
        select(ProductoERP.item_id, ProductoERP.codigo, ProductoERP.descripcion)
        .where(func.upper(ProductoERP.codigo).in_(eans))
        .order_by(ProductoERP.item_id)
    )
    if item_id is not None:  # chosen in the list of `serial_loading.products`, which reads them from here
        found_by = select(TBItem.item_id, TBItem.item_code, TBItem.item_desc).where(
            TBItem.item_id == item_id, TBItem.comp_id == 1
        )
    products: dict[str, dict[int, str]] = defaultdict(dict)
    for found, code, name in db.execute(found_by):
        products[(code or "").upper() if item_id is None else ""][found] = name or str(found)
        if item_id is not None:
            columns[0].ean = code or str(found)
    if item_id is None:
        for code, (found, name) in trial_products.by_ean(db, eans).items():
            products[code][found] = name
    for found, (code, name) in trial_products.names(db, [item_id or 0]).items():
        products[""][found], columns[0].ean = name, code
    waiting: dict[int, dict[Purchase, list[LineUnits]]] = defaultdict(lambda: defaultdict(list))
    for units in serial_loading.waiting(db, [found for group in products.values() for found in group], new):
        waiting[units.line.item_id][units.line.purchase].append(units)
    purchases = _purchases(db, {purchase for group in waiting.values() for purchase in group})

    targets = []
    for index, column in enumerate(columns):
        out = FileColumn(column=column.letter, code=column.ean, found=len(column.cells))
        target = _Target(column, out)
        targets.append(target)
        choice = choices.get(index, Choice())
        options = products.get(column.ean.upper() if item_id is None else "", {})
        product = choice.item_id if choice.item_id in options else next(iter(options), None)
        if product is None:
            out.blocked = (
                "Ese EAN no es de ningún producto. Corregilo en el Excel o cargalo en la ficha del producto."
                if column.ean
                else "Falta el EAN en la primera fila."
            )
            continue
        if len(options) > 1 and choice.item_id not in options:
            out.products = [ProductOption(item_id=one, name=name) for one, name in options.items()]
            continue
        out.name = options[product]
        arrived = waiting[product]
        if not arrived:
            out.blocked = (
                "No hay unidades de este producto esperando su serie. Solo se serian las que llegaron en una compra con "
                "orden en GBP."
                if serial_units.needs_serial(db, product)
                else "Este producto no lleva serie: se cuenta en Compras y se vende con su EAN. No hay nada que cargar."
            )
            continue
        said = [serial_units.purchase_of(one) for one in (choice.pedido_id, pedido_id) if one is not None]
        chosen = next((one for one in said if one in arrived), None)
        if chosen is None and len(arrived) > 1:
            out.purchases = [
                PurchaseOption(
                    pedido_id=serial_units.name_of(one),
                    number=purchases[one][0],
                    supplier=purchases[one][1],
                    missing=_pending(lines),
                )
                for one, lines in arrived.items()
            ]
            continue
        chosen = chosen or next(iter(arrived))
        target.lines = arrived[chosen]
        out.purchase, out.waiting = purchases[chosen][0], _pending(target.lines)
    return targets


def _pending(lines: Sequence[LineUnits]) -> int:
    return sum(units.pending for units in lines)


def _purchases(db: Session, purchases: set[Purchase]) -> dict[Purchase, tuple[str, str]]:
    new = {one.id for one in purchases if isinstance(one, NewOrder)}
    rows = db.execute(
        select(PedidoCompra.id, PedidoCompra.numero, Proveedor.nombre)
        .join(Proveedor, Proveedor.id == PedidoCompra.proveedor_id)
        .where(PedidoCompra.id.in_([one for one in purchases if not isinstance(one, NewOrder)]))
    )
    orders = db.execute(
        select(SupplierOrder.id, SupplierOrder.number, TrialSupplier.name)
        .join(TrialSupplier, TrialSupplier.id == SupplierOrder.supplier_id)
        .where(SupplierOrder.id.in_(new))
    )
    return {one: (number, supplier) for one, number, supplier in rows} | {
        NewOrder(one): (number, supplier) for one, number, supplier in orders
    }


# --- Loading -----------------------------------------------------------------------------------------------------


def _load(db: Session, target: _Target, seen: dict[str, str], user: Usuario, operador_id: Optional[int]) -> None:
    """`seen`: the serials of the columns before, by the letter of theirs."""
    out, cells = target.out, target.column.cells
    here = out.column or ""
    good: list[Cell] = []
    for cell in cells:
        key = cell.serial.upper()
        if cell.code:
            out.left_out.append(LeftOut(serial=cell.serial, code=cell.code, reason=cell.reason))
        elif key in seen and seen[key] != here:
            reason = f"Está repetida: también está en la columna {seen[key]}"
            out.left_out.append(LeftOut(serial=cell.serial, code="repeated", reason=reason))
        else:
            seen.setdefault(key, here)
            good.append(cell)
    if not target.lines:
        _leave_out(out, good)
        return
    try:
        loaded = serial_units.load_lines(
            db, [units.line for units in target.lines], [cell.serial for cell in good], user, operador_id
        )
    except TooManySerials as exc:
        # Somebody may have loaded some since the count above.
        out.waiting, target.excess = exc.pending, exc.serials
        out.blocked = _too_many(exc.left_over, "trae", exc.serials, exc.pending)
        _leave_out(out, good)
        return
    target.units = loaded.units
    out.enters, out.in_gbp = len(loaded.units), len(loaded.in_gbp)
    entered = {unit.serial.upper() for unit in loaded.units}
    out.numbers = len({cell.serial for cell in good if cell.number} & entered)
    out.left_out += [
        LeftOut(serial=one.serial, code=one.code, reason=one.reason, other_product=one.other_product)
        for one in loaded.rejected
    ]


def _too_many(over: int, brings: str, serials: int, pending: int) -> str:
    many = over > 1
    return (
        f"{'Sobran' if many else 'Sobra'} {over}: {brings} {serials} series nuevas y hay {pending} unidades sin serie. No "
        f"puede haber más series que unidades. Sacá del archivo {f'las {over} que no son' if many else 'la que no es'}."
    )


def _refuse_together(db: Session, same: list[_Target]) -> None:
    """The columns of one product in one purchase count together: with more serials than units, none of them goes in."""
    if len(same) == 1 or not any(target.excess for target in same):
        return
    serials = sum(len(target.units) + target.excess for target in same)
    pending = same[0].out.waiting
    letters = [target.out.column or "" for target in same]
    brings = f"las columnas {', '.join(letters[:-1])} y {letters[-1]} traen"
    for target in same:
        out = target.out
        out.blocked, out.waiting = _too_many(serials - pending, brings, serials, pending), pending
        out.left_out = [left for left in out.left_out if left.code != "column"]
        out.left_out += [LeftOut(serial=cell.serial, code="column", reason=out.blocked) for cell in _new(target)]
        out.enters = out.numbers = out.in_gbp = 0
        for unit in target.units:  # loaded a moment ago, by this same file
            db.delete(unit)
    db.flush()


def _new(target: _Target) -> list[Cell]:
    """The cells of the column that weren't left out for a reason of their own."""
    left = Counter(one.serial for one in target.out.left_out)
    new = []
    for cell in target.column.cells:
        if left[cell.serial]:
            left[cell.serial] -= 1
        else:
            new.append(cell)
    return new


def _leave_out(out: FileColumn, cells: Sequence[Cell]) -> None:
    reason = out.blocked or ("Falta elegir el producto" if out.products else "Falta elegir la compra")
    out.left_out += [LeftOut(serial=cell.serial, code="column", reason=reason) for cell in cells]


# --- The example -------------------------------------------------------------------------------------------------


def example(multiple: bool) -> bytes:
    """Its columns are text, also the empty cells: what is pasted there keeps its zeros and its digits."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Series"
    rows = [["MD24-7F3K9012"], ["MD24-7F3K9047"], ["MD24-7F3K9051"]]
    if multiple:
        rows = [["7790000000017", "7790000000031"], [*rows[0], "RAM-0091827"], [*rows[1], "RAM-0091833"], rows[2]]
    for letter in "ABCDEFGHIJKLMNOPQRST" if multiple else "A":
        sheet.column_dimensions[letter].number_format = "@"
        sheet.column_dimensions[letter].width = 22
    for row in rows:
        sheet.append(row)
    for row in sheet.iter_rows():
        for cell in row:
            cell.number_format = "@"
    file = BytesIO()
    book.save(file)
    return file.getvalue()
