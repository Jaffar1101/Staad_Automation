import sys
from pathlib import Path

import pytest
from docx import Document
from openpyxl import load_workbook
from PIL import Image
from pypdf import PdfReader

from staad_report import demo
from staad_report.batch import READY, REVIEW, apply_typed, create_workbook, run_batch
from staad_report.checks import base_plate_statement, run_checks
from staad_report.docx_fill import fill, template_needs
from staad_report.model import Bar, BasePlate, Footing, Pedestal
from staad_report.pdf_out import WordPdf, insert_annexures
from staad_report.std_reader import StaadModel


def good():
    f = Footing("F1", 4600, 2200, 550, {"bot_x": Bar(12, 150)}, {"bot_x": 720}, pedestals=["PD1"])
    p = Pedestal("PD1", 800, 700, 1800, 10, 20, 20, 10, 200, ["F1"])
    b = BasePlate("BP1", 450, 550, 25, 10, 6, 30, "TYPE 5", "PD1")
    return StaadModel(supports=dict.fromkeys(range(10), "FIXED")), [f], [p], [b]


def test_checks_pass_on_matching_data():
    assert run_checks(*good()) == []
    assert round(good()[2][0].steel_percent, 2) == 1.12
    assert base_plate_statement(good()[3]).startswith("Base plates: 10 in total. BP1: 10 nos, 450 X 550 X 25 mm, 6 x M30 bolts each (60 bolts)")


@pytest.mark.parametrize("change,expect", [
    (lambda s, f, p, b: s.supports.popitem(), "9 supports"),
    (lambda s, f, p, b: setattr(b[0], "count", 8), "8 base plates"),
    (lambda s, f, p, b: b.clear(), "No base plates"),
    (lambda s, f, p, b: setattr(b[0], "length", 900), "larger than pedestal"),
    (lambda s, f, p, b: setattr(b[0], "pedestal", "PD9"), "PD9"),
    (lambda s, f, p, b: f[0].required.update(bot_x=1800), "less than the 1800 required"),
    (lambda s, f, p, b: setattr(p[0], "bar_count", 8), "main steel is 0.45%"),
])
def test_each_mismatch_is_found(change, expect):
    data = good()
    change(*data)
    assert any(expect in f.message and f.review for f in run_checks(*data))


def test_typed_values_win_and_are_listed():
    _, f, p, b = good()
    rows = [dict(item=i, field=k, value=v) for i, k, v in [
        ("F1", "bot_x", "Y16@125"), ("f1", "req_top_x", "720"), ("PD1", "bars", "24-Y20"), ("BP2", "size", "300x300x20"),
        ("BP2", "count", "4"), ("F1", "colour", "red"), ("F1", "x", "wide"), ("", "x", "1")]]
    notes = apply_typed(rows, f, p, b)
    assert f[0].bars["bot_x"] == Bar(16, 125) and f[0].required["top_x"] == 720 and p[0].bar_count == 24
    assert b[1].size == "300 X 300" and b[1].count == 4
    assert "the files say Y12@150mmC/C" in notes[0].message
    assert [n.review for n in notes] == [False] * 5 + [True] * 3


def test_fill(tmp_path):
    d = Document()
    p = d.add_paragraph("No: ")
    for bit in ("{{do", "c_", "no}} end"):  # Word often splits text like this
        p.add_run(bit)
    d.add_paragraph("{{nothing}}")
    d.sections[0].header.paragraphs[0].text = "H {{doc_no}}"
    t = d.add_table(3, 2)
    for cell, text in zip([c for r in t.rows for c in r.cells], ["Tag", "X", "{{footings.tag}}", "{{footings.x}}", "{{footings.tag}}b", "z"]):
        cell.text = text
    d.add_paragraph("{{annexure:A}}"), d.add_paragraph("{{annexure:B}}")
    Image.new("RGB", (40, 20), "red").save(tmp_path / "a.png")
    Image.new("RGB", (40, 40), "blue").save(tmp_path / "b.png")
    d.add_picture(str(tmp_path / "a.png"))
    d.inline_shapes[0]._inline.docPr.set("descr", "{{image:location}}")
    d.save(tmp_path / "t.docx")
    assert template_needs(tmp_path / "t.docx") == ({"A", "B"}, {"location"})
    missing = fill(tmp_path / "t.docx", tmp_path / "o.docx", {"doc_no": "N-1"},
                   {"footings": [dict(tag="F1", x="4"), dict(tag="F2", x=None)]}, {"A": 2}, {"location": tmp_path / "b.png"})
    o = Document(tmp_path / "o.docx")
    text = [p.text for p in o.paragraphs]
    assert text[:4] == ["No: N-1 end", "TO CONFIRM", "Annexure A, page 1 of 2: see the PDF", "Annexure A, page 2 of 2: see the PDF"]
    assert o.sections[0].header.paragraphs[0].text == "H N-1"
    assert [[c.text for c in r.cells] for r in o.tables[0].rows] == [["Tag", "X"], ["F1", "4"], ["F1b", "z"], ["F2", "TO CONFIRM"], ["F2b", "z"]]
    assert sorted(missing) == [("", "", "nothing"), ("footings", "F2", "x")]
    shape = o.inline_shapes[0]
    assert abs(shape.width - shape.height) < 2
    assert not any("{{" in t for t in text)


class FakeWord:
    """Stands in for Word: prints the document's annexure lines one per page."""
    def export(self, docx, pdf):
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(str(pdf))
        for line in ["Report"] + [p.text for p in Document(docx).paragraphs if "see the PDF" in p.text]:
            c.drawString(50, 700, line)
            c.showPage()
        c.save()


def test_batch_separates_good_bad_and_broken(tmp_path):
    work, template = tmp_path / "w", tmp_path / "t.docx"
    demo.make_demo(work, template, ["A", "B", "C"])
    (work / "C" / "foundation.sfa").write_bytes(b"not a database" * 100)
    (work / "Forgotten").mkdir()
    book = load_workbook(work / "reports.xlsx")
    for name in ("Nowhere", "Twice", "Twice", "..\\outside"):
        book["Reports"].append([name])
    book.save(work / "reports.xlsx")
    out, results = run_batch(work, template, FakeWord(), log=lambda *_: None)
    status = [r.status for r in results]
    assert status == [READY, REVIEW, REVIEW, "Not made", "Not made", "Not made", "Not made"]
    assert [f.message for f in results[0].findings if f.review] == []
    text = " | ".join(f.message for f in results[1].findings)
    for expect in ("8 supports", "5 labels are drawn", "Annexure D is missing", "less than the 1500 required"):
        assert expect in text
    assert any("foundation.sfa could not be read" in f.message for f in results[2].findings)
    assert "does not exist" in results[3].findings[0].message and "more than once" in results[4].findings[0].message
    assert "plain folder name" in results[6].findings[0].message
    pages = PdfReader(out / READY / "DEMO-CAL-0001.pdf").pages
    assert len(pages) == 7 and round(pages[1].mediabox.width) == 1191  # A3 sheet kept at full size
    summary = load_workbook(out / "summary.xlsx")
    assert summary["Summary"]["E2"].value.startswith("Base plates: 6 in total. BP1: 6 nos, 400 X 350 X 20 mm")
    assert any(r[0] == "Forgotten" for r in summary["Findings"].iter_rows(values_only=True))


def test_duplicate_document_numbers_are_refused(tmp_path):
    for n in "AB":
        (tmp_path / n).mkdir()
    create_workbook(tmp_path / "reports.xlsx", [dict(folder="A", doc_no="X"), dict(folder="B", doc_no="x")])
    demo.make_template(tmp_path / "t.docx")
    _, results = run_batch(tmp_path, tmp_path / "t.docx", FakeWord(), log=lambda *_: None)
    assert all("more than one report" in r.findings[0].message for r in results)


def test_missing_annexure_page_is_an_error(tmp_path):
    demo.make_annexure(tmp_path / "a.pdf", "x", 2)
    demo.make_annexure(tmp_path / "main.pdf", "Annexure A, page 1 of 2: see the PDF")
    with pytest.raises(RuntimeError, match="1 annexure pages"):
        insert_annexures(tmp_path / "main.pdf", {"A": tmp_path / "a.pdf"})


@pytest.mark.skipif(sys.platform != "win32", reason="needs Word")
def test_real_word(tmp_path):
    pytest.importorskip("win32com.client")
    work, template = tmp_path / "w", tmp_path / "t.docx"
    demo.make_demo(work, template, ["A"])
    with WordPdf() as word:
        out, results = run_batch(work, template, word, log=lambda *_: None)
    assert results[0].status == READY, results[0].findings
    text = [p.extract_text() for p in PdfReader(results[0].pdf).pages]
    assert "DEMO-CAL-0001" in text[0] and "400 X 350" in " ".join(text)
    contents = next(t for t in text if "Contents" in t)
    page = next(i for i, t in enumerate(text, 1) if t.lstrip().startswith("Calculation") and "Annexure D: Pedestal" in t and "Contents" not in t)
    assert any("Annexure D" in l and l.rstrip().endswith(str(page)) for l in contents.splitlines())
