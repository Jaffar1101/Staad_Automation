"""Runs every report folder: read, apply typed values, check, write Word and PDF, summarise."""
from __future__ import annotations

import copy
import datetime as dt
import re
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .checks import base_plate_statement, run_checks
from .docx_fill import fill, template_needs
from .drawing_reader import SIZE, read_drawings
from .model import FACES, BasePlate, Finding, Footing, Pedestal, parse_bar
from .pdf_out import WordPdf, insert_annexures, page_count
from .sfa_reader import FoundationModel, read_sfa
from .std_reader import read_std

READY, REVIEW = "Ready for engineer", "Needs review"
COLUMNS = ["folder", "template", "doc_no", "rev", "date", "status", "prepared_by", "checked_by", "approved_by",
           "project", "client", "location", "program_no", "job_identifier", "contractor", "structure_type",
           "structure_name", "structure_tag", "bof", "bolt_grade"]
WORDS = {"x": "X size", "z": "Z size", "thk": "thickness", "bof": "BOF", "tag": "tag", "nos": "quantity", "bars": "main bars",
         "percent": "steel %", "ties": "stirrups", "bolts": "number of bolts", "dia": "bolt diameter", "grade": "bolt grade",
         **{f"{f}_{k}": f"{a} {d} {w}" for f, a, d in (("top_x", "top", "X"), ("top_z", "top", "Z"), ("bot_x", "bottom", "X"), ("bot_z", "bottom", "Z"))
            for k, w in (("req", "steel required"), ("prov", "steel provided"), ("bar", "bars"))}}
LABELS = {"footings": "Footing size table", "rebar": "Footing steel table", "plates": "Anchor bolt table",
          "pedestals": "Pedestal tables"}


@dataclass
class Result:
    folder: str
    doc_no: str = ""
    status: str = REVIEW
    statement: str = ""
    findings: list[Finding] = field(default_factory=list)
    docx: Path | None = None
    pdf: Path | None = None


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_workbook(path) -> tuple[list[dict], list[dict]]:
    book = load_workbook(path, data_only=True)

    def table(name):
        rows = book[name].iter_rows(values_only=True) if name in book.sheetnames else iter(())
        heads = [re.sub(r"\W+", "_", _text(h).lower()).strip("_") for h in next(rows, [])]
        for r in rows:
            row = {h: _text(v) for h, v in zip(heads, r) if h}
            if any(row.values()):
                yield row
    return list(table("Reports")), list(table("Typed values"))


def create_workbook(path, rows=(), typed=()):
    book = Workbook()
    sheet = book.active
    sheet.title = "Reports"
    _table(sheet, COLUMNS, [[r.get(c, "") for c in COLUMNS] for r in rows])
    _table(book.create_sheet("Typed values"), ["folder", "item", "field", "value"], typed)
    _table(book.create_sheet("Help"), ["item", "field", "example", "meaning"], [
        ["F1", "x / z / thickness", "3200", "footing size in mm"],
        ["F1", "bof", "2.5", "bottom of footing below FGL in m (or use the bof column for all footings)"],
        ["F1", "bot_x / bot_z / top_x / top_z", "Y12@150", "bars provided"],
        ["F1", "req_bot_x / req_bot_z / req_top_x / req_top_z", "720", "steel required, mm2 per metre"],
        ["F1", "pedestals", "PD1", "pedestals on this footing"],
        ["PD1", "x / z / height / count", "700", "pedestal size in mm, or number of pedestals"],
        ["PD1", "bars", "12-Y20", "main bars"], ["PD1", "ties", "T10@200", "stirrups"],
        ["PD1", "footings", "F1, F2", "footings this pedestal stands on"],
        ["BP1", "size", "400x350x20", "base plate size in mm"],
        ["BP1", "count / bolts_each / bolt_dia", "6", "numbers"],
        ["BP1", "bolt_grade / pedestal", "TYPE 5", "text"]])
    book.save(path)


def _table(sheet, heads, rows):
    sheet.append(heads)
    for r in rows:
        sheet.append(list(r))
    for c in sheet[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E79")
    for i, _ in enumerate(heads, 1):
        longest = max(len(_text(c.value)) for c in sheet[get_column_letter(i)])
        sheet.column_dimensions[get_column_letter(i)].width = min(max(12, longest + 2), 70)
    for row in sheet.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A2"


def _number(text) -> float:
    return float(str(text).replace(",", ""))


def apply_typed(typed: list[dict], footings, pedestals, plates) -> list[Finding]:
    """Values typed by a person win over values read from files. Every use is listed."""
    out = []
    groups = {"F": (footings, lambda t: Footing(t, None, None, None)), "PD": (pedestals, lambda t: Pedestal(t, None, None, None)),
              "BP": (plates, lambda t: BasePlate(t))}
    for row in typed:
        tag, name, value = row.get("item", "").upper(), row.get("field", "").lower(), row.get("value", "")
        m = re.fullmatch(r"(F|PD|BP)\d+\w?", tag)
        try:
            if not m or not value:
                raise ValueError
            items, make = groups[m[1]]
            if name == "remove":
                items[:] = [i for i in items if getattr(i, "tag", getattr(i, "mark", "")) != tag]
                out.append(Finding(f"{tag} was removed by hand.", review=False))
                continue
            item = next((i for i in items if getattr(i, "tag", getattr(i, "mark", "")) == tag), None) or make(tag)
            old = _set(item, m[1], name, value)
            if item not in items:
                items.append(item)
        except (ValueError, TypeError):
            out.append(Finding(f"Typed value not understood: {tag or '(no item)'} / {name or '(no field)'} = '{value}'."))
            continue
        change = f" (the files say {old})" if old not in (None, "", []) else ""
        out.append(Finding(f"Typed value used: {tag} {name} = {value}{change}.", review=False))
    return out


def _set(item, kind, name, value):
    def put(attr, new):
        old = getattr(item, attr)
        setattr(item, attr, new)
        return old if old != new else None

    if kind == "F" and name in FACES:
        bar = parse_bar(value)
        if not bar:
            raise ValueError
        old, item.bars[name] = item.bars.get(name), bar
        return old if old != bar else None
    if kind == "F" and name.startswith("req_") and name[4:] in FACES:
        item.required[name[4:]] = _number(value)
        return None
    if kind == "PD" and name == "bars":
        m = re.search(r"(\d+)\s*-\s*[YT]?\s*(\d+)", value, re.I)
        if not m:
            raise ValueError
        old = f"{item.bar_count}-Y{item.bar_dia}" if item.bar_count and item.bar_dia else None
        item.bar_count, item.bar_dia = int(m[1]), int(m[2])
        return old
    if kind == "PD" and name == "ties":
        bar = parse_bar(value)
        if not bar:
            raise ValueError
        old = f"T{item.tie_dia}@{item.tie_spacing:g}" if item.tie_dia and item.tie_spacing else None
        item.tie_dia, item.tie_spacing = bar.dia, bar.spacing
        return old
    if kind == "BP" and name == "size":
        m = SIZE.search(value)
        if not m:
            raise ValueError
        old = item.size
        item.length, item.width = float(m[1]), float(m[2])
        item.thickness = float(m[3]) if m[3] else item.thickness
        return old if old != item.size else None
    numbers = {"F": ("x", "z", "thickness", "bof"), "PD": ("x", "z", "height"), "BP": ("thickness",)}[kind]
    integers = {"F": ("count",), "PD": ("count",), "BP": ("count", "bolts_each", "bolt_dia")}[kind]
    lists = {"F": ("pedestals",), "PD": ("footings",), "BP": ()}[kind]
    if name in numbers:
        return put(name, _number(value))
    if name in integers:
        return put(name, int(_number(value.upper().lstrip("M"))))
    if name in lists:
        return put(name, [t.strip().upper() for t in value.split(",") if t.strip()])
    if kind == "BP" and name in ("bolt_grade", "pedestal"):
        return put(name, value.upper())
    raise ValueError


def _tables(footings, pedestals, plates, row) -> dict[str, list[dict]]:
    metres = lambda v: f"{v / 1000:.3f}" if v else None
    mm = lambda v: f"{v:g}" if v else None
    fts, rebar = [], []
    for f in footings:
        bof = f.bof if f.bof is not None else (_number(row["bof"]) if row.get("bof") else None)
        fts.append(dict(tag=f.tag, x=metres(f.x), z=metres(f.z), thk=metres(f.thickness),
                        bof=f"{bof:.3f}" if bof is not None else None, nos=f.count))
        line = {"tag": f.tag}
        for face in FACES:
            bar, need = f.bars.get(face), f.required.get(face)
            line |= {f"{face}_req": f"{need:.0f}" if need else None, f"{face}_prov": f"{bar.area_per_m:.0f}" if bar else None,
                     f"{face}_bar": str(bar) if bar else None}
        rebar.append(line)
    peds = [dict(tag=p.tag, footings=", ".join(p.footings), nos=p.count, x=mm(p.x), z=mm(p.z), height=mm(p.height),
                 bars=f"{p.bar_count}-Y{p.bar_dia}" if p.bar_count and p.bar_dia else None,
                 percent=f"{p.steel_percent:.2f}" if p.steel_percent else None,
                 ties=f"T{p.tie_dia}@{int(p.tie_spacing)}mm C/C" if p.tie_dia and p.tie_spacing else None) for p in pedestals]
    by_tag = {p.tag: p for p in pedestals}
    pls = []
    for b in plates:
        ped = by_tag.get(b.pedestal) or (pedestals[0] if len(pedestals) == 1 and not b.pedestal else None)
        pls.append(dict(tag=b.pedestal or (ped.tag if ped else None), mark=b.mark, nos=b.count, size=b.size, bolts=b.total_bolts,
                        dia=f"M{b.bolt_dia}" if b.bolt_dia else None, grade=b.bolt_grade or row.get("bolt_grade"),
                        footings=", ".join(ped.footings) if ped else None))
    return {"footings": fts, "rebar": rebar, "pedestals": peds, "plates": pls}


def _one(files: list[Path], what: str, findings) -> Path | None:
    if len(files) > 1:
        findings.append(Finding(f"More than one {what} file: {', '.join(f.name for f in files)}. Used {files[0].name}."))
    return files[0] if files else None


@dataclass
class Sources:
    """Everything read from one report folder, before typed values are applied."""
    staad: object = None
    model: FoundationModel = field(default_factory=FoundationModel)
    plates: list[BasePlate] = field(default_factory=list)
    annexures: dict[str, Path] = field(default_factory=dict)
    files: list[Path] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


@dataclass
class Prepared:
    footings: list[Footing]
    pedestals: list[Pedestal]
    plates: list[BasePlate]
    annexures: dict[str, Path]
    findings: list[Finding]


def source_files(folder: Path) -> list[Path]:
    return sorted(p for d in (folder, folder / "Drawings") if d.is_dir() for p in d.iterdir()
                  if p.is_file() and not p.name.startswith(("~$", "Not used - ")))


def read_folder(folder: Path) -> Sources:
    src = Sources(files=source_files(folder))
    found = src.findings
    of = lambda *ext: [p for p in src.files if p.suffix.lower() in ext]

    std, sfa = _one(of(".std"), "STAAD.Pro", found), _one(of(".sfa"), "STAAD Foundation", found)
    def read(reader, path, empty):
        try:
            return reader(path)
        except Exception as error:  # a damaged file is reported, not fatal
            found.append(Finding(f"{path.name} could not be read ({error})."))
            return empty

    src.staad = read(read_std, std, None) if std else None
    if sfa:
        src.model = read(read_sfa, sfa, FoundationModel())
        found += src.model.findings
        if std and std.stat().st_mtime > sfa.stat().st_mtime:
            found.append(Finding("The STAAD.Pro file was saved after the STAAD Foundation file. "
                                 "Check the foundation uses the latest loads.", review=False))
    else:
        found.append(Finding("No STAAD Foundation file (.sfa) in the folder."))

    drawings = of(".dxf", ".dwg")
    for p in of(".pdf"):
        letter = annexure_letter(p.name)
        if not letter:
            drawings.append(p)
        elif letter in src.annexures:
            found.append(Finding(f"Two files for Annexure {letter}. Used {src.annexures[letter].name}."))
        else:
            try:
                page_count(p)
                src.annexures[letter] = p
            except Exception as error:
                found.append(Finding(f"{p.name} could not be opened ({error})."))
    if not drawings:
        found.append(Finding("No drawings (.dxf or .pdf) in the folder."))
    data = read_drawings(drawings)
    src.plates = data.plates
    found += data.findings
    return src


def annexure_letter(name: str) -> str | None:
    m = re.match(r"annexure[ _-]*([a-z])\b", Path(name).stem.replace("_", " "), re.I)
    return m[1].upper() if m else None


def prepare(src: Sources, row: dict, typed: list[dict], template: Path, docx: Path) -> Prepared:
    """Applies typed values, runs every check and writes the filled Word file."""
    footings, pedestals, plates = copy.deepcopy((src.model.footings, src.model.pedestals, src.plates))
    found = list(src.findings)
    found += apply_typed(typed, footings, pedestals, plates)
    found += run_checks(src.staad, footings, pedestals, plates)

    wanted, pictures = template_needs(template)
    found += [Finding(f"Annexure {k} is missing (expected a PDF named 'Annexure {k}...').") for k in sorted(wanted - set(src.annexures))]
    annexures = {k: v for k, v in src.annexures.items() if k in wanted}
    images = {n: p for n in pictures for p in src.files if p.stem.lower() == n and p.suffix.lower() in (".png", ".jpg", ".jpeg")}
    found += [Finding(f"No {n}.png in the folder, so the template's own picture was kept. Check it shows this structure.")
              for n in sorted(pictures - set(images))]

    missing = fill(template, docx, row, _tables(footings, pedestals, plates, row),
                   {k: page_count(v) for k, v in annexures.items()}, images)
    by_item: dict[str, list[str]] = {}
    for group, tag, key in missing:
        by_item.setdefault(f"{LABELS.get(group, group)}{' ' + tag if tag else ''}" if group else "Report details", []).append(
            WORDS.get(key, key) if group else key.replace("_", " "))
    found += [Finding(f"{item}: no value for {', '.join(keys)}. Shown as TO CONFIRM.") for item, keys in by_item.items()]
    return Prepared(footings, pedestals, plates, annexures, list(dict.fromkeys(found)))


def process(folder: Path, row: dict, typed: list[dict], template: Path, out_root: Path, word, src=None, extra=()) -> Result:
    result = Result(folder.name, row.get("doc_no", ""))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", row.get("doc_no") or folder.name).strip(" .")
    work = out_root / "working"
    work.mkdir(parents=True, exist_ok=True)
    docx, pdf = work / f"{name}.docx", work / f"{name}.pdf"
    ready = prepare(src or read_folder(folder), row, typed, template, docx)
    found = [*extra, *ready.findings]
    result.statement = base_plate_statement(ready.plates)

    try:
        word.export(docx, pdf)
        if ready.annexures:
            insert_annexures(pdf, ready.annexures)
    except Exception as error:
        found.append(Finding(f"PDF not made: {error}"))
        pdf.unlink(missing_ok=True)

    result.findings = found
    result.status = REVIEW if any(f.review for f in found) else READY
    final = out_root / result.status
    final.mkdir(exist_ok=True)
    result.docx = docx.replace(final / docx.name)
    if pdf.exists():
        result.pdf = pdf.replace(final / pdf.name)
    lines = [f"{name}: {result.status}", "", result.statement, ""]
    lines += [f"[{'CHECK' if f.review else 'note'}] {f.message}" for f in found] or ["All automatic checks passed."]
    lines += ["", "These checks compare files. They do not replace the engineer's review."]
    (final / f"{name} - checks.txt").write_text("\n".join(lines), encoding="utf-8")
    return result


def run_batch(work: Path, template: Path, word=None, log=print) -> tuple[Path, list[Result]]:
    """Processes work/reports.xlsx and the folders beside it. Each run gets its own output folder."""
    rows, typed = read_workbook(work / "reports.xlsx")
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = work / "output" / stamp
    out.mkdir(parents=True)
    results: list[Result] = []
    folders, numbers = {}, {}
    for row in rows:
        folders.setdefault(row.get("folder", "").lower(), []).append(row)
        if row.get("doc_no"):
            numbers.setdefault(row["doc_no"].lower(), []).append(row)
    own = word is None
    word = word or WordPdf()
    try:
        for i, row in enumerate(rows, 1):
            name = row.get("folder", "")
            problem = None
            if not name or not re.fullmatch(r"[^<>:\"/\\|?*]+", name) or name in (".", ".."):
                problem = "The folder column is empty or is not a plain folder name."
            elif len(folders[name.lower()]) > 1:
                problem = "This folder is listed more than once in reports.xlsx."
            elif len(numbers.get(row.get("doc_no", "").lower(), [])) > 1:
                problem = f"Document number {row['doc_no']} is used by more than one report."
            elif not (work / name).is_dir():
                problem = "The folder does not exist."
            own_template = work / "templates" / row["template"] if row.get("template") else template
            if not problem and not own_template.is_file():
                problem = f"Template not found: {own_template}"
            if problem:
                result = Result(name, row.get("doc_no", ""), "Not made", findings=[Finding(problem)])
            else:
                try:
                    mine = [t for t in typed if t.get("folder", "").lower() == name.lower()]
                    result = process(work / name, row, mine, own_template, out, word)
                except Exception as error:  # one bad folder must not stop the other 99
                    (out / f"{name} - error.txt").write_text(traceback.format_exc(), encoding="utf-8")
                    result = Result(name, row.get("doc_no", ""), "Not made", findings=[Finding(f"Stopped by an error: {error}")])
            results.append(result)
            log(f"[{i}/{len(rows)}] {name}: {result.status}")
    finally:
        if own:
            word.__exit__()
    listed = set(folders)
    extra = [d.name for d in sorted(work.iterdir()) if d.is_dir() and d.name.lower() not in listed | {"output", "templates"}]
    write_summary(out, results, extra)
    working = out / "working"
    if working.is_dir() and not any(working.iterdir()):
        working.rmdir()
    return out, results


def write_summary(out: Path, results: list[Result], extra: list[str]):
    book = Workbook()
    sheet = book.active
    sheet.title = "Summary"
    _table(sheet, ["folder", "document", "status", "to check", "base plates", "PDF"],
           [[r.folder, r.doc_no, r.status, sum(f.review for f in r.findings), r.statement, r.pdf.name if r.pdf else ""] for r in results])
    for n, r in enumerate(results, 2):
        if r.pdf:
            cell = sheet.cell(n, 6)
            cell.hyperlink, cell.style = f"{r.status}/{r.pdf.name if r.pdf.is_absolute() else r.pdf.as_posix()}", "Hyperlink"
        colour = {READY: "C6EFCE", REVIEW: "FFEB9C"}.get(r.status, "FFC7CE")
        sheet.cell(n, 3).fill = PatternFill("solid", fgColor=colour)
    rows = [[r.folder, "check" if f.review else "note", f.message] for r in results for f in r.findings]
    rows += [[name, "note", "Folder is not listed in reports.xlsx, so no report was made."] for name in extra]
    _table(book.create_sheet("Findings"), ["folder", "type", "finding"], rows)
    book.save(out / "summary.xlsx")
