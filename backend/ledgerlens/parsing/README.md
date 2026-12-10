# Document parser

`iter_pages(path, ext, *, start_number=1)` reads an immutable local file. Supply a lowercase extension without the dot. A result is a dictionary with `number`, `label`, `method`, and `text`. Page numbers start at 1 and do not restart at sheet boundaries. Consume the generator or explicitly close it when stopping early. A `ParseError` can follow already-yielded pages; only exhaustion means the document finished.

- **PDF:** prefer selectable text. For unreadable font mappings or missing text, OCR the rendered page. For a large image with little overlapping text, retain readable native lines and supplement them with OCR. This is a heuristic, not region-perfect layout recognition. Password-required and copy-restricted PDFs are rejected; a publicly readable PDF that permits copying need not allow editing.
- **Images:** OCR upright JPEG/PNG and TIFF frames independently; flatten transparency onto white. Blank OCR output carries a review warning, not invented text. OCR uses local Tesseract with English language data; there is no remote fallback.
- **Tables:** stream logical CSV records or worksheet rows. `rows` contains strings; `row_start` is the first one-based record or sheet row; `sheet` names the worksheet. XLSX uses read-only, cached values, no external workbook links, and does not recalculate formulas. XLS loads one legacy OLE worksheet at a time. CSV accepts UTF-8 (with/without BOM), BOM-marked UTF-16, or Windows-1252; delimiter detection is limited to comma, semicolon, tab, or pipe.
- **Resume:** PDF pages and image frames before `start_number` are not OCR'd. Tables reread their bounded records to reconstruct identical chunk boundaries. Resuming past EOF returns no pages.
- **Previews:** `render_preview(path, ext, number)` returns PNG bytes for the selected PDF page/image frame without OCR. Tables return `None`: show the persisted rows/text as text, not HTML. Neither API emits original upload bytes.

## Limits

`limits.py` is the source of truth. Inputs: 32 MiB; 2,000 physical pages/frames or table blocks; 24 million pixels per source frame/embedded PDF image. The preview long edge is at most 1,600 px; OCR long edge 3,200 px, timeout 30 seconds per page. PDF inspection also bounds object count and form nesting. Extracted text: 65,536 characters per page, 8 million per visual invocation or entire table. Resumed visual invocations do not recount previously persisted text.

Tables: at most 100 rows per block, 100,000 rows and 1 million cells across the document, 256 columns per row, 32,767 characters per cell, and 131,072 characters per CSV record including delimiters and newlines. Workbooks: 128 sheets. XLSX ZIP: 1,024 members, 32 MiB expanded per member, 64 MiB expanded total. Native decoders are not an OS sandbox; these limits are not an end-to-end request deadline.

## Verification

From the implementation root, with the backend dev dependencies and English Tesseract installed:

```
PYTHONPATH=backend .venv/bin/python -m pytest -q tests/test_parsing*.py
```

Tests generate actual PDF, JPEG/PNG, TIFF, XLS, XLSX, and CSV inputs. They require no downloads or credentials.
