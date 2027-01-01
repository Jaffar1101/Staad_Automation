"""Made-up example: a demo template and two report folders. No real project data."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import ezdxf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.pdfgen import canvas

from .batch import create_workbook


def _field(paragraph, code):
    for kind, text in (("begin", None), (None, code), ("separate", None), (None, " "), ("end", None)):
        run = paragraph.add_run()._r
        if kind:
            e = OxmlElement("w:fldChar")
            e.set(qn("w:fldCharType"), kind)
        else:
            e = OxmlElement("w:instrText" if text == code else "w:t")
            e.text = text
            e.set(qn("xml:space"), "preserve")
        run.append(e)


def make_template(path: Path):
    d = Document()
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "Calibri", Pt(10)
    s = d.sections[0]
    s.page_width, s.page_height = Pt(595.3), Pt(841.9)
    s.different_first_page_header_footer = True
    s.header.paragraphs[0].text = "Calculation - Design of {{structure_type}} Foundation\t\t{{doc_no}}  {{date}}"
    s.footer.paragraphs[0].add_run("Page ")
    _field(s.footer.paragraphs[0], "PAGE")

    def table(heads, *rows):
        t = d.add_table(0, len(heads), style="Table Grid")
        for n, r in enumerate([heads, *rows]):
            for cell, text in zip(t.add_row().cells, r):
                cell.text = text
                cell.paragraphs[0].runs[0].font.size = Pt(8)
                cell.paragraphs[0].runs[0].bold = n == 0
        d.add_paragraph()
    for text, size in (("{{project}}", 20), ("CALCULATION - DESIGN OF {{structure_type}} FOUNDATION", 16), ("{{doc_no}}", 14)):
        p = d.add_paragraph()
        p.alignment, p.paragraph_format.space_before = WD_ALIGN_PARAGRAPH.CENTER, Pt(40)
        r = p.add_run(text)
        r.bold, r.font.size = True, Pt(size)
    table(["Client", "Location", "Contractor"], ["{{client}}", "{{location}}", "{{contractor}}"])
    table(["Rev", "Date", "Status", "Prepared", "Checked", "Approved"],
          ["{{rev}}", "{{date}}", "{{status}}", "{{prepared_by}}", "{{checked_by}}", "{{approved_by}}"])
    d.add_page_break()
    d.add_paragraph().add_run("Contents").bold = True
    _field(d.add_paragraph(), 'TOC \\o "1-2" \\h \\z')
    d.add_page_break()
    d.add_heading("1. Scope", 1)
    d.add_paragraph("This document presents the foundation design of {{structure_type}} {{structure_name}}.")
    d.add_heading("2. Design summary", 1)
    T = lambda g, *k: ["{{%s.%s}}" % (g, x) for x in k]
    d.add_heading("2.1 Footing sizes", 2)
    table(["Footing", "X (m)", "Z (m)", "Thickness (m)", "BOF below FGL (m)"], T("footings", "tag", "x", "z", "thk", "bof"))
    d.add_heading("2.2 Footing reinforcement", 2)
    rows = [[T("rebar", "tag")[0], label] + T("rebar", *(f"{face}_{d_}_{k}" for d_ in "xz" for k in ("req", "prov", "bar")))
            for face, label in (("top", "Top"), ("bot", "Bottom"))]
    table(["Footing", "Face", "X required mm2/m", "X provided mm2/m", "X bars", "Z required mm2/m", "Z provided mm2/m", "Z bars"], *rows)
    d.add_heading("2.3 Base plates and anchor bolts", 2)
    table(["Pedestal", "Nos.", "Base plate (mm)", "No. of bolts", "Bolt dia", "Bolt grade", "Footings"],
          T("plates", "tag", "nos", "size", "bolts", "dia", "grade", "footings"))
    d.add_heading("2.4 Pedestals", 2)
    table(["Footings", "Pedestal", "Nos.", "X (mm)", "Z (mm)", "Height (mm)"], T("pedestals", "footings", "tag", "nos", "x", "z", "height"))
    table(["Footings", "Pedestal", "Main steel", "Steel %", "Stirrups"], T("pedestals", "footings", "tag", "bars", "percent", "ties"))
    for letter, title in zip("ABCD", ("Plot plan", "Loading input", "Foundation design report", "Pedestal design report")):
        h = d.add_heading(f"Annexure {letter}: {title}", 1)
        h.paragraph_format.page_break_before = True
        d.add_paragraph("{{annexure:%s}}" % letter)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(path)


def _db(path, tables):
    con = sqlite3.connect(path)
    for name, rows in tables.items():
        con.execute(f"create table {name} ({','.join(rows[0])})")
        con.executemany(f"insert into {name} values ({','.join('?' * len(rows[0]))})", [list(r.values()) for r in rows])
    con.commit()
    con.close()


def make_sfa(path: Path, frames: int):
    """Two-column combined footings, one per frame, in the layout STAAD Foundation uses."""
    inch = 1 / 25.4
    out, data, steel, nodes, assign = [], [], [], [], []
    for i in range(1, frames + 1):
        out.append(dict(JobID=1, JobName="Demo", FootingID=i, IsFootingDesignDone=1, IsPedDesignDone=1, LeftOverhang=900.0,
                        RightOverhang=900.0, MidSpan=2400.0, FootingWidth=2000.0, FootingDepth=500.0, TopMainReinfoBarNo=12,
                        TopMainReinfoBarSpacing=150.0, BotMainReinfoBarNo=16, BotMainReinfoBarSpacing=150.0, DisReinfoBarNo=12,
                        DisReinfoBarSpacing=150.0, TopZReinfoBarNo=12, TopZReinfoBarSpacing=150.0))
        a, b = 2 * i - 1, 2 * i
        assign.append(dict(JobID=1, CombinedFootID=i, NodeAssigned=f"{a} {b}"))
        for n, x in ((a, 0), (b, 2400)):
            nodes.append(dict(NodeID=n, XCoor=x * inch, ZCoor=6000 * i * inch))
            data.append(dict(JobID=1, CombinedID=i, PedestalID=n, PedLength=700 * inch, PedWidth=600 * inch, PedHt=1500 * inch))
            steel.append(dict(JobID=1, CombinedID=i, PedestalID=n, MainReinfoBarNoPed=20, NoOfMainReinfoBarPed=12,
                              TransReinfoBarNo=10, TransReinfoBarSpacing=200.0))
    path.unlink(missing_ok=True)
    _db(path, dict(CCombinedFootOutputDetails=out, CCombinedFootPedData=data, CCombinedFootPedReinf=steel,
                   NodeGeometry=nodes, JobNodeArrangeTable=assign))


def make_std(path: Path, supports: int):
    path.write_text("STAAD SPACE\nSTART JOB INFORMATION\nJOB NAME DEMO RACK\nEND JOB INFORMATION\nUNIT METER KN\nSUPPORTS\n"
                    f"1 TO {supports} FIXED\nLOAD 1 LOADTYPE Dead  TITLE DEAD\nSELFWEIGHT Y -1\nFINISH\n")


def make_drawing(path: Path, count: int, labels: int):
    doc = ezdxf.new()
    msp = doc.modelspace()
    rows = [["BASE PLATE SCHEDULE"], ["MARK", "SIZE (MM)", "NOS", "BOLTS PER PLATE", "BOLT DIA"],
            ["BP1", "400 X 350 X 20", str(count), "4", "M24"]]
    for r, row in enumerate(rows):
        for x, text in zip((0, 60, 150, 190, 290), row):
            msp.add_text(text, height=4).set_placement((x, -12 * r))
    for i in range(labels):
        at = (40 * (i // 2), -150 - 60 * (i % 2))
        msp.add_lwpolyline([(at[0] + a, at[1] + b) for a, b in ((0, 0), (14, 0), (14, 12), (0, 12))], close=True)
        msp.add_text("BP1", height=4).set_placement((at[0], at[1] - 8))
    doc.saveas(path)


def make_annexure(path: Path, title: str, pages=1, size=A4):
    c = canvas.Canvas(str(path), pagesize=size)
    for n in range(1, pages + 1):
        c.setFont("Helvetica", 16)
        c.drawString(60, size[1] - 80, f"{title} - demo sheet {n} of {pages}")
        c.rect(40, 40, size[0] - 80, size[1] - 80)
        c.showPage()
    c.save()


def make_demo(work: Path, template: Path, reports=("RACK-A", "RACK-B")):
    """RACK-A is complete. Every second folder has deliberate mistakes, to show 'Needs review'."""
    make_template(template)
    work.mkdir(parents=True, exist_ok=True)
    rows, typed = [], []
    for i, name in enumerate(reports):
        good, folder = i % 2 == 0, work / name
        folder.mkdir(exist_ok=True)
        make_sfa(folder / "foundation.sfa", 3)
        make_std(folder / "rack.std", 6 if good else 8)
        make_drawing(folder / "base plates.dxf", 6, 6 if good else 5)
        for letter, title in zip("ABCD" if good else "ABC", ("Plot plan", "Loading input", "Foundation design", "Pedestal design")):
            make_annexure(folder / f"Annexure {letter} - {title}.pdf", title, 3 if letter == "C" else 1,
                          landscape(A3) if letter == "A" else A4)
        rows.append(dict(folder=name, doc_no=f"DEMO-CAL-{i + 1:04}", rev="00", date="01.01.2027", status="Issued for Approval",
                         prepared_by="AAA", checked_by="BBB", approved_by="CCC", project="Demo Project", client="Example Client",
                         location="Example Site", contractor="Example Engineers", structure_type="PIPE RACK",
                         structure_name=name, structure_tag=f"PR-{i + 1:03}", bof="1.8", bolt_grade="TYPE 5"))
        for face, need in dict(top_x=600, top_z=600, bot_x=1100 if good else 1500, bot_z=600).items():
            typed.append([name, "F1", f"req_{face}", need])
    create_workbook(work / "reports.xlsx", rows, typed)
