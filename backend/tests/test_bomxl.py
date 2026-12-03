"""BOM → Excel (app/core/bomxl, api/bomxl.py): parsing, workbook, and the API with project BOMs."""
from __future__ import annotations

import io
import uuid

import pytest
from openpyxl import load_workbook

from app.core.bomxl.book import build_workbook
from app.core.bomxl.model import load_bom
from app.services import xlsafe

from pathlib import Path

DATA = Path(__file__).parent / "data"

EX1 = DATA / "bomxl" / "ornek1_formatB.txt"
EX2 = DATA / "bomxl" / "ornek2_formatA.csv"


def _bom(path):
    return load_bom(path.read_bytes(), path.name)


def test_example1_format_b():
    b = _bom(EX1)
    t = b.fastener_totals()
    assert t["Cıvata"] == (6, 97) and t["Pul"][1] == 72 and t["Somun"][1] == 56
    assert sum(f.qty for f in b.fasteners) == 225
    s = {(f.category, f.size): f for f in b.fasteners}
    assert s[("Cıvata", "M3 x 12")].qty == 36 and s[("Cıvata", "M3 x 12")].note == "İki satır birleştirildi (12 + 24)"
    assert s[("Pul", "A 3.2")].qty == 68


def test_example2_format_a():
    b = _bom(EX2)
    t = b.fastener_totals()
    assert t["Cıvata"] == (7, 57) and t["Pul"][1] == 28 and t["Somun"][1] == 17
    assert len(b.parts) == 19
    assert b.temin_counts() == {"Talaşlı İmalat": 2, "Hazır Alım": 6, "Montaj": 3, "Belirtilmemiş": 8}


def test_xlsafe_keeps_the_formulas():
    wb = xlsafe.neutralize(build_workbook([_bom(EX1), _bom(EX2)], merge_fasteners=True))
    f = wb["A01_0700 Bağlantı Elemanları"]
    p = wb["A01_0700 Parça Listesi"]
    for c in (f["B3"], f["C3"], f["D3"], f["E3"], f["C6"], p["B3"], p["C3"], p["B7"], p["B8"]):
        assert c.data_type == "f", c.coordinate


def test_real_bom_still_parses():
    """The SolidWorks export the tracking module uses (semicolon, UTF-8 BOM) works here too."""
    b = _bom(DATA / "BOM_T01_0000_0000_2026-11-02.csv")
    assert b.root == "T01_0000_0000" and len(b.parts) > 100 and b.fasteners
    assert len(build_workbook([b]).sheetnames) == 2


# ------------------------------------------------------------ API

def _files(*paths):
    return [("files", (p.name, p.read_bytes(), "text/plain")) for p in paths]


def test_preview_and_build(client, admin_headers):
    r = client.post("/api/bom-excel/preview", headers=admin_headers, files=_files(EX1, EX2))
    assert r.status_code == 200, r.text
    d = r.json()
    assert not d["errors"] and [b["root"] for b in d["boms"]] == ["A01_0090_0000", "A01_0700_0000"]
    b2 = d["boms"][1]
    assert b2["parts"] == 19 and b2["fastener_total"] == 102 and b2["by_category"]["Cıvata"]["kinds"] == 7
    assert {w["kind"] for w in b2["warnings"]} == {"no_temin", "no_washer"}
    assert d["file_name"].startswith("A01_0090_0000_BOM_")

    r = client.post("/api/bom-excel/build", headers=admin_headers, files=_files(EX1, EX2), data={"merge": "true"})
    assert r.status_code == 200, r.text
    fid, name = r.json()["id"], r.json()["name"]
    f = client.get(f"/api/export/grid/{fid}?name={name}", headers=admin_headers)
    assert f.status_code == 200 and name in f.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(f.content))
    assert wb.sheetnames[0] == "Toplam Bağlantı Elemanları" and "A01_0700 Parça Listesi" in wb.sheetnames
    assert wb["A01_0700 Bağlantı Elemanları"]["B3"].value == "=COUNTIF(A10:A1000,A3)"


def test_bad_files(client, admin_headers):
    r = client.post("/api/bom-excel/preview", headers=admin_headers,
                    files=[("files", ("x.csv", b"a,b\n1,2\n", "text/csv"))])
    assert r.status_code == 200 and r.json()["errors"][0]["file"] == "x.csv"
    assert client.post("/api/bom-excel/build", headers=admin_headers,
                       files=[("files", ("x.csv", b"a,b\n1,2\n", "text/csv"))]).status_code == 400
    assert client.post("/api/bom-excel/preview", headers=admin_headers,
                       files=[("files", ("x.exe", b"MZ", "application/octet-stream"))]).status_code == 400
    assert client.post("/api/bom-excel/build", headers=admin_headers).status_code == 400
    r = client.post("/api/bom-excel/preview", headers={**admin_headers, "X-Lang": "en", "X-Requested-With": "LabERP"},
                    files=[("files", ("x.csv", b"a,b\n1,2\n", "text/csv"))])
    assert r.json()["errors"][0]["error"].startswith("Header row not found")


def test_project_bom(client, admin_headers):
    h = admin_headers
    pid = client.post("/api/projects", json={"name": f"BOM Excel {uuid.uuid4().hex[:8]}"}, headers=h).json()["id"]
    missing = client.post("/api/bom-excel/preview", headers=h, data={"project_ids": str(pid)})
    assert missing.status_code == 404
    src = DATA / "BOM_T01_0000_0000_2026-10-31.csv"
    up = client.post(f"/api/projects/{pid}/bom/upload", headers=h, files={"file": (src.name, src.read_bytes(), "text/csv")})
    assert up.status_code == 201, up.text
    vid = up.json()["id"]
    assert client.post(f"/api/projects/{pid}/bom/versions/{vid}/approve", headers=h, json={}).status_code == 200
    r = client.post("/api/bom-excel/preview", headers=h, data={"project_ids": str(pid)}, files=_files(EX1))
    assert r.status_code == 200, r.text
    assert [b["root"] for b in r.json()["boms"]] == ["A01_0090_0000", "T01_0000_0000"]
    r = client.post("/api/bom-excel/build", headers=h, data={"project_ids": str(pid)})
    assert r.status_code == 200 and r.json()["name"].startswith("T01_0000_0000_BOM_")


@pytest.fixture(scope="module")
def no_parts_headers(client, admin_headers):
    name = f"noparts_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/admin/users", headers=admin_headers,
                    json={"username": name, "password": "viewer123", "full_name": "Parçasız", "role": "viewer",
                          "permissions": {"parts": "none"}})
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/auth/login", data={"username": name, "password": "viewer123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_needs_parts_view(client, no_parts_headers):
    assert client.post("/api/bom-excel/preview", headers=no_parts_headers, files=_files(EX1)).status_code == 403
