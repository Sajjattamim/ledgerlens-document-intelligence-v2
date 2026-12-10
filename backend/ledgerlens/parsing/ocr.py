"""Run local OCR with operator-selected language packs, never upload-supplied options."""

import os
import re
import subprocess
import time
from contextlib import closing
from io import BytesIO

from PIL import Image, ImageOps

from . import limits
from .limits import ParseError


def _languages(env):
    # Bound both syntax and work. No configs, script paths, excluded models or shell expansion.
    value = env.get("LEDGERLENS_OCR_LANGUAGES", "eng")
    packs = value.split("+")
    if (
        not 1 <= len(packs) <= 4
        or len(set(packs)) != len(packs)
        or any(not re.fullmatch(r"[a-z]{3}(?:_[a-z]{2,8})?", p) or p in {"osd", "equ"} for p in packs)
    ):
        raise ParseError(
            "Invalid OCR language selection. Use one to four distinct Tesseract language codes joined by '+'."
        )
    inventory = subprocess.run(
        ["tesseract", "--list-langs"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        timeout=5,
        check=True,
    )
    available = set(inventory.stdout.decode("utf-8", errors="replace").splitlines())
    if missing := [p for p in packs if p not in available]:
        raise ParseError(
            f"Missing OCR language data: {', '.join(missing)}. Install the requested packs on the worker."
        )
    return value


def recognize(image: Image.Image) -> str:
    with closing(image.convert("L")) as gray, closing(ImageOps.autocontrast(gray)) as ink, BytesIO() as buf:
        ink.save(buf, format="PNG")
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        try:
            deadline = time.monotonic() + limits.OCR_TIMEOUT
            cmd = ["tesseract", "stdin", "stdout", "-l", _languages(env), "--dpi", "216"]
            data = buf.getvalue()
            for mode in ((), ("--psm", "6")):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ParseError("OCR timed out on a source page.")
                run = subprocess.run(
                    [*cmd, *mode], input=data, capture_output=True, env=env, timeout=remaining, check=True
                )
                # Tesseract may exit successfully if only some of the requested packs loaded.
                if b"Failed loading language" in (run.stderr or b""):
                    raise ParseError(
                        "OCR could not load all selected language packs. Check the worker's traineddata files."
                    )
                text = run.stdout.decode("utf-8").strip()
                if text or mode:
                    break
                # Automatic layout can miss a cropped label. Retry non-uniform images as one text block.
                low, high = ink.getextrema()
                if low == high:
                    break
        except FileNotFoundError as exc:
            raise ParseError(
                "OCR unavailable: install Tesseract and the selected language packs on the worker."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ParseError("OCR timed out on a source page.") from exc
        except subprocess.CalledProcessError as exc:
            raise ParseError("OCR failed. Check the selected language data and scan quality.") from exc
    limits.check_text(len(text))
    return text
