import sqlite3
from collections import Counter

import ezdxf
import pytest
from reportlab.pdfgen import canvas

from staad_report.drawing_reader import read_drawings
from staad_report.model import Bar, number_list, parse_bar
from staad_report.sfa_reader import read_sfa
from staad_report.std_reader import read_std


def test_number_list():
    assert number_list("1 To 3 7") == [1, 2, 3, 7]
    assert number_list("1 TO 9 BY 4 FIXED") == [1, 5, 9]
    assert number_list("9 TO 11 INC 0 0 0 FIXED BUT MX KFX 800") == [9, 10, 11]


def test_bar():
    assert round(Bar(12, 150).area_per_m) == 754
    assert str(Bar(12, 153.7999998984)) == "Y12@153mmC/C"
    assert str(Bar(10, 99.99999999)) == "Y10@100mmC/C"
    assert parse_bar("Y16 @ 125 mm c/c") == Bar(16, 125)
    assert parse_bar("none") is None


def test_std(tmp_path):
    f = tmp_path / "a.std"
    f.write_text("""STAAD SPACE
START JOB INFORMATION
JOB NAME RACK A
END JOB INFORMATION
UNIT METER KN
SUPPORTS
1 TO 3 -
7 FIXED
*8 PINNED
9 PINNED
MEMBER RELEASE
12 START MY
LOAD 3 LOADTYPE Dead  TITLE DL
SELFWEIGHT Y -1
LOAD COMB 101 1.0DL+1.0LL
3 1.0 4 1.0
FINISH
""")
    m = read_std(f)
    assert sorted(m.supports) == [1, 2, 3, 7, 9]
    assert m.supports[9] == "PINNED"
    assert m.job["JOB NAME"] == "RACK A" and m.units == "METER KN"
    assert m.loads == {"3": "DL"} and m.combinations == {"101": "1.0DL+1.0LL"}


ISO = dict(SupportList="1 To 2", IsFootingDesignDone=1, FootingLength=3000.0, FootingWidth=2000.0, FootingHeight=700.0,
           MainReinfoBarNo=12, MainReinfoBarSpacing=150.0, SecReinfoBarNo=12, SecReinfoBarSpacing=150.0,
           TopXReinfoBarNo=10, TopXReinfoBarSpacing=200.0, TopZReinfoBarNo=10, TopZReinfoBarSpacing=200.0,
           IsPedDesignDone=1, PedLength=78.74016, PedWidth=59.05512, PedHeight=66.929136,
           MainReinfoBarNoPed=20, NoOfMainReinfoBarPed=56, TransReinfoBarNo=8, TransReinfoBarSpacing=250.0)
GARBAGE = dict(IsPedDesignDone=0, PedLength=-6.277e66, PedWidth=-6.277e66, PedHeight=-6.277e66, MainReinfoBarNoPed=-842150451,
               NoOfMainReinfoBarPed=-842150451, TransReinfoBarNo=-842150451, TransReinfoBarSpacing=-6.277e66)


def make_db(path, **tables):
    con = sqlite3.connect(path)
    for name, rows in tables.items():
        cols = list(rows[0])
        con.execute(f"create table {name} ({','.join(cols)})")
        con.executemany(f"insert into {name} values ({','.join('?' * len(cols))})", [list(r.values()) for r in rows])
    con.commit()
    con.close()
    return path


def test_sfa_isolated_units_and_grouping(tmp_path):
    f = make_db(tmp_path / "a.sfa", IsoFootOutputGrpDetails=[ISO, {**ISO, "SupportList": 3}, {**ISO, "SupportList": 4, "FootingLength": 3500.0}])
    m = read_sfa(f)
    assert [(x.tag, x.x, x.z, x.thickness, x.count) for x in m.footings] == [("F1", 3000, 2000, 700, 3), ("F2", 3500, 2000, 700, 1)]
    ped, = m.pedestals
    assert (ped.x, ped.z, ped.height, ped.count) == (2000, 1500, 1000, 4)
    assert ped.footings == ["F1", "F2"] and ped.bar_count == 56
    assert m.findings == []


def test_sfa_ignores_garbage(tmp_path):
    m = read_sfa(make_db(tmp_path / "a.sfa", IsoFootOutputGrpDetails=[{**ISO, **GARBAGE}]))
    assert m.pedestals == [] and len(m.footings) == 1
    m = read_sfa(make_db(tmp_path / "b.sfa", IsoFootOutputGrpDetails=[{**ISO, "IsFootingDesignDone": 0}]))
    assert m.footings == [] and "has not been run" in m.findings[0].message


@pytest.mark.parametrize("axis", ["x", "z"])
def test_sfa_combined_direction(tmp_path, axis):
    out = dict(JobID=1, JobName="J", FootingID=1, IsFootingDesignDone=1, IsPedDesignDone=1, LeftOverhang=800.0, RightOverhang=800.0,
               MidSpan=3000.00002, FootingWidth=2200.0, FootingDepth=600.0, TopMainReinfoBarNo=10, TopMainReinfoBarSpacing=100.0,
               BotMainReinfoBarNo=12, BotMainReinfoBarSpacing=150.0, DisReinfoBarNo=16, DisReinfoBarSpacing=140.0,
               TopZReinfoBarNo=8, TopZReinfoBarSpacing=130.0)
    ped = dict(JobID=1, CombinedID=1, PedLength=11.811024, PedWidth=11.811024, PedHt=19.68504)
    steel = dict(JobID=1, CombinedID=1, MainReinfoBarNoPed=16, NoOfMainReinfoBarPed=8, TransReinfoBarNo=8, TransReinfoBarSpacing=140.0)
    far = dict(XCoor=118.11 if axis == "x" else 0, ZCoor=118.11 if axis == "z" else 0)
    m = read_sfa(make_db(tmp_path / "a.sfa", CCombinedFootOutputDetails=[out],
                         CCombinedFootPedData=[{**ped, "PedestalID": i} for i in (1, 2)],
                         CCombinedFootPedReinf=[{**steel, "PedestalID": i} for i in (1, 2)],
                         JobNodeArrangeTable=[dict(JobID=1, CombinedFootID=1, NodeAssigned="1 2")],
                         NodeGeometry=[dict(NodeID=1, XCoor=0, ZCoor=0), dict(NodeID=2, **far)]))
    f, = m.footings
    assert (f.x, f.z) == ((4600, 2200) if axis == "x" else (2200, 4600))
    other = "z" if axis == "x" else "x"
    assert f.bars[f"bot_{axis}"].dia == 12 and f.bars[f"bot_{other}"].dia == 16
    assert f.bars[f"top_{axis}"].dia == 10 and f.bars[f"top_{other}"].dia == 8
    assert (m.pedestals[0].count, m.pedestals[0].height) == (2, 500)


def test_sfa_without_results(tmp_path):
    m = read_sfa(make_db(tmp_path / "a.sfa", VersionInfo=[dict(Version=9)]))
    assert "no isolated or combined" in m.findings[0].message


SCHEDULE = [["BASE PLATE SCHEDULE"], ["MARK", "PEDESTAL", "SIZE (MM)", "NOS", "BOLTS PER PLATE", "BOLT DIA"],
            ["BP1", "PD1", "450 X 550 X 25", "10", "6", "M30"], ["BP2", "PD2", "400X400X20", "4", "4", "M24"],
            ["FOOTING SCHEDULE"], ["MARK", "SIZE", "NOS"], ["F1", "4600 X 2200 X 550", "3"]]
XS = [20, 90, 170, 290, 340, 470]


def pdf(path, rows, labels=()):
    c = canvas.Canvas(str(path), pagesize=(800, 600))
    c.setFont("Helvetica", 8)
    for i, row in enumerate(rows):
        for x, text in zip(XS, row):
            c.drawString(x, 560 - 16 * i, text)
    for i, t in enumerate(labels):
        c.drawString(30 + 60 * (i % 12), 300 - 40 * (i // 12), t)
    c.save()
    return path


def dxf(path, rows, labels=()):
    doc = ezdxf.new()
    msp = doc.modelspace()
    for i, row in enumerate(rows):
        for x, text in zip(XS, row):
            msp.add_text(text, height=3).set_placement((x, -8 * i))
    block = doc.blocks.new("TAG")
    block.add_attdef("T", (0, 0), height=3)
    for i, t in enumerate(labels):
        msp.add_blockref("TAG", (30 * i, -300)).add_auto_attribs({"T": t})
    doc.saveas(path)
    return path


@pytest.mark.parametrize("make,ext", [(pdf, "pdf"), (dxf, "dxf")])
def test_schedule(tmp_path, make, ext):
    d = read_drawings([make(tmp_path / f"a.{ext}", SCHEDULE, ["BP1"] * 10 + ["BP2"] * 4)])
    assert [(p.mark, p.size, p.thickness, p.count, p.bolts_each, p.bolt_dia, p.pedestal) for p in d.plates] == [
        ("BP1", "450 X 550", 25, 10, 6, 30, "PD1"), ("BP2", "400 X 400", 20, 4, 4, 24, "PD2")]
    assert d.findings == []


def test_note_style(tmp_path):
    d = read_drawings([pdf(tmp_path / "a.pdf", [["BASE PLATE 450X550X25 THK - 10 NOS WITH 6 NOS M30 TYPE 5 ANCHOR BOLTS"]])])
    p, = d.plates
    assert (p.mark, p.count, p.bolts_each, p.bolt_dia, p.bolt_grade, p.total_bolts) == ("BP1", 10, 6, 30, "TYPE 5", 60)


def test_two_sheets_are_not_added_up(tmp_path):
    a = pdf(tmp_path / "a.pdf", SCHEDULE[:3])
    b = pdf(tmp_path / "b.pdf", SCHEDULE[:2] + [["BP1", "PD1", "450 X 550 X 25", "16", "6", "M30"]])
    d = read_drawings([a, b])
    assert len(d.plates) == 1 and d.plates[0].count == 10
    assert "disagree on quantity" in d.findings[0].message


def test_label_count(tmp_path):
    d = read_drawings([pdf(tmp_path / "a.pdf", [["BP1 BASE PLATE 450X550X25"]], ["BP1"] * 5)])
    assert d.plates[0].count == 5 and "labels were counted" in d.findings[0].message
    d = read_drawings([pdf(tmp_path / "b.pdf", SCHEDULE[:3], ["BP1"] * 9)])
    assert "9 labels are drawn" in d.findings[0].message


def test_scan_dwg_and_damaged(tmp_path):
    (tmp_path / "x.dwg").write_bytes(b"AC1032")
    (tmp_path / "bad.pdf").write_bytes(b"nope")
    d = read_drawings([pdf(tmp_path / "scan.pdf", []), tmp_path / "x.dwg", tmp_path / "bad.pdf"])
    text = " ".join(f.message for f in d.findings)
    assert "probably a scan" in text and "DWG" in text and "could not be opened" in text
