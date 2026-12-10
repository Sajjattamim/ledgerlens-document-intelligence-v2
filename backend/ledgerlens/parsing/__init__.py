"""Local document ingest. All page and source row coordinates are one-based.

Visual pages carry native text or local English OCR. Tables carry string cell
values, not executable formulas or workbook formatting. Each logical record
counts as one row, even with embedded newlines. Workbook row numbers reset per
worksheet; page numbers do not. Treat returned text/cells as untrusted text.
"""

import csv
import struct
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from stat import S_ISREG
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException
from PIL import Image
from pypdfium2 import PdfiumError
from xlrd.biffh import XLRDError
from xlrd.compdoc import CompDocError

from . import limits
from .images import FORMATS, image_pages, image_preview
from .limits import ParseError
from .pdf import pdf_pages, pdf_preview
from .tables import csv_pages, xls_pages, xlsx_pages


@contextmanager
def _read_errors():
    try:
        yield
    except ParseError:
        raise
    except (
        PdfiumError,
        XLRDError,
        CompDocError,
        InvalidFileException,
        BadZipFile,
        Image.DecompressionBombError,
        csv.Error,
        EOFError,
        OSError,
        SyntaxError,
        TypeError,  # openpyxl signals malformed typed XML attributes this way.
        ValueError,
        KeyError,
        IndexError,
        struct.error,
        OverflowError,
    ) as exc:
        # Decoder exceptions often include filesystem paths, XML and source bytes.
        raise ParseError(
            "Cannot read this document. Check its format and whether it is damaged or encrypted."
        ) from exc


_TABLES = {"csv": csv_pages, "xlsx": xlsx_pages, "xls": xls_pages}
_SIGNATURES = {
    "pdf": (b"%PDF-",),
    "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    "xlsx": (b"PK\x03\x04",),
    "JPEG": (b"\xff\xd8\xff",),
    "PNG": (b"\x89PNG\r\n\x1a\n",),
    "TIFF": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
}


def _check_number(number):
    if type(number) is not int or number < 1:
        raise ParseError("Page number must be a positive integer.")


def _check_input(path: Path, ext: str) -> None:
    if ext not in _TABLES and ext not in FORMATS and ext != "pdf":
        raise ParseError("Unsupported document format.")
    signature = _SIGNATURES.get(FORMATS.get(ext, ext))
    size = path.stat()
    if not S_ISREG(size.st_mode) or not 0 < size.st_size <= limits.MAX_INPUT_BYTES:
        raise ParseError("Input is empty or exceeds the file size limit.")
    if signature:
        with path.open("rb") as file:
            if not file.read(8).startswith(signature):
                raise ParseError("File signature does not match its format.")


def iter_pages(path: Path, ext: str, *, start_number: int = 1) -> Generator[dict, None, None]:
    """Yield source pages without mutating the original. Close if abandoning early.

    Resume seeks to the requested PDF page/image frame without rerunning OCR;
    tables replay bounded row blocks for stable sheet-local coordinates. Past
    EOF yields nothing. See limits.py for the file and per-invocation budgets.
    """
    _check_number(start_number)
    with _read_errors():
        _check_input(path, ext)
        if ext in _TABLES:
            found = False
            for page in _TABLES[ext](path):
                found = True
                if page["number"] >= start_number:
                    yield page
            if not found:
                raise ParseError("No source rows found in the document.")
            return

        reader = pdf_pages(path, start_number) if ext == "pdf" else image_pages(path, ext, start_number)
        chars = 0
        with closing(reader):
            for page in reader:
                chars += len(page["text"])
                if chars > limits.MAX_TEXT_CHARS:
                    raise ParseError("Document exceeds the extracted text limit.")
                if not page["text"] and page["method"] == "ocr":
                    page["warnings"] = ["OCR found no readable text. Review the source preview."]
                yield page


def render_preview(path: Path, ext: str, number: int) -> bytes | None:
    """Rasterize only the requested source page. Tables use stored rows instead."""
    _check_number(number)
    with _read_errors():
        _check_input(path, ext)
        limits.check_page(number)
        if ext == "pdf":
            return pdf_preview(path, number)
        if ext in FORMATS:
            return image_preview(path, ext, number)
        if ext in _TABLES:
            return None  # The stored UTF-8 page text/rows are the preview.
        raise ParseError("Unsupported document format.")
