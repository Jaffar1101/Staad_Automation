"""The web app's server. It listens on this PC only (127.0.0.1); nothing is sent to the internet."""
from __future__ import annotations

import datetime as dt
import json
import queue
import re
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from .batch import (REVIEW, Result, annexure_letter, prepare, process, read_folder, source_files, write_summary)
from .checks import base_plate_statement
from .docx_fill import template_fields, template_needs
from .model import FACES, Finding
from .pdf_out import WordPdf

KINDS = {".std": "STAAD.Pro", ".sfa": "STAAD Foundation", ".dxf": "Drawing", ".dwg": "Drawing", ".pdf": "Drawing",
         ".png": "Location picture", ".jpg": "Location picture", ".jpeg": "Location picture"}
UNUSED = "Not used - "
OWN = ("doc_no", "structure_name", "structure_tag", "description")  # never copied from the last report
RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


class Problem(Exception):
    """Something the person can fix; shown to them as written."""


def clean_name(text: str) -> str:
    name = re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", str(text))).strip(" .")[:80].strip(" .")
    if not name or name.startswith("_") or name.split(".")[0].lower() in RESERVED:
        raise Problem("Please choose another name.")
    return name


class Store:
    """Each report is a folder: the files, report.json (details and typed values) and Reports/ (what was made)."""

    def __init__(self, root: Path, templates: Path, demo_template: Path):
        self.root, self.templates, self.demo = root, templates, demo_template
        self.lock, self.cache = threading.RLock(), {}
        root.mkdir(parents=True, exist_ok=True)

    def template(self) -> Path:
        own = self.templates / "template.docx"
        return own if own.is_file() else self.demo

    def ids(self) -> list[str]:
        return sorted((d.name for d in self.root.iterdir() if (d / "report.json").is_file() and not d.name.startswith("_")),
                      key=lambda n: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", n)])

    def folder(self, rid: str) -> Path:
        if rid not in self.ids():
            raise Problem("This report no longer exists.")
        return self.root / rid

    def load(self, rid: str) -> dict:
        return json.loads((self.folder(rid) / "report.json").read_text(encoding="utf-8"))

    def save(self, rid: str, data: dict):
        path = self.root / rid / "report.json"
        part = path.with_suffix(".part")
        part.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        part.replace(path)

    def create(self, name: str) -> str:
        with self.lock:
            rid = clean_name(name)
            if (self.root / rid).exists():
                raise Problem(f"There is already a report called {rid}.")
            latest = max((self.root / i / "report.json" for i in self.ids()), key=lambda p: p.stat().st_mtime, default=None)
            details = json.loads(latest.read_text(encoding="utf-8"))["details"] if latest else {}
            details = {k: v for k, v in details.items() if k not in OWN}
            details |= {"rev": "00", "date": dt.date.today().strftime("%d.%m.%Y"), "structure_name": rid}
            details.setdefault("status", "Issued for Approval")
            (self.root / rid).mkdir()
            self.save(rid, {"details": details, "typed": [], "made": None, "changed": True})
            return rid

    def change(self, rid: str, edit):
        with self.lock:
            data = self.load(rid)
            edit(data)
            data["changed"] = True
            self.save(rid, data)

    def discard(self, path: Path):
        """Deleted things are kept in _deleted, so a wrong click loses nothing."""
        bin_ = self.root / "_deleted" / dt.datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")
        bin_.mkdir(parents=True)
        shutil.move(str(path), str(bin_ / path.name))

    def sources(self, rid: str):
        """Reading drawings is the slow part, so it is repeated only when a file changes."""
        folder = self.folder(rid)
        key = tuple((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in source_files(folder))
        if self.cache.get(rid, (None,))[0] != key:
            self.cache[rid] = (key, read_folder(folder))
        return self.cache[rid][1]

    def duplicates(self, rid: str, details: dict) -> list[Finding]:
        number = details.get("doc_no", "").lower()
        same = [i for i in self.ids() if i != rid and number and self.load(i)["details"].get("doc_no", "").lower() == number]
        return [Finding(f"Document number {details['doc_no']} is also used by {', '.join(same)}.")] if same else []


def file_view(path: Path) -> dict:
    unused = path.name.startswith(UNUSED)
    letter = annexure_letter(path.name)
    role = "Not used" if unused else f"Annexure {letter}" if letter and path.suffix.lower() == ".pdf" else KINDS[path.suffix.lower()]
    return dict(name=path.name, role=role, size=path.stat().st_size, pdf=path.suffix.lower() == ".pdf")


def plain_name(name: str) -> str:
    name = name.removeprefix(UNUSED)
    return re.sub(r"^annexure[ _-]*[a-z]\b[ _-]*(?=\S)", "", name, flags=re.I) if Path(name).suffix.lower() == ".pdf" else name


def view(store: Store, rid: str) -> dict:
    data, template = store.load(rid), store.template()
    src = store.sources(rid)
    with tempfile.TemporaryDirectory(prefix="rpt") as tmp:
        now = prepare(src, data["details"], data["typed"], template, Path(tmp) / "r.docx")
    typed = {(t["item"], t["field"]) for t in data["typed"]}
    raw = {getattr(i, "tag", getattr(i, "mark", "")): i for i in (*src.model.footings, *src.model.pedestals, *src.plates)}

    def cell(tag, name, value):
        from_typed = (tag, name) in typed
        return dict(value="" if value is None else f"{value:g}" if isinstance(value, float) else str(value),
                    source="typed" if from_typed else "read" if value not in (None, "") else "missing")

    bar = lambda b: f"Y{b.dia}@{int(b.spacing)}" if b else None
    bof = data["details"].get("bof", "")
    footings = [dict(tag=f.tag, read=f.tag in raw, cells=dict(
        x=cell(f.tag, "x", f.x), z=cell(f.tag, "z", f.z), thickness=cell(f.tag, "thickness", f.thickness),
        bof=cell(f.tag, "bof", f.bof) if f.bof is not None else dict(value=bof, source="typed" if bof else "missing"),
        **{k: cell(f.tag, k, bar(f.bars.get(k))) for k in FACES},
        **{f"req_{k}": cell(f.tag, f"req_{k}", f.required.get(k)) for k in FACES}),
        provided={k: round(f.bars[k].area_per_m) for k in FACES if k in f.bars}, count=f.count) for f in now.footings]
    pedestals = [dict(tag=p.tag, read=p.tag in raw, cells=dict(
        count=cell(p.tag, "count", p.count), x=cell(p.tag, "x", p.x), z=cell(p.tag, "z", p.z), height=cell(p.tag, "height", p.height),
        bars=cell(p.tag, "bars", f"{p.bar_count}-Y{p.bar_dia}" if p.bar_count and p.bar_dia else None),
        ties=cell(p.tag, "ties", f"T{p.tie_dia}@{int(p.tie_spacing)}" if p.tie_dia and p.tie_spacing else None),
        footings=cell(p.tag, "footings", ", ".join(p.footings) or None)),
        percent=round(p.steel_percent, 2) if p.steel_percent else None) for p in now.pedestals]
    plates = [dict(tag=b.mark, read=b.mark in raw, source=b.source, cells=dict(
        count=cell(b.mark, "count", b.count),
        size=cell(b.mark, "size", f"{b.length:g}x{b.width:g}" + (f"x{b.thickness:g}" if b.thickness else "") if b.size else None),
        bolts_each=cell(b.mark, "bolts_each", b.bolts_each), bolt_dia=cell(b.mark, "bolt_dia", b.bolt_dia),
        bolt_grade=cell(b.mark, "bolt_grade", b.bolt_grade or data["details"].get("bolt_grade")),
        pedestal=cell(b.mark, "pedestal", b.pedestal or (now.pedestals[0].tag if len(now.pedestals) == 1 else None))),
        bolts=b.total_bolts) for b in now.plates]
    fields = template_fields(template)
    for extra in ("bof",):
        if extra not in fields:
            fields.append(extra)
    found = store.duplicates(rid, data["details"]) + now.findings
    files = [file_view(p) for p in sorted(store.folder(rid).iterdir()) if p.suffix.lower() in KINDS]
    staad = src.staad
    return dict(id=rid, files=files, fields=fields, details=data["details"], footings=footings, pedestals=pedestals, plates=plates,
                statement=base_plate_statement(now.plates), annexures=sorted(template_needs(template)[0]),
                removed=sorted({t["item"] for t in data["typed"] if t["field"] == "remove"}),
                staad=dict(supports=len(staad.supports), loads=len(staad.loads), combinations=len(staad.combinations),
                           name=staad.job.get("JOB NAME", "")) if staad else None,
                checks=[f.message for f in found if f.review],
                notes=[f.message for f in found if not f.review and not f.message.startswith("Typed value used")],
                made=data["made"], changed=data["changed"])


class Maker:
    """One worker thread makes the reports, because Word can only be driven from one thread."""

    def __init__(self, store: Store, word=WordPdf):
        self.store, self.word, self.jobs, self.todo = store, word, {}, queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, rids):
        for rid in rids:
            if self.jobs.get(rid) not in ("waiting", "making"):
                self.jobs[rid] = "waiting"
                self.todo.put(rid)

    def _run(self):
        while True:
            rid = self.todo.get()
            with self.word() as word:  # Word stays open until the queue is empty
                while rid is not None:
                    self._make(rid, word)
                    try:
                        rid = self.todo.get(timeout=2)
                    except queue.Empty:
                        rid = None

    def _make(self, rid, word):
        self.jobs[rid] = "making"
        try:
            with self.store.lock:
                folder, data, template = self.store.folder(rid), self.store.load(rid), self.store.template()
                src = self.store.sources(rid)
            stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
            n = 1
            while (folder / "Reports" / stamp).exists():
                n += 1
                stamp = f"{stamp.split(' ')[0]} {n}"
            r = process(folder, data["details"], data["typed"], template, folder / "Reports" / stamp, word, src,
                        self.store.duplicates(rid, data["details"]))
            shutil.rmtree(folder / "Reports" / stamp / "working", ignore_errors=True)
            rel = lambda p: p.relative_to(folder).as_posix() if p else None
            with self.store.lock:
                now = self.store.load(rid)
                now["changed"] = any(now[k] != data[k] for k in ("details", "typed"))  # edited while it was being made
                now["made"] = dict(status=r.status, when=dt.datetime.now().strftime("%d.%m.%Y %H:%M"), docx=rel(r.docx), pdf=rel(r.pdf),
                                   statement=r.statement, findings=[[f.message, f.review] for f in r.findings])
                self.store.save(rid, now)
            self.jobs.pop(rid, None)
        except Exception as error:  # the worker must survive any one report
            self.jobs[rid] = f"failed: {error}"


def create_app(root: Path, templates: Path, demo_template: Path, word=WordPdf) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024
    store = Store(root, templates, demo_template)
    maker = Maker(store, word)
    app.extensions["reports"] = (store, maker)
    web = Path(__file__).parent / "web"

    @app.before_request
    def only_this_pc():
        # Stops other web sites open in the same browser from reaching the app.
        host = request.host.rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            abort(403)
        if request.method not in ("GET", "HEAD") and request.headers.get("X-Report-App") != "1":
            abort(403)

    @app.after_request
    def headers(response):
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(Problem)
    def problem(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(PermissionError)
    def busy(error):
        return jsonify(error="A file is open in another program. Close it and try again."), 409

    @app.errorhandler(500)
    def crashed(error):
        cause = getattr(error, "original_exception", None) or error
        return jsonify(error=f"Something went wrong: {cause}"), 500

    @app.get("/")
    def index():
        return send_from_directory(web, "index.html")

    @app.get("/web/<path:name>")
    def asset(name):
        return send_from_directory(web, name)

    @app.get("/api/ping")
    def ping():
        return jsonify(app="staad-report-app")

    @app.get("/api/reports")
    def reports():
        rows = []
        for rid in store.ids():
            d = store.load(rid)
            made = d["made"] or {}
            rows.append(dict(id=rid, details={k: d["details"].get(k, "") for k in ("doc_no", "structure_name", "structure_tag")},
                             status=made.get("status"), changed=d["changed"], when=made.get("when"), pdf=bool(made.get("pdf")),
                             checks=sum(1 for f in made.get("findings", []) if f[1]), statement=made.get("statement", ""),
                             job=maker.jobs.get(rid)))
        t = store.template()
        return jsonify(reports=rows, demo_template=t == store.demo)

    @app.post("/api/reports")
    def new():
        return jsonify(id=store.create((request.json or {}).get("name", "")))

    @app.get("/api/reports/<rid>")
    def one(rid):
        with store.lock:
            return jsonify(**view(store, rid), job=maker.jobs.get(rid))

    @app.delete("/api/reports/<rid>")
    def delete(rid):
        with store.lock:
            store.discard(store.folder(rid))
            store.cache.pop(rid, None)
        return jsonify(ok=True)

    @app.put("/api/reports/<rid>/files/<name>")
    def upload(rid, name):
        folder, name = store.folder(rid), clean_name(name)
        kind = KINDS.get(Path(name).suffix.lower())
        if not kind:
            raise Problem(f"{name}: this kind of file is not used. Add .std, .sfa, .dxf, .pdf, .png or .jpg files.")
        if kind == "Location picture":
            name = "location" + Path(name).suffix.lower()
        with tempfile.NamedTemporaryFile(dir=folder, prefix="~$", delete=False) as part:
            shutil.copyfileobj(request.stream, part)
        with store.lock:
            if kind == "Location picture":
                for old in folder.glob("location.*"):
                    store.discard(old)
            if (folder / name).exists():
                store.discard(folder / name)
            Path(part.name).replace(folder / name)
            store.change(rid, lambda d: None)
        return jsonify(ok=True)

    def existing(rid, name) -> Path:
        path = next((p for p in store.folder(rid).iterdir() if p.name == name and p.suffix.lower() in KINDS), None)
        if not path:
            raise Problem("This file no longer exists.")
        return path

    @app.delete("/api/reports/<rid>/files/<name>")
    def remove_file(rid, name):
        with store.lock:
            store.discard(existing(rid, name))
            store.change(rid, lambda d: None)
        return jsonify(ok=True)

    @app.post("/api/reports/<rid>/files/<name>/role")
    def role(rid, name):
        want = (request.json or {}).get("role", "")
        with store.lock:
            path = existing(rid, name)
            plain = plain_name(name)
            if want == "Not used":
                new = UNUSED + plain
            elif re.fullmatch(r"Annexure [A-Z]", want) and path.suffix.lower() == ".pdf":
                new = f"{want} - {plain}"
            elif want == "Drawing" or want == KINDS[path.suffix.lower()]:
                new = plain
            else:
                raise Problem("This file cannot be used that way.")
            if new != name:
                if (path.parent / new).exists():
                    raise Problem(f"There is already a file called {new}.")
                path.rename(path.parent / new)
                store.change(rid, lambda d: None)
        return jsonify(ok=True)

    @app.post("/api/reports/<rid>/details")
    def details(rid):
        values = {str(k): str(v).strip() for k, v in (request.json or {}).items() if re.fullmatch(r"\w+", str(k))}
        store.change(rid, lambda d: d["details"].update(values))
        return jsonify(ok=True)

    @app.post("/api/reports/<rid>/typed")
    def typed(rid):
        """An empty value goes back to what the files say."""
        body = request.json or {}
        item, name, value = (str(body.get(k, "")).strip() for k in ("item", "field", "value"))
        if not re.fullmatch(r"(F|PD|BP)\d+[A-Z]?", item):
            raise Problem("Unknown item.")
        if value and name != "remove":
            from .batch import apply_typed
            if apply_typed([dict(item=item, field=name, value=value)], [], [], [])[0].review:
                raise Problem(f"'{value}' was not understood.")

        def edit(d):
            d["typed"] = [t for t in d["typed"] if (t["item"], t["field"]) != (item, name) and not (name == "remove" and t["item"] == item)]
            if value:
                d["typed"].append(dict(item=item, field=name, value=value))
        store.change(rid, edit)
        return jsonify(ok=True)

    @app.post("/api/make")
    def make():
        rids = (request.json or {}).get("ids", [])
        for rid in rids:
            store.folder(rid)
        maker.add(rids)
        return jsonify(ok=True)

    def output(rid, kind) -> Path:
        made = store.load(rid)["made"] or {}
        path = store.root / rid / made[kind] if made.get(kind) else None
        if not path or not path.is_file():
            raise Problem("This report has not been made yet.")
        return path

    @app.get("/api/reports/<rid>/report.<kind>")
    def get_report(rid, kind):
        if kind not in ("pdf", "docx"):
            abort(404)
        path = output(rid, kind)
        return send_file(path, as_attachment=kind == "docx" or "download" in request.args, download_name=path.name)

    @app.get("/api/all.zip")
    def everything():
        results, buffer = [], tempfile.SpooledTemporaryFile(max_size=50_000_000)
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z, tempfile.TemporaryDirectory(prefix="rpt") as tmp:
            for rid in store.ids():
                d = store.load(rid)
                made = d["made"]
                if not made:
                    continue
                status = REVIEW if d["changed"] else made["status"]
                paths = {k: store.root / rid / made[k] for k in ("pdf", "docx") if made.get(k) and (store.root / rid / made[k]).is_file()}
                for p in paths.values():
                    z.write(p, f"{status}/{rid}/{p.name}")
                found = [Finding(m, r) for m, r in made["findings"]]
                if d["changed"]:
                    found.insert(0, Finding("Values or files were changed after this report was made. Make it again."))
                results.append(Result(rid, d["details"].get("doc_no", ""), status, made["statement"], found, None,
                                      Path(rid) / paths["pdf"].name if "pdf" in paths else None))
            if not results:
                raise Problem("No reports have been made yet.")
            write_summary(Path(tmp), results, [])
            z.write(Path(tmp) / "summary.xlsx", "summary.xlsx")
        buffer.seek(0)
        return send_file(buffer, mimetype="application/zip", as_attachment=True,
                         download_name=f"Reports {dt.date.today():%Y-%m-%d}.zip")

    @app.put("/api/template")
    def template():
        data = request.get_data()
        with tempfile.TemporaryDirectory(prefix="rpt") as tmp:
            path = Path(tmp) / "t.docx"
            path.write_bytes(data)
            try:
                fields = template_fields(path)
            except Exception:
                raise Problem("This is not a Word .docx file.")
            if not fields:
                raise Problem("This Word file has no {{placeholders}}, so it cannot be used as a template. See the guide.")
            store.templates.mkdir(parents=True, exist_ok=True)
            own = store.templates / "template.docx"
            if own.exists():
                own.replace(store.templates / f"template until {dt.datetime.now():%Y-%m-%d_%H%M%S}.docx")
            shutil.copyfile(path, own)
        return jsonify(ok=True)

    return app


def serve(work: Path, root: Path, port=8765, open_browser=True):
    import socket
    import urllib.request
    import webbrowser

    from waitress import create_server
    url = f"http://127.0.0.1:{port}/"
    try:
        with urllib.request.urlopen(url + "api/ping", timeout=2) as r:
            if json.load(r).get("app") == "staad-report-app":
                print("The app is already running. Opening it.")
                if open_browser:
                    webbrowser.open(url)
                return
    except (OSError, ValueError):
        pass
    with socket.socket() as s:  # something else may be using the port
        if s.connect_ex(("127.0.0.1", port)) == 0:
            port = 0
    app = create_app(work / "app", work / "templates", root / "template" / "demo_template.docx")
    server = create_server(app, host="127.0.0.1", port=port, threads=8, max_request_body_size=500 * 1024 * 1024)
    url = f"http://127.0.0.1:{server.effective_port}/"
    print(f"\nReport app: {url}\nKeep this window open while you use it. Close it to stop the app.\n", flush=True)
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    server.run()
