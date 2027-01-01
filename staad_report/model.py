"""Data shared by the readers, the checks and the report writer. All lengths are mm."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Bar:
    dia: int
    spacing: float

    @property
    def area_per_m(self) -> float:
        return math.pi / 4 * self.dia**2 * 1000 / self.spacing

    def __str__(self) -> str:
        # Rounded down, so the report never shows less steel than was designed.
        return f"Y{self.dia}@{math.floor(self.spacing + 1e-6)}mmC/C"


def parse_bar(text) -> Bar | None:
    m = re.search(r"[YT]?\s*(\d{1,2})\s*@\s*(\d+(?:\.\d+)?)", str(text), re.I)
    return Bar(int(m[1]), float(m[2])) if m and int(m[1]) and float(m[2]) else None


FACES = ("top_x", "top_z", "bot_x", "bot_z")


@dataclass
class Footing:
    tag: str
    x: float | None
    z: float | None
    thickness: float | None
    bars: dict[str, Bar] = field(default_factory=dict)
    required: dict[str, float] = field(default_factory=dict)  # mm2/m
    bof: float | None = None  # m
    count: int = 1
    pedestals: list[str] = field(default_factory=list)


@dataclass
class Pedestal:
    tag: str
    x: float | None
    z: float | None
    height: float | None
    count: int = 1
    bar_count: int | None = None
    bar_dia: int | None = None
    tie_dia: int | None = None
    tie_spacing: float | None = None
    footings: list[str] = field(default_factory=list)

    @property
    def steel_percent(self) -> float | None:
        if not (self.bar_count and self.bar_dia and self.x and self.z):
            return None
        return 100 * self.bar_count * math.pi / 4 * self.bar_dia**2 / (self.x * self.z)


@dataclass
class BasePlate:
    mark: str
    length: float | None = None
    width: float | None = None
    thickness: float | None = None
    count: int | None = None
    bolts_each: int | None = None
    bolt_dia: int | None = None
    bolt_grade: str | None = None
    pedestal: str | None = None
    source: str = ""

    @property
    def size(self) -> str | None:
        if not (self.length and self.width):
            return None
        return f"{self.length:g} X {self.width:g}"

    @property
    def total_bolts(self) -> int | None:
        return self.count * self.bolts_each if self.count and self.bolts_each else None


@dataclass(frozen=True)
class Finding:
    """review=True sends the report to 'Needs review'; otherwise it is only a note."""
    message: str
    review: bool = True


def number_list(text) -> list[int]:
    """'1 To 3 7' -> [1, 2, 3, 7]. Also handles STAAD's 'BY' step."""
    tokens = str(text).replace(",", " ").upper().split()
    out: list[int] = []
    i = 0
    while i < len(tokens):
        if tokens[i] == "TO" and out and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            end, step = int(tokens[i + 1]), 1
            i += 2
            if i + 1 < len(tokens) and tokens[i] == "BY" and tokens[i + 1].isdigit():
                step = int(tokens[i + 1]) or 1
                i += 2
            out.extend(range(out[-1] + step, end + 1, step))
        elif tokens[i].isdigit():
            out.append(int(tokens[i]))
            i += 1
        else:
            break
    return list(dict.fromkeys(out))
