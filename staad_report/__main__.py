"""python -m staad_report [app | run | demo | new] [--work FOLDER] [--template FILE]"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(prog="staad_report", description="Makes foundation reports from STAAD files and drawings.")
    ap.add_argument("action", nargs="?", choices=("app", "run", "demo", "new"), default="run")
    ap.add_argument("--work", type=Path, default=ROOT / "work", help="folder with reports.xlsx and one folder per report")
    ap.add_argument("--template", type=Path, help="Word template (default: work/templates/template.docx)")
    ap.add_argument("--open", action="store_true", help="open the results when finished")
    ap.add_argument("--port", type=int, default=8765, help="port for the app")
    args = ap.parse_args()

    if args.action == "app":
        from .app import serve
        serve(args.work.resolve(), ROOT, args.port, args.open)
        return 0

    from .batch import READY, create_workbook, run_batch
    work = args.work
    template = args.template or work / "templates" / "template.docx"
    if args.action == "demo":
        from .demo import make_demo
        work = args.work if args.work != ROOT / "work" else ROOT / "work" / "demo"
        template = ROOT / "template" / "demo_template.docx"
        make_demo(work, template)
    book = work / "reports.xlsx"
    if args.action == "new" or not book.exists():
        work.mkdir(parents=True, exist_ok=True)
        (work / "templates").mkdir(exist_ok=True)
        if book.exists():
            print(f"{book} already exists and was left alone.")
            return 1
        create_workbook(book)
        print(f"Created {book}\nFill in one row per report, put the files in folders beside it, then run this again.")
        if args.open:
            os.startfile(work)
        return 0
    if not template.is_file():
        print(f"Word template not found: {template}")
        return 1
    start = time.time()
    try:
        out, results = run_batch(work, template)
    except PermissionError as error:
        print(f"A file is open in another program. Close it and run again: {error.filename}")
        return 1
    ready = sum(r.status == READY for r in results)
    print(f"\n{len(results)} reports in {time.time() - start:.0f} s: {ready} ready for the engineer, {len(results) - ready} to look at.")
    print(f"Summary: {out / 'summary.xlsx'}")
    if args.open:
        os.startfile(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
