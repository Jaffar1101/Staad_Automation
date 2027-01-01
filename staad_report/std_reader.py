"""Reads a STAAD.Pro input file (.std): job details, supports, load cases and combinations."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .model import number_list


@dataclass
class StaadModel:
    job: dict[str, str] = field(default_factory=dict)
    units: str = ""
    supports: dict[int, str] = field(default_factory=dict)
    loads: dict[str, str] = field(default_factory=dict)
    combinations: dict[str, str] = field(default_factory=dict)


def _lines(text: str):
    """Yields commands with '*' comments dropped and '-' continuation lines joined."""
    held = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        line = f"{held} {line}".strip()
        held = ""
        if re.search(r"(^|\s)-$", line):
            held = line[:-1].rstrip()
            continue
        yield line
    if held:
        yield held


def read_std(path) -> StaadModel:
    model = StaadModel()
    in_supports = in_job = False
    for line in _lines(Path(path).read_text(encoding="utf-8", errors="replace")):
        upper = line.upper()
        if upper.startswith("START JOB"):
            in_job = True
        elif upper.startswith("END JOB"):
            in_job = False
        elif in_job:
            m = re.match(r"(JOB \w+|ENGINEER \w+|CHECKER \w+)\s+(.*)", line, re.I)
            if m:
                model.job[m[1].upper()] = m[2].strip()
        elif re.fullmatch(r"SUPPORTS?", upper):
            in_supports = True
        elif in_supports and line[0].isdigit():
            kind = re.search(r"\b(FIXED|PINNED|ENFORCED)\b.*", upper)
            for node in number_list(line):
                model.supports[node] = kind[0] if kind else "OTHER"
        else:
            in_supports = False
            if upper.startswith("UNIT ") and not model.units:
                model.units = upper[5:].strip()
            elif m := re.match(r"LOAD COMB(?:INATION)?\s+(?:SRSS\s+|ABS\s+)?(\d+)\s*(.*)", line, re.I):
                model.combinations[m[1]] = m[2].strip()
            elif m := re.match(r"LOAD\s+(R?\d+)\b(.*)", line, re.I):
                title = re.search(r"TITLE\s+(.*)", m[2], re.I)
                model.loads[m[1]] = (title[1] if title else m[2]).strip()
    return model
