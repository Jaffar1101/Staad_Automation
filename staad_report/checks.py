"""Compares the sources with each other. Nothing here changes a value."""
from __future__ import annotations

from .model import FACES, Finding

FACE_NAMES = {"top_x": "top X", "top_z": "top Z", "bot_x": "bottom X", "bot_z": "bottom Z"}


def run_checks(staad, footings, pedestals, plates) -> list[Finding]:
    out: list[Finding] = []
    add = lambda text, review=True: out.append(Finding(text, review))
    n_ped = sum(p.count for p in pedestals)

    if staad is None:
        add("No STAAD.Pro file (.std) in the folder, so the number of supports could not be cross-checked.")
    elif not staad.supports:
        add("The STAAD.Pro file has no supports.")
    elif n_ped and len(staad.supports) != n_ped:
        add(f"STAAD.Pro has {len(staad.supports)} supports but STAAD Foundation has {n_ped} pedestals.")

    if not plates:
        add("No base plates were found in the drawings. Type them in.")
    elif all(p.count for p in plates):
        n = sum(p.count for p in plates)
        if n_ped and n != n_ped:
            add(f"The drawings show {n} base plates but there are {n_ped} pedestals.")
        elif not n_ped and staad and staad.supports and n != len(staad.supports):
            add(f"The drawings show {n} base plates but STAAD.Pro has {len(staad.supports)} supports.")

    by_tag = {p.tag: p for p in pedestals}
    for plate in plates:
        ped = by_tag.get(plate.pedestal)
        if plate.pedestal and not ped and pedestals:
            add(f"Base plate {plate.mark} is for pedestal {plate.pedestal}, which is not in STAAD Foundation.")
        elif not plate.pedestal and len(pedestals) > 1:
            add(f"Base plate {plate.mark}: cannot tell which pedestal it sits on.")
        elif ped:
            if plate.count and plate.count != ped.count:
                add(f"Base plate {plate.mark} has {plate.count} nos but pedestal {ped.tag} has {ped.count}.")
            if plate.length and ped.x and ped.z:
                fits = lambda a, b: a <= ped.x and b <= ped.z
                if not (fits(plate.length, plate.width) or fits(plate.width, plate.length)):
                    add(f"Base plate {plate.mark} ({plate.size}) is larger than pedestal {ped.tag} ({ped.x:g} X {ped.z:g}).")

    for f in footings:
        for face in FACES:
            bar, need = f.bars.get(face), f.required.get(face)
            if bar and need and bar.area_per_m < need:
                add(f"{f.tag} {FACE_NAMES[face]}: {bar} gives {bar.area_per_m:.0f} mm2/m, less than the {need:.0f} required.")
    for p in pedestals:
        pct = p.steel_percent
        if pct is not None and pct < 0.8:
            add(f"{p.tag}: main steel is {pct:.2f}%. IS 456 asks for 0.8% in columns (0.15% is allowed only for a pedestal).")
        elif pct is not None and pct > 6:
            add(f"{p.tag}: main steel is {pct:.2f}%, above the IS 456 limit of 6%.")
    return out


def base_plate_statement(plates) -> str:
    if not plates:
        return "Base plates: none found."
    known = [p.count for p in plates]
    total = f"{sum(known)} in total" if all(known) else "total not confirmed"
    parts = []
    for p in plates:
        size = (p.size or "size not found") + (f" X {p.thickness:g}" if p.thickness else "")
        bolts = f", {p.bolts_each} x M{p.bolt_dia or '?'} bolts each ({p.total_bolts or '?'} bolts)" if p.bolts_each else ""
        parts.append(f"{p.mark}: {p.count or '?'} nos, {size} mm{bolts}, from {p.source or 'typed values'}")
    return f"Base plates: {total}. " + "; ".join(parts) + "."
