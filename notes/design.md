# Batch foundation-report generator: design

**Intent.** Produce about 100 foundation calculation reports a day in one fixed Word/PDF format,
without using AI per report. Anything doubtful goes to a person; nothing is guessed.

## Approaches considered
1. **Windows tool, GitHub for code and guide page (chosen).** Uses installed Word, so the format is exact.
2. Browser-only app on GitHub Pages. No install, but no Word, so no faithful PDF.
3. AI per report. Costs tokens every time and can vary between runs. Rejected.

## Flow
One folder per report + one `reports.xlsx` -> read -> compare/check -> fill Word template -> PDF with annexures
-> `Ready for engineer` or `Needs review`, plus `summary.xlsx`.

## Sources
| Value | Source |
|---|---|
| Supports, load cases | STAAD.Pro `.std` |
| Footing and pedestal sizes, provided bars | STAAD Foundation `.sfa` (isolated: `IsoFootOutputGrpDetails`; combined: `CCombinedFoot*`) |
| Base plate size, number, bolts | Drawings: `.dxf` or text PDF |
| Required steel, BOF, anything unreadable | `Typed values` sheet, recorded as typed |
| Any other text in the template | Any column of `reports.xlsx`; the heading is the placeholder name |
| Annexures | `Annexure A*.pdf` ... `Annexure D*.pdf` |

## `.sfa` facts found on real example files
- SQLite. `Footing*` and all bar spacings are mm although the unit column says `in`.
- `PedLength/PedWidth/PedHeight` are inches. `PedHeight` includes the footing thickness.
- When a design is not done, fields hold garbage (-842150451, -6.27e66). Trust only `Is...DesignDone = 1`.
- Pedestal main bar size can be 0. Required steel is not stored. Both must be typed in.
- "Main"/"Sec" direction is not proven on a non-square footing: flag when the two differ.

- Combined footings: length = left overhang + mid span + right overhang. Main bars run along the length
  (proven from the stored spacing: (1650-100-12)/10 = 153.8). `PedHt` here excludes the footing thickness.

## Rules
- Missing value -> `TO CONFIRM` in the report and a finding. Typed values win, and are listed.
- One bad folder never stops the batch.
- The repo is public: no client template, reports, drawings or STAAD files are committed.

## Not included
Engineering design or approval, OCR of scanned drawings, DWG reading (save as DXF), mat and pile foundations.

## Web app
- Flask + waitress on 127.0.0.1. Local, not hosted: it needs Word for the exact format, and the files are confidential.
- Same engine as the batch run (`read_folder`, `prepare`, `process`), so both give the same report.
- Each report is a folder in `work/app`: files, `report.json` (details, typed values), `Reports/<time>/`. Nothing made is overwritten; deleted things go to `_deleted`.
- Only requests with a local Host and the app's own header can change anything, so other web sites cannot reach it.
- One worker thread drives Word.
