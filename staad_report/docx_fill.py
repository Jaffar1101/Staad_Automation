"""Fills a Word template.

  {{doc_no}}            single value, anywhere: text, tables, text boxes, headers, footers
  {{footings.tag}}      table row(s) repeated for every item in that list
  {{annexure:A}}        on a line of its own: replaced by one page per annexure page
  {{image:location}}    as a picture's alt text: the picture is swapped
  {{overlay:location}}  as a shape's alt text: the shape is removed when the picture is swapped
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image

TOKEN = re.compile(r"\{\{\s*([A-Za-z_]\w*)(?:\.(\w+))?\s*\}\}")
ANNEXURE = re.compile(r"\{\{\s*annexure:(\w)\s*\}\}", re.I)
MISSING = "TO CONFIRM"


def annexure_line(letter: str, page: int, total: int) -> str:
    return f"Annexure {letter}, page {page} of {total}: see the PDF"


def _texts(p):
    return [t for t in p.iter(qn("w:t")) if next(t.iterancestors(qn("w:p"))) is p]


def _replace(p, lookup):
    """Replaces tokens even when Word has split them over several runs."""
    texts = _texts(p)
    full = "".join(t.text or "" for t in texts)
    for m in reversed(list(TOKEN.finditer(full))):
        value = lookup(m[1], m[2])
        pos, first = 0, True
        for t in texts:
            s = t.text or ""
            a, b = max(m.start() - pos, 0), min(m.end() - pos, len(s))
            pos += len(s)
            if a >= b:
                continue
            t.text = s[:a] + ((MISSING if value in (None, "") else str(value)) if first else "") + s[b:]
            t.set(qn("xml:space"), "preserve")
            if first and value in (None, ""):
                _highlight(t.getparent())
            first = False


def _highlight(run):
    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        run.insert(0, rpr)
    for old in rpr.findall(qn("w:highlight")):
        rpr.remove(old)
    mark = OxmlElement("w:highlight")
    mark.set(qn("w:val"), "yellow")
    later = {qn(f"w:{n}") for n in ("u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs", "em", "lang",
                                    "eastAsianLayout", "specVanish", "oMath", "rPrChange")}
    at = next((i for i, e in enumerate(rpr) if e.tag in later), len(rpr))
    rpr.insert(at, mark)


def _list_of(row) -> str | None:
    text = "".join(t.text or "" for t in row.iter(qn("w:t")))
    return next((m[1] for m in TOKEN.finditer(text) if m[2]), None)


def _repeat_rows(root, lists, missing):
    for table in list(root.iter(qn("w:tbl"))):
        rows, i = table.findall(qn("w:tr")), 0
        while i < len(rows):
            name = _list_of(rows[i])
            if not name:
                i += 1
                continue
            block = [rows[i]]
            while i + len(block) < len(rows) and _list_of(rows[i + len(block)]) == name:
                block.append(rows[i + len(block)])
            at = list(table).index(block[0])
            for item in lists.get(name) or [{}]:
                def lookup(_, key, item=item):
                    value = item.get(key)
                    if value in (None, ""):
                        missing.append((name, item.get("tag", ""), key))
                    return value
                for row in block:
                    new = copy.deepcopy(row)
                    for p in new.iter(qn("w:p")):
                        _replace(p, lookup)
                    table.insert(at, new)
                    at += 1
            for row in block:
                table.remove(row)
            i += len(block)


def _annexures(root, pages: dict[str, int]):
    for p in list(root.iter(qn("w:p"))):
        m = ANNEXURE.search("".join(t.text or "" for t in _texts(p)))
        if not m:
            continue
        letter, parent = m[1].upper(), p.getparent()
        total = pages.get(letter, 0)
        for n in range(1, total + 1):
            new, ppr, brk = OxmlElement("w:p"), OxmlElement("w:pPr"), OxmlElement("w:pageBreakBefore")
            run, text = OxmlElement("w:r"), OxmlElement("w:t")
            text.text = annexure_line(letter, n, total)
            ppr.append(brk), new.append(ppr), run.append(text), new.append(run)
            p.addprevious(new)
        parent.remove(p)


def _images(part, root, images: dict[str, Path]):
    for prop in [e for e in root.iter() if isinstance(e.tag, str) and e.tag.endswith("}docPr")]:
        m = re.search(r"\{\{\s*(image|overlay):(\w+)\s*\}\}", prop.get("descr") or "")
        if not m:
            continue
        prop.set("descr", "")
        path = images.get(m[2])
        if not path:
            continue
        frame = prop.getparent()
        if m[1] == "overlay":
            run = next(frame.iterancestors(qn("w:r")))
            run.getparent().remove(run)
            continue
        blip = next(e for e in frame.iter() if e.tag.endswith("}blip"))
        rid, _ = part.get_or_add_image(str(path))
        blip.set(qn("r:embed"), rid)
        for crop in [e for e in frame.iter() if e.tag.endswith("}srcRect")]:
            crop.getparent().remove(crop)
        with Image.open(path) as im:
            w, h = im.size
        extent = frame.find(qn("wp:extent"))
        scale = min(int(extent.get("cx")) / w, int(extent.get("cy")) / h)
        for e in [extent] + [e for e in frame.iter(qn("a:ext")) if e.get("cx")]:
            e.set("cx", str(int(w * scale))), e.set("cy", str(int(h * scale)))


def template_needs(template) -> tuple[set[str], set[str]]:
    """Annexure letters and picture names that a template asks for."""
    doc = Document(str(template))
    text = "\n".join(t.text or "" for t in doc.element.body.iter(qn("w:t")))
    descr = " ".join(e.get("descr") or "" for e in doc.element.body.iter() if str(e.tag).endswith("}docPr"))
    return {m.upper() for m in ANNEXURE.findall(text)}, set(re.findall(r"\{\{\s*image:(\w+)", descr))


def _parts(doc):
    parts = {id(doc.part): doc.part}
    for rel in doc.part.rels.values():
        if not rel.is_external and rel.reltype.rsplit("/", 1)[-1] in ("header", "footer"):
            parts[id(rel.target_part)] = rel.target_part
    return list(parts.values())


def template_fields(template) -> list[str]:
    """Names of the single values a template asks for, in reading order."""
    names = []
    for part in _parts(Document(str(template))):
        for p in part.element.iter(qn("w:p")):
            names += [m[1] for m in TOKEN.finditer("".join(t.text or "" for t in _texts(p))) if not m[2]]
    return list(dict.fromkeys(names))


def fill(template, out, scalars: dict, lists: dict[str, list[dict]], annexure_pages=None, images=None):
    """Writes `out`; returns [(list name or '', item tag, field)] for every value that was missing."""
    doc, missing = Document(str(template)), []

    def scalar(name, _):
        value = scalars.get(name)
        if value in (None, ""):
            missing.append(("", "", name))
        return value

    for part in _parts(doc):
        root = part.element
        _images(part, root, images or {})
        _repeat_rows(root, lists, missing)
        _annexures(root, annexure_pages or {})
        for p in root.iter(qn("w:p")):
            _replace(p, scalar)
    doc.core_properties.title = str(scalars.get("doc_no") or "")
    doc.save(str(out))
    return list(dict.fromkeys(missing))
