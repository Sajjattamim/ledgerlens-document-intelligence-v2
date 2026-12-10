from datetime import datetime

import pytest


@pytest.mark.parametrize("ext", ["xlsx", "xls"])
def test_multisheet_workbook_preserves_sheet_local_rows_and_global_page_numbers(tmp_path, ext):
    from ledgerlens.parsing import iter_pages, render_preview

    path = tmp_path / f"charges.{ext}"
    if ext == "xlsx":
        from openpyxl import Workbook

        book = Workbook()
        first = book.active
        first.title = "Summary"
        first.append(["Month", None, "Total"])
        first.append([datetime(2025, 2, 1), None, 12.5])
        detail = book.create_sheet("Detail")
        for i in range(240):
            detail.append([str(i), "Metered call"])
        book.save(path)
        book.close()
    else:
        import xlwt

        book = xlwt.Workbook()
        first = book.add_sheet("Summary")
        first.write(0, 0, "Month")
        first.write(0, 2, "Total")
        first.write(1, 0, datetime(2025, 2, 1), xlwt.easyxf(num_format_str="YYYY-MM-DD"))
        first.write(1, 2, 12.5)
        detail = book.add_sheet("Detail")
        for i in range(240):
            detail.write(i, 0, str(i))
            detail.write(i, 1, "Metered call")
        book.save(str(path))

    summary, *detail = list(iter_pages(path, ext))
    assert summary["number"] == summary["row_start"] == 1
    assert summary["sheet"] == "Summary" and summary["method"] == "sheet"
    assert "Summary" in summary["label"] and "12.5" in summary["text"]
    assert summary["rows"][0] == ["Month", "", "Total"]
    assert summary["rows"][1][0] == "2025-02-01"
    assert summary["rows"][1][1:] == ["", "12.5"]
    assert len(detail) > 1
    offset = 1
    for number, page in enumerate(detail, 2):
        assert (page["number"], page["sheet"], page["row_start"]) == (number, "Detail", offset)
        assert page["rows"][0] == [str(offset - 1), "Metered call"]
        offset += len(page["rows"])
    assert offset == 241
    assert render_preview(path, ext, detail[-1]["number"]) is None
