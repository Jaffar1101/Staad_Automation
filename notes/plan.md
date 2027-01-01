# Implementation plan

Spec: `notes/design.md`. Stack: Python 3.11+, python-docx, lxml, openpyxl, ezdxf, pdfplumber, pypdf, pywin32, pytest.

| # | File | Interface | Proven by |
|---|---|---|---|
| 1 | `std_reader.py` | `read_std(path) -> StaadModel` | continuation lines, `TO/BY`, comments, `INC` supports |
| 2 | `sfa_reader.py` | `read_sfa(path) -> FoundationModel` | unit traps, garbage rows, grouping into F1/PD1 |
| 3 | `drawing_reader.py` | `read_drawing(path) -> DrawingData` | schedule in DXF and PDF, scanned PDF, no double count |
| 4 | `checks.py` | `run_checks(report) -> list[Finding]` | every mismatch type, clean report gives none |
| 5 | `docx_fill.py` | `fill(template, out, scalars, lists)` | split tokens, repeated rows, headers, text boxes |
| 6 | `pdf_out.py` | `WordPdf.export`, `insert_annexures` | page order, annexure sizes kept |
| 7 | `batch.py`, `__main__.py` | `run_batch(work) -> list[Result]` | bad folder does not stop the rest |
| 8 | `demo.py`, `docs/index.html`, `Run Reports.bat` | made-up demo | full run to PDF |

## Review focus
Scanned PDF; quantity stated twice across sheets; STAAD Foundation design not run; missing annexure; duplicate folder row.
