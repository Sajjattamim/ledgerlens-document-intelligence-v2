"""Read page images without serving the original upload or its metadata."""

from collections.abc import Generator
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from . import limits
from .limits import ParseError
from .ocr import recognize

FORMATS = {"jpeg": "JPEG", "jpg": "JPEG", "png": "PNG", "tif": "TIFF", "tiff": "TIFF"}


def _upright(frame: Image.Image, edge: int) -> Image.Image:
    limits.check_pixels(*frame.size)  # Before load, transpose, copy, or convert.
    with closing(ImageOps.exif_transpose(frame)) as upright:
        upright.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        if upright.has_transparency_data:
            result = Image.new("RGB", upright.size, "white")
            with closing(upright.convert("RGBA")) as rgba, closing(rgba.getchannel("A")) as alpha:
                result.paste(rgba, mask=alpha)
        else:
            result = upright.convert("RGB")
    result.info.clear()  # Do not copy EXIF, GPS, profiles, comments, or XMP into a preview.
    return result


@contextmanager
def _source(path: Path, ext: str):
    with closing(Image.open(path, formats=[FORMATS[ext]])) as source:
        # Sequential formats like APNG may *decode* the previous frame on seek.
        limits.check_pixels(*source.size)
        yield source


def image_pages(path: Path, ext: str, start_number: int) -> Generator[dict, None, None]:
    with _source(path, ext) as source:
        number = start_number
        while True:
            try:
                source.seek(min(number - 1, limits.MAX_PAGES))
            except EOFError:
                return
            limits.check_page(number)
            with closing(_upright(source, limits.OCR_EDGE)) as image:
                text = recognize(image)
            yield {"number": number, "label": f"Page {number}", "method": "ocr", "text": text}
            number += 1


def image_preview(path: Path, ext: str, number: int) -> bytes:
    with _source(path, ext) as source:
        try:
            source.seek(number - 1)
        except EOFError as exc:
            raise ParseError("Page number is outside this document.") from exc
        with closing(_upright(source, limits.PREVIEW_EDGE)) as image, BytesIO() as buf:
            image.save(buf, format="PNG")
            return buf.getvalue()
