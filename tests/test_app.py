import io
import time
import zipfile
from pathlib import Path

import pytest
from docx import Document

from staad_report import app as app_module
from staad_report import demo
from staad_report.app import create_app
from tests.test_reports import FakeWord as PlainWord

H = {"X-Report-App": "1"}


class FakeWord(PlainWord):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


@pytest.fixture
def web(tmp_path):
    demo.make_demo(tmp_path / "in", tmp_path / "demo.docx", ["RACK-A", "RACK-B"])
    app = create_app(tmp_path / "app", tmp_path / "templates", tmp_path / "demo.docx", FakeWord)
    app.root, app.files = tmp_path / "app", tmp_path / "in"
    app.http = app.test_client()
    return app


def post(web, url, **body):
    return web.http.post(url, json=body, headers=H)


def load(web, source, name):
    assert post(web, "/api/reports", name=name).json["id"] == name
    for f in (web.files / source).iterdir():
        assert web.http.put(f"/api/reports/{name}/files/{f.name}", data=f.read_bytes(), headers=H).status_code == 200


def get(web, name):
    r = web.http.get(f"/api/reports/{name}")
    assert r.status_code == 200, r.json
    return r.json


def make(web, *names):
    assert post(web, "/api/make", ids=names).status_code == 200
    for _ in range(200):
        rows = {r["id"]: r for r in web.http.get("/api/reports").json["reports"]}
        if all(rows[n]["job"] is None or rows[n]["job"].startswith("failed") for n in names):
            return rows
        time.sleep(0.05)
    raise AssertionError("never finished")


def complete(web, name, doc_no):
    details = {f: "x" for f in get(web, name)["fields"]}
    post(web, f"/api/reports/{name}/details", **details | {"doc_no": doc_no, "bof": "1.8", "bolt_grade": "TYPE 5"})
    for face in ("top_x", "top_z", "bot_x", "bot_z"):
        assert post(web, f"/api/reports/{name}/typed", item="F1", field=f"req_{face}", value="600").status_code == 200


def test_from_files_to_report(web):
    load(web, "RACK-A", "R1")
    v = get(web, "R1")
    assert v["footings"][0]["cells"]["x"] == {"value": "4200", "source": "read"}
    assert v["footings"][0]["cells"]["req_bot_x"]["source"] == "missing"
    assert v["plates"][0]["cells"]["size"]["value"] == "400x350x20" and v["staad"]["supports"] == 6
    assert any("Report details" in c for c in v["checks"])
    complete(web, "R1", "D-1")
    v = get(web, "R1")
    assert v["checks"] == [] and v["footings"][0]["cells"]["req_bot_x"] == {"value": "600", "source": "typed"}
    row = make(web, "R1")["R1"]
    assert row["status"] == "Ready for engineer" and not row["changed"] and row["pdf"]
    assert web.http.get("/api/reports/R1/report.pdf").data[:5] == b"%PDF-"
    doc = Document(io.BytesIO(web.http.get("/api/reports/R1/report.docx").data))
    assert "D-1" in [p.text for p in doc.paragraphs]
    # A later change marks the made report as out of date, and the download says so.
    post(web, "/api/reports/R1/typed", item="BP1", field="count", value="5")
    assert any("5 base plates" in c for c in get(web, "R1")["checks"])
    z = zipfile.ZipFile(io.BytesIO(web.http.get("/api/all.zip").data))
    assert sorted(z.namelist()) == ["Needs review/R1/D-1.docx", "Needs review/R1/D-1.pdf", "summary.xlsx"]
    # Clearing a typed value goes back to the files.
    post(web, "/api/reports/R1/typed", item="BP1", field="count", value="")
    assert get(web, "R1")["plates"][0]["cells"]["count"] == {"value": "6", "source": "read"}


def test_making_twice_keeps_both(web):
    load(web, "RACK-A", "R1")
    make(web, "R1"), make(web, "R1")
    assert len(list((web.root / "R1" / "Reports").iterdir())) == 2


def test_damaged_file_still_opens(web):
    load(web, "RACK-A", "R1")
    web.http.put("/api/reports/R1/files/foundation.sfa", data=b"junk" * 500, headers=H)
    assert any("foundation.sfa could not be read" in c for c in get(web, "R1")["checks"])


def test_one_failure_does_not_stop_the_rest(web, monkeypatch):
    load(web, "RACK-A", "R1"), load(web, "RACK-A", "R2")
    real = app_module.process
    monkeypatch.setattr(app_module, "process", lambda folder, *a: 1 / 0 if folder.name == "R1" else real(folder, *a))
    rows = make(web, "R1", "R2")
    assert rows["R1"]["job"].startswith("failed") and rows["R2"]["pdf"]


def test_file_roles(web):
    load(web, "RACK-B", "R")
    roles = {f["name"]: f["role"] for f in get(web, "R")["files"]}
    assert roles["base plates.dxf"] == "Drawing" and roles["Annexure A - Plot plan.pdf"] == "Annexure A"
    web.http.put("/api/reports/R/files/calc.pdf", data=(web.files / "RACK-A" / "Annexure D - Pedestal design.pdf").read_bytes(), headers=H)
    assert any("Annexure D is missing" in c for c in get(web, "R")["checks"])
    assert post(web, "/api/reports/R/files/calc.pdf/role", role="Annexure D").status_code == 200
    v = get(web, "R")
    assert not any("Annexure D is missing" in c for c in v["checks"])
    assert post(web, "/api/reports/R/files/Annexure D - calc.pdf/role", role="Not used").status_code == 200
    assert "Not used - calc.pdf" in [f["name"] for f in get(web, "R")["files"]]
    assert post(web, "/api/reports/R/files/rack.std/role", role="Annexure A").status_code == 400
    web.http.put("/api/reports/R/files/Site photo.PNG", data=b"x", headers=H)
    assert (web.root / "R" / "location.png").exists()
    web.http.delete("/api/reports/R/files/rack.std", headers=H)
    assert get(web, "R")["staad"] is None and list((web.root / "_deleted").rglob("rack.std"))


def test_add_and_remove_items(web):
    load(web, "RACK-A", "R")
    post(web, "/api/reports/R/typed", item="BP1", field="remove", value="yes")
    v = get(web, "R")
    assert v["plates"] == [] and v["removed"] == ["BP1"]
    post(web, "/api/reports/R/typed", item="BP1", field="remove", value="")
    post(web, "/api/reports/R/typed", item="BP2", field="size", value="300x300x16")
    assert [p["tag"] for p in get(web, "R")["plates"]] == ["BP1", "BP2"]


def test_new_report_copies_shared_details_only(web):
    post(web, "/api/reports", name="R1")
    post(web, "/api/reports/R1/details", client="ACME", doc_no="D-1", structure_tag="T1")
    post(web, "/api/reports", name="R2")
    d = get(web, "R2")["details"]
    assert d["client"] == "ACME" and "doc_no" not in d and "structure_tag" not in d and d["structure_name"] == "R2"
    post(web, "/api/reports/R2/details", doc_no="d-1")
    assert any("also used by R1" in c for c in get(web, "R2")["checks"])


def test_bad_requests(web):
    post(web, "/api/reports", name="R1")
    assert web.http.post("/api/reports", json={"name": "x"}).status_code == 403
    assert web.http.get("/api/reports", headers={"Host": "evil.example"}).status_code == 403
    for name in ("", "..", "con", "_deleted", "r1" if Path("R1").name == "r1" else "R1"):
        assert post(web, "/api/reports", name=name).status_code == 400, name
    assert post(web, "/api/reports/R1/typed", item="F1", field="x", value="wide").status_code == 400
    assert post(web, "/api/reports/R1/typed", item="<b>", field="x", value="1").status_code == 400
    assert web.http.put("/api/reports/R1/files/a.exe", data=b"x", headers=H).status_code == 400
    assert web.http.put("/api/reports/R1/files/..%5C..%5Cx.std", data=b"x", headers=H).status_code in (200, 404)
    assert not (web.root / "x.std").exists() and not (web.root.parent / "x.std").exists()
    assert web.http.get("/api/reports/R1/report.pdf").status_code == 400
    assert web.http.get("/api/reports/nope").status_code == 400


def test_template_upload(web):
    plain = io.BytesIO()
    Document().save(plain)
    assert "placeholders" in web.http.put("/api/template", data=plain.getvalue(), headers=H).json["error"]
    assert "not a Word" in web.http.put("/api/template", data=b"x", headers=H).json["error"]
    good = (web.files.parent / "demo.docx").read_bytes()
    for _ in range(2):
        assert web.http.put("/api/template", data=good, headers=H).status_code == 200
    assert len(list((web.files.parent / "templates").iterdir())) == 2
    assert web.http.get("/api/reports").json["demo_template"] is False
