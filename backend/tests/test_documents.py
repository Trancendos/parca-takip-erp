"""Dokümantasyon (api/documents.py, core/docgen, core/balloon): templates, save with the rev guard, unit sections
from the project BOM, pictures with balloons, and the .docx export."""
from __future__ import annotations

import io
import uuid
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
import pytest
from PIL import Image, ImageDraw

from app.core.balloon import draw as balloon
from app.core.docgen import blocks as B
from app.core.docgen import render

DATA = Path(__file__).parent / "data"
EX2 = DATA / "bomxl" / "ornek2_formatA.csv"


def _png(w: int = 600, h: int = 400) -> bytes:
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([150, 100, 450, 300], fill=(150, 150, 160))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _text(data: bytes) -> str:
    """Every paragraph of the body, nested cover tables included."""
    d = docx.Document(io.BytesIO(data))
    return "\n".join(Paragraph(p, d._body).text for p in d.element.body.iter(qn("w:p")))


# ------------------------------------------------------------ pure logic

def test_clean_html_keeps_only_safe_tags():
    raw = ('<div onclick="x()">a<script>alert(1)</script><b style="c">b</b><img src=x onerror=y>'
           '<a href="javascript:z">link</a><ol><li>one<li>two</ol></div><p>x<p>y')
    out = B.clean_html(raw)
    assert "script" not in out and "alert" not in out and "onclick" not in out and "<img" not in out
    assert "<a" not in out and "href" not in out and "link" in out
    assert out.startswith("<p>a<b>b</b>") and "<ol><li>one</li><li>two</li></ol>" in out
    assert B.clean_html("<p>1 &lt; 2</p>") == "<p>1 &lt; 2</p>"


def test_numbering_letters_and_figures():
    u1 = B.unit_blocks("A01_0700_0000", "Gövde", "A01_0000_0000", "", [{"part_no": "X1", "qty": "1"},
                                                                        {"part_no": "-", "name": "Cıvata", "qty": "4"}])
    u2 = B.unit_blocks("A01_0710_0000", "", "A01_0700_0000", "", [{"part_no": "Y1", "qty": "2"}])
    blocks = [B._h("GENEL"), B._h("AMAÇ", 2)] + u1 + u2
    heads = B.outline(blocks, 0)
    assert [h["number"] for h in heads[:3]] == ["0.", "0.1", "1."] and heads[2]["letter"] == "A"
    labels = B.row_labels(blocks, 0)
    assert sorted(labels.values()) == ["A1", "A2", "B1"]
    figs = B.figure_numbers(blocks, 0)
    assert sorted(figs.values()) == ["1-1", "1-2", "2-1", "2-2"]
    assert B.letters(27) == "AA" and B.letters(32) == "AF"
    # moving unit B in front of A swaps the letters; nothing stored needs fixing
    swapped = [B._h("GENEL")] + u2 + u1
    assert sorted(B.row_labels(swapped, 0).values()) == ["A1", "B1", "B2"]


def test_render_montaj_template():
    meta, content = B.from_template("montaj", "A01 SİSTEM MONTAJ DOKÜMANI")
    meta.update(doc_no="DOC-1", prepared_by="Hazırlayan Kişi", project="A01")
    rows = [{"part_no": "A01_0700_0001", "name": "Gövde", "qty": "1", "image_id": 7}]
    blocks = content["blocks"] + B.unit_blocks("A01_0700_0000", "Grup", "A01_0000_0000", "", rows)
    for b in blocks:
        if b["type"] == "box":
            b["html"] = "<p><b>Montaj adımları:</b></p><ol><li>Gövde yerleştirilir.</li></ol>"
    data = render.build(meta, {"blocks": blocks}, {7: _png()})
    text = _text(data)
    for want in ("A01 SİSTEM MONTAJ DOKÜMANI", "Hazırlayan Kişi", "REVİZYON GEÇMİŞİ", "İÇİNDEKİLER",
                 "ŞEKİLLER LİSTESİ", "0.\tGENEL", "1.\tA01_0700_0000 MONTAJI", "Montaj Sıra Nu.", "A1",
                 "Şekil 1-1 – A01_0700_0000 – A01_0000_0000 üzerindeki yeri", "1.\tGövde yerleştirilir.",
                 "Foto konulacak"):
        assert want in text, want
    d = docx.Document(io.BytesIO(data))
    assert len(d.inline_shapes) == 1                       # the part picture
    assert d.settings.element.find(docx.oxml.ns.qn("w:updateFields")) is not None


def test_every_template_and_cover_renders():
    for key in B.TEMPLATES:
        meta, content = B.from_template(key, key)
        for cover in [c["name"] for c in render.cover_list()] + [""]:
            meta["cover"] = cover
            assert render.build(meta, content)[:2] == b"PK"


def test_balloon_layout_and_draw():
    img = balloon.open_image(_png())
    st = balloon.Style()
    targets = [(160.0, 110.0), (440.0, 120.0), (300.0, 290.0)]
    circles = balloon.layout(img, targets, ["A1", "A2", "A3"], st)
    assert len(circles) == 3
    occ = balloon.occupancy(img)
    for c in circles:                                        # circles sit off the part
        assert occ.fraction(c[0], c[1], 5) < 0.5
    data = balloon.Balloons(st, [balloon.Item(t, c, None, f"A{k}") for k, (t, c) in enumerate(zip(targets, circles), 1)])
    out = balloon.draw(img, data, lambda it: it.text)
    assert out.size == img.size and out.tobytes() != img.tobytes()
    assert balloon.clockwise([(30, 10), (590, 10), (590, 390), (10, 390)], 600, 400) == [0, 1, 2, 3]


# ------------------------------------------------------------ API

@pytest.fixture()
def project_with_bom(client, admin_headers):
    h = admin_headers
    pid = client.post("/api/projects", json={"name": f"Doküman {uuid.uuid4().hex[:8]}"}, headers=h).json()["id"]
    # the upload wants the SolidWorks export layout: semicolons, UTF-8 with BOM, CRLF
    csv_ = ("\ufeff" + EX2.read_text(encoding="utf-8").replace(",", ";").replace("\n", "\r\n")).encode("utf-8")
    up = client.post(f"/api/projects/{pid}/bom/upload", headers=h, files={"file": ("BOM_A01.csv", csv_, "text/csv")})
    assert up.status_code == 201, up.text
    vid = up.json()["id"]
    assert client.post(f"/api/projects/{pid}/bom/versions/{vid}/approve", headers=h, json={}).status_code == 200
    return pid


def test_document_flow(client, admin_headers, project_with_bom):
    h = admin_headers
    m = client.get("/api/documents/meta", headers=h).json()
    assert {t["key"] for t in m["templates"]} >= {"montaj", "bakim", "test", "bos"}
    assert "Onay Tablolu" in [c["name"] for c in m["covers"]] and "Montaj (Times)" in m["profiles"]

    r = client.post("/api/documents", headers=h, json={"title": "A01 Montaj", "template": "montaj",
                                                       "project_id": project_with_bom})
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    doc = client.get(f"/api/documents/{did}", headers=h).json()
    assert doc["meta"]["project"].startswith("Doküman") and doc["outline"][0]["number"] == "0."

    units = client.get(f"/api/documents/{did}/units", headers=h).json()
    assert [u["part_no"] for u in units][:3] == ["A01_0700_0000", "A01_0710_0000", "A01_0720_0000"]

    # a picture named after a part number is filed under it
    up = client.post(f"/api/documents/{did}/images", headers=h,
                     files=[("files", ("A01_0700_0003.png", _png(), "image/png")),
                            ("files", ("A01_0700_0000_patlatma_1.png", _png(), "image/png"))])
    assert up.status_code == 201, up.text
    imgs = {i["filename"]: i for i in up.json()}
    assert imgs["A01_0700_0003.png"]["part_no"] == "A01_0700_0003" and imgs["A01_0700_0003.png"]["kind"] == "parca"
    stage = imgs["A01_0700_0000_patlatma_1.png"]
    assert stage["part_no"] == "A01_0700_0000" and stage["kind"] == "kademe"

    sec = client.post(f"/api/documents/{did}/units", headers=h, json={"part_no": "A01_0700_0000"})
    assert sec.status_code == 200, sec.text
    blocks = sec.json()["blocks"]
    parts = next(b for b in blocks if b["type"] == "parts")
    names = [r["name"] for r in parts["rows"]]
    assert "Cıvata DIN 912 M6 x 20" in " ".join(names) or any("M6 x 20" in n for n in names)
    m6 = next(r for r in parts["rows"] if "M6 x 20" in r["name"])
    assert m6["qty"] == "4" and m6["part_no"] == "-"
    pic_row = next(r for r in parts["rows"] if r["part_no"] == "A01_0700_0003")
    assert pic_row["image_id"] == imgs["A01_0700_0003.png"]["id"]
    assert [b for b in blocks if b["type"] == "figure"][1]["image_id"] == stage["id"]

    content = doc["content"]
    content["blocks"] += blocks
    s = client.put(f"/api/documents/{did}", headers=h, json={"content": content, "rev": doc["rev"],
                                                            "meta": {**doc["meta"], "doc_no": "DOC-7"}})
    assert s.status_code == 200, s.text
    labels = s.json()["labels"]
    assert labels[pic_row["id"]].startswith("A")
    stale = client.put(f"/api/documents/{did}", headers=h, json={"content": content, "rev": doc["rev"]})
    assert stale.status_code == 409

    # balloons point at rows; the label is drawn from the document
    lay = client.post(f"/api/documents/{did}/images/{stage['id']}/layout", headers=h,
                      json={"targets": [[200, 150]], "labels": ["A3"]})
    assert lay.status_code == 200 and len(lay.json()["circles"]) == 1
    bal = {"style": {"circle_mm": 7, "color": "javascript:x"},
           "items": [{"row": pic_row["id"], "target": [200, 150], "circle": lay.json()["circles"][0]}]}
    put = client.put(f"/api/documents/{did}/images/{stage['id']}", headers=h, json={"balloons": bal, "caption": "x"})
    assert put.status_code == 200 and put.json()["balloon_count"] == 1
    assert put.json()["balloons"]["style"]["color"] == "#000000"
    drawn = client.get(f"/api/documents/{did}/images/{stage['id']}/file?balloons=1", headers=h)
    assert drawn.status_code == 200 and drawn.content[:4] == b"\x89PNG"

    f = client.get(f"/api/documents/{did}/docx", headers=h)
    assert f.status_code == 200 and "DOC-7_Rev00.docx" in f.headers["content-disposition"]
    text = _text(f.content)
    assert "A01_0700_0003" in text and "Montaj Sıra Nu." in text and "Doküman No: DOC-7" in "\n".join(
        p.text for s_ in docx.Document(io.BytesIO(f.content)).sections for p in s_.header.paragraphs)

    cp = client.post(f"/api/documents/{did}/copy", headers=h)
    assert cp.status_code == 201
    copy = client.get(f"/api/documents/{cp.json()['id']}", headers=h).json()
    assert len(copy["images"]) == 2 and {i["id"] for i in copy["images"]}.isdisjoint({i["id"] for i in up.json()})

    lst = client.get(f"/api/documents?project_id={project_with_bom}", headers=h).json()
    assert {d["id"] for d in lst} == {did, cp.json()["id"]}
    assert client.delete(f"/api/documents/{cp.json()['id']}", headers=h).status_code == 200
    assert client.get(f"/api/documents/{cp.json()['id']}", headers=h).status_code == 404


def test_bad_input(client, admin_headers):
    h = admin_headers
    assert client.post("/api/documents", headers=h, json={"title": "x", "template": "yok"}).status_code == 400
    did = client.post("/api/documents", headers=h, json={"title": "Boş", "template": "bos"}).json()["id"]
    assert client.get(f"/api/documents/{did}/units", headers=h).status_code == 400      # no project
    r = client.post(f"/api/documents/{did}/images", headers=h, files=[("files", ("a.svg", b"<svg/>", "image/svg+xml"))])
    assert r.status_code == 400
    r = client.post(f"/api/documents/{did}/images", headers=h, files=[("files", ("a.png", b"not a png", "image/png"))])
    assert r.status_code == 400
    evil = {"blocks": [{"type": "text", "html": "<img src=x onerror=alert(1)><p>ok</p>"}, {"type": "nope"},
                       {"type": "heading", "level": 9, "text": "H"}]}
    s = client.put(f"/api/documents/{did}", headers=h, json={"content": evil})
    assert s.status_code == 200
    blocks = s.json()["content"]["blocks"]
    assert blocks[0]["html"] == "<p>ok</p>" and len(blocks) == 2 and blocks[1]["level"] == 3


@pytest.fixture(scope="module")
def viewer_headers(client, admin_headers):
    name = f"docview_{uuid.uuid4().hex[:8]}"
    r = client.post("/api/admin/users", headers=admin_headers,
                    json={"username": name, "password": "viewer123", "full_name": "İzleyici", "role": "viewer"})
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/auth/login", data={"username": name, "password": "viewer123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_viewer_reads_but_cannot_write(client, admin_headers, viewer_headers):
    did = client.post("/api/documents", headers=admin_headers, json={"title": "Okuma", "template": "bos"}).json()["id"]
    assert client.get(f"/api/documents/{did}", headers=viewer_headers).status_code == 200
    assert client.get(f"/api/documents/{did}/docx", headers=viewer_headers).status_code == 200
    assert client.put(f"/api/documents/{did}", headers=viewer_headers, json={"title": "x"}).status_code == 403
    assert client.post("/api/documents", headers=viewer_headers, json={"title": "x"}).status_code == 403


def test_thumbnails_orphans_and_project_purge(client, admin_headers, project_with_bom):
    h = admin_headers
    did = client.post("/api/documents", headers=h, json={"title": "Küçük", "template": "montaj",
                                                         "project_id": project_with_bom}).json()["id"]
    img = client.post(f"/api/documents/{did}/images", headers=h,
                      files=[("files", ("big.png", _png(1800, 1200), "image/png"))]).json()[0]
    t = client.get(f"/api/documents/{did}/images/{img['id']}/file?w=300", headers=h)
    assert t.status_code == 200 and max(Image.open(io.BytesIO(t.content)).size) == 320
    # a balloon whose parts row is gone is listed, not drawn with a stale number
    doc = client.get(f"/api/documents/{did}", headers=h).json()
    blocks = doc["content"]["blocks"] + [{"id": "fig1", "type": "figure", "image_id": img["id"], "caption": "x"}]
    assert client.put(f"/api/documents/{did}", headers=h, json={"content": {"blocks": blocks}}).status_code == 200
    bal = {"items": [{"row": "silindi", "target": [100, 100], "circle": [50, 50]}]}
    assert client.put(f"/api/documents/{did}/images/{img['id']}", headers=h, json={"balloons": bal}).status_code == 200
    f = client.get(f"/api/documents/{did}/docx", headers=h)
    assert "big.png: 1 balonun ürün tablosu satırı silinmiş" in _text(f.content)
    # deleting the project for good keeps the document, without the project link
    r = client.post(f"/api/projects/{project_with_bom}/purge", headers=h, json={"skip_backup": True})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/documents/{did}", headers=h).json()["project_id"] is None
