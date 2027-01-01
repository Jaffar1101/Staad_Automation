# STAAD foundation report automation

Makes foundation calculation reports (Word + PDF) in a fixed format from STAAD files and drawings.
Use it as an app in your browser, or as a batch run from an Excel list. It runs on your own PC and uses no AI, so there is no cost per report. In a test, 100 made-up reports took about 2½ minutes.

**Guide:** open `docs/index.html`, or the GitHub page if it is switched on.

## Start
1. Needs Windows, Microsoft Word and [Python 3.11+](https://www.python.org/downloads/) (tick "Add to PATH").
2. Download this repo (Code > Download ZIP) and unzip it somewhere short, such as `C:\Reports`.
3. Double-click `Run Demo.bat`. It makes two example reports: one complete, one with deliberate mistakes.
4. Double-click `Start App.bat`. The app opens in your browser. Keep the black window open while you use it.

## The app
1. Add a report and drop in its files, or choose "Add many from a folder" to add one report per folder.
2. Check the values it read. Change any of them; missing ones are highlighted.
3. Press "Make the report", then download the PDF and Word files. "Make all reports" does every one.

Use "Change Word template" once to add your own format. Reports are kept in `work\app`.
The app only answers on this PC and sends nothing to the internet. It is not a public web site.

## Without the app
`Run Reports.bat` makes reports from a list in `work\reports.xlsx`. The first run creates that file.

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
