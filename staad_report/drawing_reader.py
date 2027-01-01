"""Finds base plates in drawings (.dxf, or PDF exported from CAD) by fixed text rules.

Understands a schedule (a header row with SIZE and QTY/NOS) and notes such as
"BP1 - BASE PLATE 400X350X20 THK - 6 NOS, 4-M24 BOLTS". Labels (BP1, BP1...) are counted as a cross-check.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .model import BasePlate, Finding

SIZE = re.compile(r"(?<!\d)(\d{3,4})\s*[xX×*]\s*(\d{3,4})(?:\s*[xX×*]\s*(\d{1,3})(?!\d))?")
MARK = re.compile(r"\bB\.?P\.?[- ]?(\d+[A-Z]?)\b", re.I)
PED = re.compile(r"\bP(?:D|ED)[- ]?(\d+[A-Z]?)\b", re.I)
BOLTS = re.compile(r"(?<!\d)(\d{1,2})\s*(?:NOS?\.?|NUMBERS?)?\s*[-–xX]?\s*M\s?(\d{2})\b", re.I)
DIA = re.compile(r"\bM\s?(\d{2})\b")
GRADE = re.compile(r"\b(TYPE[- ]?\d+|GR(?:ADE)?\.?\s*\d+(?:\.\d+)?)\b", re.I)
NOS = re.compile(r"(?<!\d)(\d{1,4})\s*(?:NOS?\b\.?|NUMBERS?\b|OFF\b)|\b(?:QTY|NOS|QUANTITY)\b\.?\s*[:=\-]?\s*(\d{1,4})\b", re.I)
PLATE = re.compile(r"BASE\s*PL(?:ATE|T|\b)", re.I)
HEADERS = {"count": re.compile(r"\b(QTY|QUANTITY|NOS|NO\.? OFF|NO\.? OF (BASE )?PLATES?)\b", re.I),
           "size": re.compile(r"\bSIZE\b", re.I),
           "bolts": re.compile(r"BOLT", re.I), "mark": re.compile(r"\bMARK\b|\bTAG\b", re.I)}


@dataclass
class DrawingData:
    plates: list[BasePlate] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


@dataclass
class _Text:
    x: float  # centre of the text
    y: float  # upwards
    height: float
    text: str


def _pdf_sheets(path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=True, x_tolerance_ratio=0.5)
            yield [_Text((w["x0"] + w["x1"]) / 2, -(w["top"] + w["bottom"]) / 2, w["bottom"] - w["top"], w["text"])
                   for w in words]


def _dxf_sheets(path):
    import ezdxf
    from ezdxf import bbox, recover
    try:
        doc = ezdxf.readfile(path)
    except ezdxf.DXFStructureError:
        doc, _ = recover.readfile(path)

    def walk(entities, depth=0):
        for e in entities:
            kind = e.dxftype()
            if kind == "INSERT" and depth < 6:
                for a in e.attribs:
                    yield a, a.dxf.text
                yield from walk(e.virtual_entities(), depth + 1)
            elif kind == "TEXT":
                yield e, e.plain_text()
            elif kind == "MTEXT":
                yield e, e.plain_text()

    for layout in doc.layouts:
        items = []
        for e, text in walk(layout):
            height = (e.dxf.char_height if e.dxftype() == "MTEXT" else e.dxf.height) or 1
            box = bbox.extents([e], fast=True)
            at = box.center if box.has_data else e.dxf.insert
            lines = [t.strip() for t in text.splitlines() if t.strip()]
            for i, t in enumerate(lines):
                items.append(_Text(at.x, at.y + (len(lines) - 1) * height * 0.8 - i * height * 1.6, height, t))
        yield items


def _table_rows(items: list[_Text]) -> list[list[_Text]]:
    rows: list[list[_Text]] = []
    for t in sorted(items, key=lambda t: -t.y):
        if rows and abs(rows[-1][0].y - t.y) <= 0.6 * max(t.height, rows[-1][0].height):
            rows[-1].append(t)
        else:
            rows.append([t])
    return [sorted(r, key=lambda t: t.x) for r in rows]


def _plate(text: str, source: str) -> BasePlate | None:
    size = SIZE.search(text)
    if not size:
        return None
    mark, ped, bolts, grade = MARK.search(text), PED.search(text), BOLTS.search(text), GRADE.search(text)
    dia = bolts[2] if bolts else (DIA.search(text) or [None, None])[1]
    nos = NOS.search(BOLTS.sub(" ", SIZE.sub(" ", text)))
    return BasePlate(mark=f"BP{mark[1].upper()}" if mark else "", length=float(size[1]), width=float(size[2]),
                     thickness=float(size[3]) if size[3] else None,
                     count=int(nos[1] or nos[2]) if nos else None,
                     bolts_each=int(bolts[1]) if bolts else None, bolt_dia=int(dia) if dia else None,
                     bolt_grade=grade[1].upper() if grade else None,
                     pedestal=f"PD{ped[1].upper()}" if ped else None, source=source)


def _read_sheet(items: list[_Text], source: str) -> tuple[list[BasePlate], Counter]:
    plates, labels, columns = [], Counter(), None
    plate_title = False
    for row in _table_rows(items):
        text = "  ".join(t.text for t in row)
        found = {k: next((t.x for t in row if p.search(t.text)), None) for k, p in HEADERS.items()}
        if found["size"] is not None and found["count"] is not None and not SIZE.search(text):
            # Only a schedule that says it is for base plates counts; a footing schedule also has SIZE and NOS.
            columns = found if (plate_title or PLATE.search(text)) else None
            centres = [t.x for t in row]
            plate_title = False
            continue
        if PLATE.search(text):
            plate_title = True
        elif re.search(r"SCHEDULE", text, re.I):
            plate_title, columns = False, None
        plate = _plate(text, source)
        if plate and columns:
            for t in row:
                near = min(centres, key=lambda c: abs(c - t.x))
                whole = re.fullmatch(r"\s*(\d{1,4})\s*(?:NOS?\.?)?\s*", t.text, re.I)
                if near == columns["count"] and whole:
                    plate.count = int(whole[1])
                elif near == columns["bolts"] and whole and not plate.bolts_each:
                    plate.bolts_each = int(whole[1])
            plates.append(plate)
        elif plate and (PLATE.search(text) or plate.mark):
            plates.append(plate)
        else:
            for t in row:
                m = MARK.fullmatch(t.text.strip())
                if m:
                    labels[f"BP{m[1].upper()}"] += 1
    return plates, labels


def merge_plates(plates: list[BasePlate], labels: list[Counter]) -> DrawingData:
    """Joins mentions of the same plate across sheets. Quantities are compared, never added."""
    out = DrawingData()
    merged: dict[str, BasePlate] = {}
    for p in plates:
        if not p.mark:
            same = [q.mark for q in plates if q.mark and q.size == p.size]
            p.mark = same[0] if same else f"{p.size}"
        q = merged.setdefault(p.mark, p)
        if q is p:
            continue
        for name, label in (("size", "size"), ("thickness", "thickness"), ("count", "quantity"),
                            ("bolts_each", "bolts per plate"), ("bolt_dia", "bolt diameter")):
            a, b = getattr(q, name), getattr(p, name)
            if a and b and a != b:
                out.findings.append(Finding(f"Base plate {p.mark}: drawings disagree on {label} "
                                            f"({a} in {q.source}, {b} in {p.source})."))
        for name in ("thickness", "count", "bolts_each", "bolt_dia", "bolt_grade", "pedestal"):
            if getattr(q, name) is None:
                setattr(q, name, getattr(p, name))
    for mark, p in merged.items():
        seen = max((c[mark] for c in labels), default=0)
        if p.count is None and seen:
            p.count = seen
            out.findings.append(Finding(f"Base plate {mark}: no quantity is written, so {seen} labels were counted. Confirm."))
        elif p.count and seen and seen != p.count:
            out.findings.append(Finding(f"Base plate {mark}: the schedule says {p.count} but {seen} labels are drawn."))
    unmarked = [p for p in merged.values() if not p.mark.startswith("BP")]
    for p in unmarked:
        n = 1
        while f"BP{n}" in merged:
            n += 1
        merged[f"BP{n}"] = p
        p.mark = f"BP{n}"
    for mark in sorted(set().union(*labels) - set(merged)) if labels else []:
        out.findings.append(Finding(f"Base plate {mark} is labelled on a drawing but its size was not found."))
    out.plates = sorted(set_unique(merged.values()), key=lambda p: [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", p.mark)])
    return out


def set_unique(plates):
    return list({id(p): p for p in plates}.values())


def read_drawings(paths) -> DrawingData:
    plates, labels, findings = [], [], []
    for path in map(Path, paths):
        if path.suffix.lower() == ".dwg":
            if not path.with_suffix(".dxf").exists() and not path.with_suffix(".pdf").exists():
                findings.append(Finding(f"{path.name}: DWG files cannot be read. Save it as DXF or PDF."))
            continue
        try:
            sheets = list(_pdf_sheets(path) if path.suffix.lower() == ".pdf" else _dxf_sheets(path))
        except Exception as error:  # a damaged drawing must not stop the batch
            findings.append(Finding(f"{path.name}: the drawing could not be opened ({error})."))
            continue
        if not any(sheets):
            findings.append(Finding(f"{path.name}: no readable text (probably a scan). Type its values in."))
        for sheet in sheets:
            p, c = _read_sheet(sheet, path.name)
            plates += p
            labels.append(c)
    data = merge_plates(plates, labels)
    data.findings = findings + data.findings
    return data
