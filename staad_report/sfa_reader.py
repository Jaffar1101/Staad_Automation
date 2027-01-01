"""Reads results from a STAAD Foundation Advanced project (.sfa, an SQLite file).

Unit traps, found by comparing real example files (see notes/design.md):
  * footing sizes and every bar spacing are mm, although the unit column says "in";
  * pedestal sizes are inches, although nothing warns that they differ;
  * isolated pedestal height includes the footing thickness, combined does not;
  * results of a design that was not run are garbage, so the "done" flag decides.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .model import Bar, Finding, Footing, Pedestal, number_list

INCH = 25.4


@dataclass
class FoundationModel:
    footings: list[Footing] = field(default_factory=list)
    pedestals: list[Pedestal] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _rows(con, table: str) -> list[dict]:
    try:
        cur = con.execute(f"select * from [{table}]")
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):
            return []
        raise
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur]


def _sane(value, low, high):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if low <= value <= high else None


def _bar(dia, spacing) -> Bar | None:
    dia, spacing = _sane(dia, 5, 50), _sane(spacing, 20, 1000)
    return Bar(round(dia), spacing) if dia and spacing else None


def _mm(value) -> float | None:
    value = _sane(value, 50, 100_000)
    return round(value, 1) if value else None


def _ped_mm(inches) -> float | None:
    value = _sane(inches, 1, 2000)
    return round(value * INCH, 1) if value else None


class _Builder:
    """Gives identical footings one tag (F1, F2...) and identical pedestals one tag (PD1...)."""

    def __init__(self):
        self.footings: dict[tuple, Footing] = {}
        self.pedestals: dict[tuple, Pedestal] = {}

    def add(self, x, z, thk, bars: dict, peds: list[dict]):
        bars = {k: v for k, v in bars.items() if v}
        ped_keys = [tuple(p.get(k) for k in ("x", "z", "height", "bar_count", "bar_dia", "tie_dia", "tie_spacing"))
                    for p in peds]
        key = (x, z, thk, tuple(sorted((k, str(v)) for k, v in bars.items())), tuple(ped_keys))
        if key in self.footings:
            self.footings[key].count += 1
        else:
            self.footings[key] = Footing(f"F{len(self.footings) + 1}", x, z, thk, bars)
        footing = self.footings[key]
        for ped_key, ped in zip(ped_keys, peds):
            if ped_key in self.pedestals:
                self.pedestals[ped_key].count += 1
            else:
                self.pedestals[ped_key] = Pedestal(f"PD{len(self.pedestals) + 1}", **ped)
            tag = self.pedestals[ped_key].tag
            if tag not in footing.pedestals:
                footing.pedestals.append(tag)
            if footing.tag not in self.pedestals[ped_key].footings:
                self.pedestals[ped_key].footings.append(footing.tag)


def _isolated(con, build: _Builder, notes: list[Finding], nodes: dict):
    for r in _rows(con, "IsoFootOutputGrpDetails"):
        supports = number_list(r["SupportList"])
        name = f"Footing at support {r['SupportList']}"
        if r["IsFootingDesignDone"] != 1:
            notes.append(Finding(f"{name}: the footing design has not been run in STAAD Foundation."))
            continue
        x, z, thk = _mm(r["FootingLength"]), _mm(r["FootingWidth"]), _mm(r["FootingHeight"])
        main = _bar(r["MainReinfoBarNo"], r["MainReinfoBarSpacing"])
        sec = _bar(r["SecReinfoBarNo"], r["SecReinfoBarSpacing"])
        if str(main) != str(sec):
            notes.append(Finding(f"{name}: bottom bars differ by direction ({main} / {sec}). "
                                 "Confirm which one runs along X."))
        bars = {"bot_x": main, "bot_z": sec,
                "top_x": _bar(r["TopXReinfoBarNo"], r["TopXReinfoBarSpacing"]),
                "top_z": _bar(r["TopZReinfoBarNo"], r["TopZReinfoBarSpacing"])}
        for support in supports or [None]:
            node = nodes.get(support, {})
            peds = []
            if r["IsPedDesignDone"] == 1:
                total = _ped_mm(r["PedHeight"])
                peds = [dict(x=_ped_mm(r["PedLength"]), z=_ped_mm(r["PedWidth"]),
                             height=round(total - thk, 1) if total and thk and total > thk else None,
                             bar_count=_count(r["NoOfMainReinfoBarPed"]), bar_dia=_dia(r["MainReinfoBarNoPed"]),
                             tie_dia=_dia(r["TransReinfoBarNo"]), tie_spacing=_spacing(r["TransReinfoBarSpacing"]))]
            elif node.get("IsPed") == 1:
                notes.append(Finding(f"{name}: the pedestal design has not been run in STAAD Foundation."))
                peds = [dict(x=_ped_mm(node["PedDepth"]), z=_ped_mm(node["PedWidth"]),
                             height=_ped_mm(node["PedHeight"]))]
            build.add(x, z, thk, bars, peds)


def _combined(con, build: _Builder, notes: list[Finding], nodes: dict):
    key = lambda r, k: (r["JobID"], r[k])
    reinf, sizes, assigned = {}, {}, {}
    for r in _rows(con, "CCombinedFootPedReinf"):
        reinf[key(r, "CombinedID"), r["PedestalID"]] = r
    for r in _rows(con, "CCombinedFootPedData"):
        sizes.setdefault(key(r, "CombinedID"), []).append(r)
    for r in _rows(con, "JobNodeArrangeTable"):
        assigned[key(r, "CombinedFootID")] = number_list(r["NodeAssigned"])
    for r in _rows(con, "CCombinedFootOutputDetails"):
        ident = key(r, "FootingID")
        name = f"Combined footing {r['FootingID']} ({r['JobName']})"
        if r["IsFootingDesignDone"] != 1:
            notes.append(Finding(f"{name}: the footing design has not been run in STAAD Foundation."))
            continue
        length = _mm(sum(_sane(r[k], 0, 100_000) or 0 for k in ("LeftOverhang", "MidSpan", "RightOverhang")))
        width, thk = _mm(r["FootingWidth"]), _mm(r["FootingDepth"])
        along = {"top": _bar(r["TopMainReinfoBarNo"], r["TopMainReinfoBarSpacing"]),
                 "bot": _bar(r["BotMainReinfoBarNo"], r["BotMainReinfoBarSpacing"])}
        across = {"top": _bar(r["TopZReinfoBarNo"], r["TopZReinfoBarSpacing"]),
                  "bot": _bar(r["DisReinfoBarNo"], r["DisReinfoBarSpacing"])}
        points = [nodes[n] for n in assigned.get(ident, []) if n in nodes]
        spread = lambda c: max((p[c] for p in points), default=0) - min((p[c] for p in points), default=0)
        on_z = spread("ZCoor") > spread("XCoor")
        if points and min(spread("ZCoor"), spread("XCoor")) > 1:
            notes.append(Finding(f"{name}: the columns are not in line with X or Z. Confirm the footing directions."))
        l, w = ("z", "x") if on_z else ("x", "z")
        bars = {f"top_{l}": along["top"], f"bot_{l}": along["bot"], f"top_{w}": across["top"], f"bot_{w}": across["bot"]}
        peds = []
        for p in sizes.get(ident, []):
            steel = reinf.get((ident, p["PedestalID"]), {}) if r["IsPedDesignDone"] == 1 else {}
            peds.append(dict(x=_ped_mm(p["PedLength"]), z=_ped_mm(p["PedWidth"]), height=_ped_mm(p["PedHt"]),
                             bar_count=_count(steel.get("NoOfMainReinfoBarPed")),
                             bar_dia=_dia(steel.get("MainReinfoBarNoPed")),
                             tie_dia=_dia(steel.get("TransReinfoBarNo")),
                             tie_spacing=_spacing(steel.get("TransReinfoBarSpacing"))))
        if peds and r["IsPedDesignDone"] != 1:
            notes.append(Finding(f"{name}: the pedestal design has not been run in STAAD Foundation."))
        build.add(*((width, length) if on_z else (length, width)), thk, bars, peds)


def _dia(v):
    v = _sane(v, 5, 50)
    return round(v) if v else None


def _count(v):
    v = _sane(v, 4, 400)
    return round(v) if v else None


def _spacing(v):
    return _sane(v, 20, 1000)


def read_sfa(path) -> FoundationModel:
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    con.text_factory = lambda b: b.decode("utf-8", "replace")
    try:
        build, notes = _Builder(), []
        nodes = {r["NodeID"]: r for r in _rows(con, "NodeGeometry")}
        _isolated(con, build, notes, nodes)
        _combined(con, build, notes, nodes)
    finally:
        con.close()
    if not build.footings and not notes:
        notes.append(Finding(f"{Path(path).name}: no isolated or combined footing results found. "
                             "Run the design in STAAD Foundation and save, or type the values in."))
    return FoundationModel(list(build.footings.values()), list(build.pedestals.values()), list(dict.fromkeys(notes)))
