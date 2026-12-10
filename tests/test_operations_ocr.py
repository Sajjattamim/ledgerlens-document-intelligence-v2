import subprocess

import pytest
from ledgerlens.parsing import ParseError, ocr
from PIL import Image


def test_ocr_uses_all_requested_installed_packs_and_preserves_unicode(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLENS_OCR_LANGUAGES", "eng+ben+spa")
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path))
    original = "মোট ১২৩.৫০ · número de factura"
    commands = []

    def tesseract(argv, **kw):
        commands.append(argv)
        assert kw["env"]["TESSDATA_PREFIX"] == str(tmp_path)
        if "--list-langs" in argv:
            return subprocess.CompletedProcess(
                argv, 0, b"List of available languages (4):\neng\nben\nspa\nosd\n"
            )
        assert argv[argv.index("-l") + 1] == "eng+ben+spa"
        assert kw["input"].startswith(b"\x89PNG") and kw["timeout"] > 0
        return subprocess.CompletedProcess(argv, 0, (original + "\n").encode())

    monkeypatch.setattr(ocr.subprocess, "run", tesseract)
    with Image.new("L", (10, 10)) as image:
        assert ocr.recognize(image) == original
    assert len(commands) == 2


@pytest.mark.parametrize(
    "value", ["", "eng+", "-eng", "eng/ben", "eng+eng", "eng+ben+spa+fra+ita", "eng;who", "osd"]
)
def test_invalid_pack_configuration_never_calls_recognizer(monkeypatch, value):
    monkeypatch.setenv("LEDGERLENS_OCR_LANGUAGES", value)
    monkeypatch.setattr(
        ocr.subprocess, "run", lambda *a, **kw: pytest.fail("invalid OCR configuration reached Tesseract")
    )
    with Image.new("L", (10, 10)) as image, pytest.raises(ParseError, match="language"):
        ocr.recognize(image)


def test_tesseract_cannot_silently_fall_back_to_english(monkeypatch, tmp_path):
    monkeypatch.setenv("TESSDATA_PREFIX", str(tmp_path))
    monkeypatch.setenv("LEDGERLENS_OCR_LANGUAGES", "eng+ben")

    def inventory(argv, **kw):
        assert "--list-langs" in argv
        return subprocess.CompletedProcess(argv, 0, b"List of available languages (1):\neng\n")

    monkeypatch.setattr(ocr.subprocess, "run", inventory)
    with Image.new("L", (10, 10)) as image, pytest.raises(ParseError, match="ben"):
        ocr.recognize(image)


def test_short_printed_label_retries_empty_segmentation_with_same_pack(monkeypatch):
    monkeypatch.setenv("LEDGERLENS_OCR_LANGUAGES", "ben")
    calls = []

    def run(argv, **kwargs):
        if "--list-langs" in argv:
            return subprocess.CompletedProcess(argv, 0, b"ben\n", b"")
        calls.append((argv, kwargs['timeout']))
        assert argv[argv.index('-l') + 1] == 'ben'
        result = "মোট টাকা".encode() if "--psm" in argv and argv[argv.index('--psm') + 1] == '6' else b''
        return subprocess.CompletedProcess(argv, 0, result, b'')

    monkeypatch.setattr(ocr.subprocess, 'run', run)
    with Image.new('L', (120, 24), 'white') as image:
        image.paste(0, (15, 3, 70, 18))
        assert ocr.recognize(image) == 'মোট টাকা'
    assert len(calls) == 2 and 0 < calls[1][1] <= calls[0][1] <= ocr.limits.OCR_TIMEOUT


def test_flat_blank_image_does_not_get_a_second_ocr_pass(monkeypatch):
    calls = []
    monkeypatch.setenv('LEDGERLENS_OCR_LANGUAGES', 'eng')

    def run(argv, **kwargs):
        if '--list-langs' in argv:
            return subprocess.CompletedProcess(argv, 0, b'eng\n', b'')
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, b'', b'')

    monkeypatch.setattr(ocr.subprocess, 'run', run)
    with Image.new('L', (100, 40), 'white') as image:
        assert ocr.recognize(image) == ''
    assert len(calls) <= 1
