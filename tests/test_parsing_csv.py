from itertools import chain
from pathlib import Path

import pytest


@pytest.mark.parametrize(("encoding", "sep"), [("cp1252", ";"), ("utf-16", "\t"), ("utf-8", "|")])
def test_csv_dialects_encodings_and_stable_chunk_coordinates(tmp_path, encoding, sep):
    from ledgerlens.parsing import iter_pages

    path = tmp_path / "export.csv"
    records = [["Line", "Total"]] + [[f"Café {i}", f"£{i}.00"] for i in range(250)]
    path.write_bytes(("\r\n".join(sep.join(row) for row in records)).encode(encoding))
    pages = list(iter_pages(path, "csv"))
    assert len(pages) > 1
    offset = 1
    for number, page in enumerate(pages, 1):
        assert page["number"] == number and page["row_start"] == offset
        offset += len(page["rows"])
    assert list(chain.from_iterable(page["rows"] for page in pages)) == records
    assert list(iter_pages(path, "csv", start_number=2)) == pages[1:]
    assert list(iter_pages(path, "csv", start_number=len(pages) + 1)) == []


def test_csv_preserves_quoted_records_empty_cells_and_source_rows(tmp_path: Path):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / "usage.csv"
    path.write_bytes(
        'Month,Subscriber,Charge\r\nMay,"Rivera, A.",001.20\r\nJune,"one\ntwo",\r\n'.encode("utf-8-sig")
    )
    pages = list(iter_pages(path, "csv"))
    assert len(pages) == 1
    page = pages[0]
    assert (page["number"], page["row_start"], page["method"]) == (1, 1, "csv")
    assert page["label"] and page["rows"] == [
        ["Month", "Subscriber", "Charge"],
        ["May", "Rivera, A.", "001.20"],
        ["June", "one\ntwo", ""],
    ]
    assert "001.20" in page["text"] and "Rivera, A." in page["text"]
    assert render_preview(path, "csv", 1) is None


def test_full_row_chunk_can_be_checkpointed_before_a_later_malformed_record(tmp_path, monkeypatch):
    from ledgerlens.parsing import ParseError, iter_pages, limits

    path = tmp_path / "charges.csv"
    path.write_text('Month,Charge\nMay,4.75\n"incomplete', encoding="utf-8")
    monkeypatch.setattr(limits, "ROWS_PER_PAGE", 2)
    pages = iter_pages(path, "csv")
    assert next(pages)["rows"] == [["Month", "Charge"], ["May", "4.75"]]
    with pytest.raises(ParseError):
        next(pages)
