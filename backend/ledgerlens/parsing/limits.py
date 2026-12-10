"""Hard parser budgets. Reject excess source data; never silently truncate a bill."""

MAX_INPUT_BYTES = 32 * 1024**2
MAX_PAGES = 2_000
MAX_PAGE_OBJECTS = 40_000
MAX_FORM_DEPTH = 15
MAX_IMAGE_PIXELS = 24_000_000  # Each source frame or embedded PDF image before decode.
PREVIEW_EDGE = 1_600
OCR_EDGE = 3_200
OCR_TIMEOUT = 30  # Recognition passes for one source page share this wall-clock budget.
MAX_PAGE_CHARS = 65_536
MAX_TEXT_CHARS = 8_000_000

ROWS_PER_PAGE = 100
MAX_ROWS = 100_000
MAX_CELLS = 1_000_000
MAX_COLUMNS = 256
MAX_CELL_CHARS = 32_767
MAX_CSV_RECORD_CHARS = 131_072
MAX_SHEETS = 128
MAX_ZIP_MEMBERS = 1_024
MAX_ZIP_MEMBER_BYTES = 32 * 1024**2
MAX_ZIP_BYTES = 64 * 1024**2


class ParseError(ValueError):
    """The document is unsupported, unreadable, or over a processing limit."""


def check_pixels(width: int, height: int) -> None:
    if min(width, height) <= 0 or width * height > MAX_IMAGE_PIXELS:
        raise ParseError("Image exceeds the source pixel limit.")


def check_page(number: int) -> None:
    if number > MAX_PAGES:
        raise ParseError("Document exceeds the page limit.")


def check_text(length: int) -> None:
    if length > MAX_PAGE_CHARS:
        raise ParseError("Source page exceeds the text limit.")
