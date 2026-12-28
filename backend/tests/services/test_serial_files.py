"""What `serial_files` reads in a TXT and in an Excel, before looking at any product."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook, load_workbook

from app.services import serial_files
from app.services.serial_files import read
from app.services.serial_units import SerialsRefused


def xlsx(*rows: list) -> bytes:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    file = BytesIO()
    book.save(file)
    return file.getvalue()


def _serials(name: str, content: bytes) -> list[str]:
    (column,) = read(name, content, multiple=False)
    return [cell.serial for cell in column.cells]


@pytest.mark.parametrize(
    "content",
    [
        b"SN-1\r\n\r\n  SN-2 \nSN-\xc3\x91\r",
        b"\xef\xbb\xbfSN-1\nSN-2\nSN-\xc3\x91",
        "SN-1\nSN-2\nSN-Ñ".encode("utf-16"),
        "SN-1\nSN-2\nSN-Ñ".encode("latin-1"),
    ],
)
def test_a_txt_is_a_serial_per_line_however_it_was_saved(content: bytes) -> None:
    assert _serials("Series.TXT", content) == ["SN-1", "SN-2", "SN-Ñ"]


def test_a_txt_is_not_cut_at_the_characters_nobody_sees() -> None:
    assert _serials("a.txt", b"SN\x1d1\nSN\x0b2") == ["SN\x1d1", "SN\x0b2"]


def test_what_excel_did_to_the_numbers() -> None:
    content = xlsx(
        ["007"], [123456789012345], [12.0], [1234567890123456], ["1,23457E+17"], [1.5], [datetime(2026, 1, 2)]
    )
    (column,) = read("a.xlsx", content, multiple=False)
    assert [(cell.serial, cell.number, cell.code) for cell in column.cells] == [
        ("007", False, None),
        ("123456789012345", True, None),
        ("12", True, None),
        ("1,23457E+15", False, "digits"),
        ("1,23457E+17", False, "digits"),
        ("1.5", False, "cell"),
        ("2026-01-02 00:00:00", False, "cell"),
    ]


@pytest.mark.parametrize("title", ["Serie", "N° de serie", "NÚMERO DE SERIE", "S/N"])
def test_the_title_of_the_column_is_not_a_serial(title: str) -> None:
    (column,) = read("a.xlsx", xlsx([title], ["SN-1"]), multiple=False)
    assert [cell.code for cell in column.cells] == ["title", None]


@pytest.mark.parametrize(
    ("content", "multiple"),
    [
        (xlsx(["Nro", "Serie"], [1, "SN-1"], [2, "SN-2"]), False),
        (xlsx([None, "SN-1"], [None, "SN-2"]), False),
        (xlsx(["Nro"], [1], [2], [3]), False),
        (xlsx(["1"], ["2"]), False),
        (xlsx(["779-A", "779-B"], [1, "SN-1"], [2, "SN-2"]), True),
    ],
)
def test_a_column_that_only_numbers_the_rows_is_never_loaded(content: bytes, multiple: bool) -> None:
    with pytest.raises(SerialsRefused, match="más de una columna|número de fila"):
        read("a.xlsx", content, multiple)


def test_a_txt_that_only_numbers_its_rows_is_refused() -> None:
    with pytest.raises(SerialsRefused, match="número de fila"):
        read("a.txt", b"1\n2\n3", multiple=False)
    assert _serials("a.txt", b"1") == ["1"]  # one alone can be a serial


def test_a_column_per_product_with_its_ean_on_top() -> None:
    columns = read("a.xlsx", xlsx([7790000000017, None, "779-B", None], ["A", None, None, "D"], ["B"]), multiple=True)
    assert [(c.letter, c.ean, [cell.serial for cell in c.cells]) for c in columns] == [
        ("A", "7790000000017", ["A", "B"]),
        ("C", "779-B", []),
        ("D", "", ["D"]),
    ]


def _with_part(name: str, content: bytes) -> bytes:
    """A good Excel with one of the files it has inside changed."""
    out = BytesIO()
    with ZipFile(BytesIO(xlsx(["SN-1"]))) as good, ZipFile(out, "w", ZIP_DEFLATED) as changed:
        for part in good.namelist():
            changed.writestr(part, content if part == name else good.read(part))
        if name not in good.namelist():
            changed.writestr(name, content)
    return out.getvalue()


@pytest.mark.parametrize(
    ("name", "content", "multiple", "message"),
    [
        ("a.pdf", b"x", False, "tiene que ser .txt o .xlsx"),
        ("a.txt", b"x", True, "va en un Excel"),
        ("a.xlsx", b"not a zip", False, "No se pudo leer el Excel"),
        ("a.xlsx", _with_part("xl/workbook.xml", b"<broken"), False, "No se pudo leer el Excel"),
        ("a.xlsx", _with_part("xl/sharedStrings.xml", b" " * (51 * 1024 * 1024)), False, "demasiado grande"),
        ("a.txt", b"\n \n", False, "no tiene ninguna serie"),
        ("a.txt", b"x\n" * 5001, False, "más de 5000 renglones"),
        ("a.txt", b"x" * (5 * 1024 * 1024 + 1), False, "más de 5 MB"),
        ("a.xlsx", xlsx(["x"] * 101), True, "más de 100 columnas"),
        ("a.xlsx", xlsx(*[["x"]] * 5002), False, "más de 5000 filas"),
    ],
)
def test_a_file_that_is_not_it_says_why(name: str, content: bytes, multiple: bool, message: str) -> None:
    with pytest.raises(SerialsRefused, match=message):
        read(name, content, multiple)


@pytest.mark.parametrize("multiple", [False, True])
def test_the_example_is_all_text_and_can_be_read(multiple: bool) -> None:
    content = serial_files.example(multiple)
    sheet = load_workbook(BytesIO(content)).active
    assert {cell.number_format for row in sheet.iter_rows() for cell in row} == {"@"}
    assert sheet.column_dimensions["A"].number_format == "@"
    assert [len(column.cells) for column in read("a.xlsx", content, multiple)] == ([3, 2] if multiple else [3])
