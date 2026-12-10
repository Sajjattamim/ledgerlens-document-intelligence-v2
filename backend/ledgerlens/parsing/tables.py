"""Turn tabular records into source pages without losing row/column positions."""

import codecs
import csv
import re
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from zipfile import ZipFile

from . import limits
from .limits import ParseError


@dataclass
class _TableBudget:
    rows: int = 0
    cells: int = 0
    chars: int = 0

    def count(self, row: list[str]) -> int:
        if len(row) > limits.MAX_COLUMNS or any(len(cell) > limits.MAX_CELL_CHARS for cell in row):
            raise ParseError("Row exceeds the column or cell length limit.")
        chars = sum(map(len, row)) + max(len(row) - 1, 0)
        limits.check_text(chars)
        self.rows += 1
        self.cells += len(row)
        self.chars += chars + 1
        if self.rows > limits.MAX_ROWS or self.cells > limits.MAX_CELLS or self.chars > limits.MAX_TEXT_CHARS:
            raise ParseError("Table exceeds the document row, cell or text limit.")
        return chars


def _rows_pages(
    rows: Iterable[list[str]],
    method: str,
    budget: _TableBudget,
    *,
    sheet: str | None = None,
    first_page: int = 1,
) -> Iterator[dict]:
    batch: list[list[str]] = []
    start = 1
    number = first_page
    chars = 0

    def finish_page():
        nonlocal batch, chars, number, start
        limits.check_page(number)
        label = f"Rows {start}–{start + len(batch) - 1}"
        result = {
            "number": number,
            "label": f"{sheet} · {label}" if sheet else label,
            "row_start": start,
            "method": method,
            "rows": batch,
            "text": "\n".join("\t".join(row) for row in batch),
            **({"sheet": sheet} if sheet is not None else {}),
        }
        start += len(batch)
        number += 1
        batch = []
        chars = 0
        return result

    for row in rows:
        row_chars = budget.count(row)
        if any("\x00" in cell for cell in row):
            raise ParseError("Source cells must be text, not binary data.")
        if batch and chars + 1 + row_chars > limits.MAX_PAGE_CHARS:
            yield finish_page()
        chars += row_chars + bool(batch)
        batch.append(row)
        if len(batch) == limits.ROWS_PER_PAGE:
            yield finish_page()
    if batch:
        yield finish_page()


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime) and value.time() == time.min:
        return value.date().isoformat()
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def xlsx_pages(path: Path) -> Iterator[dict]:
    from defusedxml.ElementTree import parse
    from openpyxl import DEFUSEDXML, load_workbook
    from openpyxl.xml.constants import ARC_CONTENT_TYPES, XLSX

    if not DEFUSEDXML:
        raise ParseError("Spreadsheet reader requires enabled defusedxml protection.")
    with ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > limits.MAX_ZIP_MEMBERS or sum(i.file_size for i in members) > limits.MAX_ZIP_BYTES:
            raise ParseError("Workbook exceeds ZIP member count or decompressed size limit.")
        if any(i.file_size > limits.MAX_ZIP_MEMBER_BYTES for i in members):
            raise ParseError("Workbook part exceeds decompressed size limit.")
        if any(i.flag_bits & 1 for i in members):
            raise ParseError("Encrypted workbook: provide an unencrypted copy.")
        with archive.open(ARC_CONTENT_TYPES) as manifest:
            root = parse(manifest, forbid_dtd=True).getroot()
            if root is None:
                raise ParseError("Missing XLSX content types.")
            kinds = {entry.get("ContentType", "") for entry in root}
            if XLSX not in kinds or any("macroenabled" in kind.lower() for kind in kinds):
                raise ParseError("Workbook is not a plain XLSX file.")
    with (
        path.open("rb") as file,
        closing(load_workbook(file, read_only=True, data_only=True, keep_links=False)) as book,
    ):
        if len(book.sheetnames) > limits.MAX_SHEETS:
            raise ParseError("Workbook exceeds the sheet limit.")
        number = 1
        budget = _TableBudget()
        for sheet in book.worksheets:
            # Dimensions in the XML can be stale; use the actual cells.
            sheet.reset_dimensions()
            rows = ([_cell_text(v) for v in row] for row in sheet.values)
            for page in _rows_pages(rows, "sheet", budget, sheet=sheet.title, first_page=number):
                yield page
                number += 1


def xls_pages(path: Path) -> Iterator[dict]:
    import xlrd

    def rows(sheet, datemode):
        for i in range(sheet.nrows):
            values = []
            for cell in sheet.row(i):
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    value = xlrd.xldate_as_datetime(value, datemode)
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(value, "#ERROR!")
                values.append(_cell_text(value))
            yield values

    with xlrd.open_workbook(str(path), on_demand=True, ragged_rows=True) as book:
        if book.nsheets > limits.MAX_SHEETS:
            raise ParseError("Workbook exceeds the sheet limit.")
        number = 1
        budget = _TableBudget()
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            for page in _rows_pages(
                rows(sheet, book.datemode), "sheet", budget, sheet=sheet.name, first_page=number
            ):
                yield page
                number += 1
            book.unload_sheet(index)


def _csv_encoding(path: Path) -> str:
    # Windows exports often start with a long ASCII-only prefix. Validate UTF-8
    # incrementally, rather than guessing an encoding from the header alone.
    with path.open("rb") as file:
        prefix = file.read(8)
        if prefix.startswith(
            (
                b"%PDF-",
                b"PK\x03\x04",
                b"\x89PNG",
                b"\xff\xd8\xff",
                b"II*\x00",
                b"MM\x00*",
                b"\xd0\xcf\x11\xe0",
            )
        ):
            raise ParseError("The file is not a text CSV.")
        if prefix.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
            return "utf-16"
        if prefix.startswith(codecs.BOM_UTF8):
            return "utf-8-sig"
        file.seek(0)
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            while chunk := file.read(65536):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return "cp1252"
    return "utf-8"


def _csv_records(source, delimiter):
    # Bound even rows consisting only of delimiters, and quoted multi-line rows,
    # before csv.reader materializes the list. No global csv.field_size_limit changes.
    used = 0

    def lines():
        nonlocal used
        while line := source.readline(limits.MAX_CSV_RECORD_CHARS - used + 1):
            used += len(line)
            if used > limits.MAX_CSV_RECORD_CHARS:
                raise ParseError("CSV record exceeds the text limit.")
            if re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", line):
                raise ParseError("The file is not a text CSV.")
            yield line

    for row in csv.reader(lines(), delimiter=delimiter, strict=True):
        yield row
        used = 0


def csv_pages(path: Path) -> Iterator[dict]:
    with path.open(encoding=_csv_encoding(path), newline="") as source:
        sample = source.read(4096)
        if re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]", sample):
            raise ParseError("The file is not a text CSV.")
        source.seek(0)
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
        yield from _rows_pages(_csv_records(source, delimiter), "csv", _TableBudget())
