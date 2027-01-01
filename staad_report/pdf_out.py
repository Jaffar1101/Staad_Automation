"""Turns the filled Word file into the final PDF, using Word itself so the format is exact."""
from __future__ import annotations

import gc
import re
import shutil
import tempfile
import threading
from pathlib import Path

from pypdf import PdfReader, PdfWriter

LINE = re.compile(r"Annexure (\w), page (\d+) of \d+: see the PDF")


class WordPdf:
    """A private, hidden copy of Word. Windows the user has open are never touched."""

    def __init__(self, timeout=120):
        self.timeout, self.app, self.pid = timeout, None, None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._stop()

    def _start(self):
        import pythoncom
        import win32com.client
        import win32process
        pythoncom.CoInitialize()  # needed once in every thread that uses Word; repeating it is harmless
        before = set(win32process.EnumProcesses())
        self.app = win32com.client.DispatchEx("Word.Application")
        self.app.Visible = False
        self.app.DisplayAlerts = 0
        self.app.AutomationSecurity = 3  # macros off
        blank = self.app.Documents.Add(Visible=False)
        pid = win32process.GetWindowThreadProcessId(blank.Windows(1).Hwnd)[1]
        self.pid = pid if pid not in before else None  # never end a Word we did not start
        blank.Close(False)

    def _stop(self):
        app, self.app, self.pid = self.app, None, None
        if app is not None:
            try:
                app.Quit(False)
            except Exception:
                pass  # already gone
            del app
            gc.collect()

    def _kill(self):
        """A hidden dialog would block for ever, so our own Word is ended and the report retried."""
        import win32api
        import win32con
        if self.pid:
            handle = win32api.OpenProcess(win32con.PROCESS_TERMINATE, False, self.pid)
            win32api.TerminateProcess(handle, 1)
            win32api.CloseHandle(handle)

    def export(self, docx: Path, pdf: Path):
        """Updates the contents page in `docx` and writes `pdf`."""
        for attempt in (1, 2):
            try:
                if self.app is None:
                    self._start()
                timer = threading.Timer(self.timeout, self._kill)
                timer.start()
                try:
                    self._export(docx, pdf)
                    return
                finally:
                    timer.cancel()
            except Exception as error:
                self._stop()
                if attempt == 2:
                    raise RuntimeError(f"Word could not make the PDF: {error}") from error

    def _export(self, docx: Path, pdf: Path):
        with tempfile.TemporaryDirectory(prefix="rpt") as tmp:  # short path; Word dislikes long ones
            work, made = Path(tmp) / "r.docx", Path(tmp) / "r.pdf"
            shutil.copyfile(docx, work)
            doc = self.app.Documents.Open(FileName=str(work), ConfirmConversions=False, ReadOnly=False,
                                          AddToRecentFiles=False, Visible=False, NoEncodingDialog=True)
            try:
                doc.Repaginate()
                for toc in doc.TablesOfContents:
                    toc.Update()
                doc.Save()
                doc.ExportAsFixedFormat(str(made), 17)
            finally:
                doc.Close(False)
            shutil.copyfile(work, docx)
            shutil.copyfile(made, pdf)


def page_count(pdf) -> int:
    return len(PdfReader(str(pdf)).pages)


def insert_annexures(pdf: Path, annexures: dict[str, Path]):
    """Swaps every 'Annexure X, page n of N' page for the real page, at its original size."""
    readers = {k: PdfReader(str(v)) for k, v in annexures.items()}
    writer, used = PdfWriter(), set()
    for page in PdfReader(str(pdf)).pages:
        m = LINE.search(re.sub(r"\s+", " ", page.extract_text() or ""))
        if m and m[1] in readers:
            writer.add_page(readers[m[1]].pages[int(m[2]) - 1])
            used.add((m[1], int(m[2])))
            if m[2] == "1":
                writer.add_outline_item(title=f"Annexure {m[1]}", page_number=len(writer.pages) - 1)
        else:
            writer.add_page(page)
    expected = {(k, n) for k, r in readers.items() for n in range(1, len(r.pages) + 1)}
    if used != expected:
        raise RuntimeError(f"{len(expected - used)} annexure pages did not reach the PDF")
    part = pdf.with_suffix(".part")
    with open(part, "wb") as f:
        writer.write(f)
    part.replace(pdf)
