"""PDFium is process-wide, not thread-safe. Never hold its lock across a yield."""

import math
import threading
from collections.abc import Generator
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium

from . import limits
from .limits import ParseError
from .ocr import recognize

_PDF_LOCK = threading.Lock()


@contextmanager
def _document(path):
    with _PDF_LOCK:
        try:
            doc = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            if exc.err_code in (pdfium.raw.FPDF_ERR_PASSWORD, pdfium.raw.FPDF_ERR_SECURITY):
                raise ParseError("Encrypted PDF: provide an unencrypted copy.") from exc
            raise
    try:
        with _PDF_LOCK:
            # ISO 32000 permission bit 5. Some public bills use an owner password
            # to prevent editing while explicitly permitting text extraction.
            if not pdfium.raw.FPDF_GetDocPermissions(doc) & 0x10:
                raise ParseError("Encrypted PDF does not permit copying.")
            limits.check_page(len(doc))
        yield doc
    finally:
        with _PDF_LOCK:
            doc.close()


def _image_bounds(page):
    """Inspect page resources without decoding image streams or allocating a bitmap."""
    images = []
    for count, obj in enumerate(page.get_objects(max_depth=limits.MAX_FORM_DEPTH + 1), 1):
        if count > limits.MAX_PAGE_OBJECTS:
            raise ParseError("PDF page exceeds the object count limit.")
        if obj.type == pdfium.raw.FPDF_PAGEOBJ_FORM and obj.level >= limits.MAX_FORM_DEPTH:
            raise ParseError("PDF page exceeds the form nesting limit.")
        if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            limits.check_pixels(*obj.get_px_size())
            bounds = obj.get_bounds()
            form = obj.container  # Form XObjects have their own coordinate systems.
            while form is not None:
                bounds = form.get_matrix().on_rect(*bounds)
                form = form.container
            images.append(bounds)
    return images


def _render(page, edge, scale, *, gray=False):
    width, height = page.get_size()
    if not all(math.isfinite(v) and v > 0 for v in (width, height)):
        raise ParseError("Invalid PDF page dimensions.")
    # Clamp before calling the native renderer, not after a full-size allocation.
    # PDFium rounds dimensions up. Stay one float step under the cap so the
    # multiplication cannot round from, e.g., 1600 to 1600.0000000000002.
    scale = min(scale, math.nextafter(edge / max(width, height), 0.0))
    with (
        closing(page.render(scale=scale, grayscale=gray, limit_image_cache=True)) as bm,
        closing(bm.to_pil()) as image,
    ):
        return image.copy()  # Detach from the native PDFium bitmap.


def _ocr_mode(page, textpage, text: str, images) -> str | None:
    if not any(c.isalnum() for c in text):
        return "replace"
    # Subset fonts can look correct on paper but map to controls/private glyphs.
    broken = sum(
        (ord(c) < 32 and c not in "\t\r\n") or c == "\ufffd" or "\ue000" <= c <= "\uf8ff" for c in text
    )
    if broken >= max(1, len(text) * 0.015):
        return "replace"
    # A page-sized scan with a selectable header/footer is not a digital page.
    width, height = page.get_size()
    for lft, bot, right, top in images:
        if (right - lft) * (top - bot) >= width * height * 0.35 and len(
            textpage.get_text_bounded(lft, bot, right, top).strip()
        ) < 48:
            return "supplement"
    return None


def _supplement(native: str, ocr: str) -> str:
    # Keep exact native strings on hybrid pages. Do not double-count OCR lines
    # matching those native lines, or discard repeated lines within the scan.
    def key(line):
        return " ".join(line.casefold().split())

    known = {key(line) for line in native.splitlines()}
    extra = [line for line in ocr.splitlines() if line.strip() and key(line) not in known]
    return "\n".join([native, *extra])


def pdf_pages(path: Path, start_number: int) -> Generator[dict, None, None]:
    with _document(path) as doc:
        with _PDF_LOCK:
            count = len(doc)
        for number in range(start_number, count + 1):
            with _PDF_LOCK, closing(doc[number - 1]) as page:
                images = _image_bounds(page)
                with closing(page.get_textpage()) as textpage:
                    limits.check_text(textpage.count_chars())
                    text = textpage.get_text_bounded().replace("\r\n", "\n").strip()
                    limits.check_text(len(text))
                    ocr_mode = _ocr_mode(page, textpage, text, images)
                scan = _render(page, limits.OCR_EDGE, 3, gray=True) if ocr_mode else None
            method = "native"
            if scan is not None:
                with closing(scan):
                    recognized = recognize(scan)
                text = _supplement(text, recognized) if ocr_mode == "supplement" else recognized
                limits.check_text(len(text))
                method = "ocr"
            yield {"number": number, "label": f"Page {number}", "text": text, "method": method}


def pdf_preview(path: Path, number: int) -> bytes:
    with _document(path) as doc, _PDF_LOCK:
        if number > len(doc):
            raise ParseError("Page number is outside this document.")
        with closing(doc[number - 1]) as page:
            _image_bounds(page)  # Check all embedded images before rasterization.
            preview = _render(page, limits.PREVIEW_EDGE, 2)
    with closing(preview), BytesIO() as buf:
        preview.save(buf, format="PNG")
        return buf.getvalue()
