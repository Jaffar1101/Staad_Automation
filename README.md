# STAAD foundation report automation

Makes foundation calculation reports (Word + PDF) in a fixed format from STAAD files and drawings.
It runs on your own PC and uses no AI, so there is no cost per report. In a test, 100 made-up reports took about 2½ minutes.

**Guide:** open `docs/index.html`, or the GitHub page if it is switched on.

## Start
1. Needs Windows, Microsoft Word and [Python 3.11+](https://www.python.org/downloads/) (tick "Add to PATH").
2. Download this repo (Code > Download ZIP) and unzip it somewhere short, such as `C:\Reports`.
3. Double-click `Run Demo.bat`. It makes two example reports: one complete, one with deliberate mistakes.
4. Double-click `Run Reports.bat`. The first time, it creates `work\reports.xlsx` for you to fill in.

## What it reads
| From | Values |
|---|---|
| STAAD.Pro `.std` | supports, used to cross-check counts |
| STAAD Foundation `.sfa` | isolated and combined footing sizes, bars, pedestals |
| Drawings `.dxf` or CAD-made `.pdf` | base plate size, number and bolts |
| `reports.xlsx` | document details, and any value typed by hand |

Missing or conflicting values are marked `TO CONFIRM` and the report goes to `Needs review`. Nothing is guessed.

## Limits
- It does not design anything. **An engineer must check and approve every report.**
- Required steel is not stored in `.sfa` files, so it must be typed in.
- It cannot read scanned drawings or `.dwg` (save as DXF). Mat and pile foundations are not supported.
- "Ready for engineer" means the files agree with each other, not that the design is right.

## Keep project data private
`work/`, `private/`, and all Word, PDF, Excel, drawing and STAAD files are ignored by git. Do not force-add them: this repo is public.

Tests: `python -m pytest` (needs `pip install pytest`). Design notes: [notes/design.md](notes/design.md).
