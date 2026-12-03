"""Dokümantasyon: documents written in the ERP from ready-made templates, their pictures with balloons, unit
sections from the project BOM, and the Word (.docx) export.

Prefix is /documents (/api/docs is the API reference page). Saves skip the live-sync bump (services/sync.py),
so autosave does not make every client reload; the edit_rev guard (services/conflict.py) catches two editors.
"""
from __future__ import annotations

import csv
import io
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import session_token, user_from_token
from ..config import get_settings
from ..core.balloon import draw as balloon
from ..core.bomxl.model import Bom, Classifier, load_bom, decode
from ..core.docgen import blocks as B
from ..core.docgen import render
from ..models import BomVersion, DocImage, Document, PartName, Project, User
from ..permissions import can, require
from ..services import audit, conflict, uploads
from .deps import get_db, project_or_404
from app.core.i18n import tx

router = APIRouter(prefix="/documents", tags=["documents"])
view_level, edit_level = require("docs", "view"), require("docs", "edit")
MAX_IMAGE_MB = 40
MAX_IMAGES = 2000
MAX_MANIFEST_MB = 5
EXPORT_SIDE = 2200          # figures are scaled down to this many px for the .docx
CELL_SIDE = 600             # pictures in parts-table cells (about 40 mm wide)
THUMB_SIDES = (160, 320, 640, 1200)
IMAGE_EXTS = ("png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff")
KINDS = {"montaj": "Montaj (izometrik)", "kademe": "Patlatma kademesi", "parca": "Parça", "yer": "Sistemdeki yeri",
         "foto": "Fotoğraf", "diger": "Diğer"}
_STAGE = re.compile(r"(patlatma|kademe|stage|explode[d]?)[\s_\-.]*\d*$", re.I)
_WHERE = re.compile(r"(yeri|konum|location|placement)", re.I)


# ---------------------------------------------------------------- helpers

def _file_user(token: str | None = Depends(session_token), db: Session = Depends(get_db)) -> User:
    user = user_from_token(token, db)
    if not can(user, "docs", "view"):
        raise HTTPException(403, tx("Bu işlem için yetkiniz yok"))
    return user


def _doc(db: Session, doc_id: int) -> Document:
    d = db.get(Document, doc_id)
    if d is None:
        raise HTTPException(404, tx("Doküman bulunamadı"))
    return d


def _image(db: Session, d: Document, image_id: int) -> DocImage:
    img = db.get(DocImage, image_id)
    if img is None or img.document_id != d.id:
        raise HTTPException(404, tx("Görsel bulunamadı"))
    return img


def _when(v: datetime | None) -> str | None:
    if v is None:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()


def _img_out(i: DocImage) -> dict[str, Any]:
    n = len((i.balloons or {}).get("items") or [])
    return {"id": i.id, "filename": i.filename, "width": i.width, "height": i.height, "size": i.size,
            "part_no": i.part_no, "kind": i.kind, "caption": i.caption, "balloons": i.balloons, "balloon_count": n,
            "uploaded_by": i.uploaded_by, "uploaded_at": _when(i.uploaded_at)}


def _brief(d: Document, project_names: dict[int, str]) -> dict[str, Any]:
    return {"id": d.id, "title": d.title, "template": d.template, "project_id": d.project_id,
            "project_name": project_names.get(d.project_id or 0, ""), "doc_no": (d.meta or {}).get("doc_no", ""),
            "revision": (d.meta or {}).get("revision", ""), "updated_at": _when(d.updated_at),
            "updated_by": d.edit_by or d.created_by, "created_by": d.created_by}


def _full(d: Document) -> dict[str, Any]:
    meta = d.meta or {}
    blocks = (d.content or {}).get("blocks", [])
    start = meta.get("number_start", 1)
    return {**_brief(d, {}), "meta": meta, "content": d.content or {"blocks": []}, "rev": d.edit_rev,
            "images": [_img_out(i) for i in d.images], "labels": B.row_labels(blocks, start),
            "figures": B.figure_numbers(blocks, start), "outline": B.outline(blocks, start)}


def _project_id(db: Session, me: User, pid: int | None) -> int | None:
    if not pid:
        return None
    if not can(me, "projects", "view"):
        raise HTTPException(403, tx("Bu işlem için yetkiniz yok"))
    project_or_404(db, pid)
    return pid


# ---------------------------------------------------------------- documents

class DocIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    template: str = Field(default="montaj", max_length=40)
    project_id: int | None = None


class DocSave(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    project_id: int | None = None
    meta: dict[str, Any] | None = None
    content: dict[str, Any] | None = None
    rev: int | None = None


@router.get("/meta")
def meta(_: User = Depends(view_level)) -> dict:
    """Ready-made templates, page formats, cover designs and picture kinds."""
    return {"templates": B.template_list(), "profiles": list(render.profiles()),
            "covers": render.cover_list(), "kinds": KINDS}


@router.get("")
def list_documents(project_id: int | None = Query(None), db: Session = Depends(get_db),
                   me: User = Depends(view_level)) -> list[dict]:
    q = select(Document).order_by(Document.updated_at.desc())
    if project_id:
        q = q.where(Document.project_id == project_id)
    docs = list(db.scalars(q))
    names = {p.id: p.name for p in db.scalars(select(Project))} if can(me, "projects", "view") else {}
    return [_brief(d, names) for d in docs]


@router.post("", status_code=201)
def create_document(body: DocIn, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    if body.template not in B.TEMPLATES:
        raise HTTPException(400, tx("Bilinmeyen şablon: {0}", body.template))
    pid = _project_id(db, me, body.project_id)
    meta_, content = B.from_template(body.template, body.title.strip())
    if pid:
        meta_["project"] = db.get(Project, pid).name
    d = Document(title=body.title.strip(), template=body.template, project_id=pid, meta=meta_, content=content,
                 created_by=me.username, edit_by=me.username)
    db.add(d)
    db.flush()
    audit.record(db, me, "document", d.id, "doküman", None, d.title, project_id=pid, action="create")
    db.commit()
    return {"id": d.id}


@router.get("/{doc_id}")
def get_document(doc_id: int, db: Session = Depends(get_db), _: User = Depends(view_level)) -> dict:
    return _full(_doc(db, doc_id))


@router.put("/{doc_id}")
def save_document(doc_id: int, body: DocSave, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    d = _doc(db, doc_id)
    conflict.claim(db, d, body.rev, me)
    if body.title is not None and body.title.strip():
        d.title = body.title.strip()
    if "project_id" in body.model_fields_set:
        d.project_id = _project_id(db, me, body.project_id)
    if body.meta is not None:
        m = B.clean_meta(body.meta)
        m["template"] = (d.meta or {}).get("template", d.template)
        d.meta = m
    if body.content is not None:
        d.content = B.clean_content(body.content)
    d.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(d)
    blocks = (d.content or {}).get("blocks", [])
    start = (d.meta or {}).get("number_start", 1)
    return {"rev": d.edit_rev, "updated_at": _when(d.updated_at), "labels": B.row_labels(blocks, start),
            "figures": B.figure_numbers(blocks, start), "outline": B.outline(blocks, start),
            "content": d.content}


@router.post("/{doc_id}/copy", status_code=201)
def copy_document(doc_id: int, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    src = _doc(db, doc_id)
    d = Document(title=f"{src.title} (kopya)"[:300], template=src.template, project_id=src.project_id,
                 meta=dict(src.meta or {}), content=dict(src.content or {}), created_by=me.username,
                 edit_by=me.username)
    db.add(d)
    db.flush()
    folder = get_settings().doc_dir / str(d.id)
    mapping: dict[int, int] = {}
    for i in src.images:
        if not Path(i.storage_path).is_file():
            continue
        n = DocImage(document_id=d.id, filename=i.filename, storage_path=str(uploads.clone(i.storage_path, folder)),
                     size=i.size, width=i.width, height=i.height, part_no=i.part_no, kind=i.kind, caption=i.caption,
                     balloons=i.balloons, uploaded_by=me.username)
        db.add(n)
        db.flush()
        mapping[i.id] = n.id
    d.content = _remap(d.content or {}, mapping)
    m = dict(d.meta or {})
    for k in ("logo_image_id", "cover_image_id"):
        m[k] = mapping.get(m.get(k) or 0)
    d.meta = m
    audit.record(db, me, "document", d.id, "doküman", None, d.title, project_id=d.project_id, action="create")
    db.commit()
    return {"id": d.id}


def _remap(content: dict, mapping: dict[int, int]) -> dict:
    out = []
    for b in content.get("blocks", []):
        b = dict(b)
        if b.get("type") == "figure":
            b["image_id"] = mapping.get(b.get("image_id") or 0)
        elif b.get("type") == "parts":
            b["rows"] = [{**r, "image_id": mapping.get(r.get("image_id") or 0)} for r in b.get("rows", [])]
        out.append(b)
    return {"blocks": out}


@router.delete("/{doc_id}")
def delete_document(doc_id: int, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    d = _doc(db, doc_id)
    paths = [i.storage_path for i in d.images]
    audit.record(db, me, "document", d.id, "doküman", d.title, None, project_id=d.project_id, action="delete")
    db.delete(d)
    db.commit()
    for p in paths:
        Path(p).unlink(missing_ok=True)
    shutil.rmtree(get_settings().doc_dir / str(doc_id), ignore_errors=True)
    return {"ok": True}


# ---------------------------------------------------------------- export

def _export_bytes(i: DocImage, labels: dict[str, str], side: int = EXPORT_SIDE) -> bytes | None:
    path = Path(i.storage_path)
    if not path.is_file():
        return None
    try:
        img = balloon.open_image(path)
    except Exception:                       # noqa: BLE001 - unreadable picture becomes a placeholder
        return None
    data = balloon.Balloons.from_dict(i.balloons)
    if data.items:
        img = balloon.draw(img, data, lambda it: labels.get(it.row or "", "") if it.row else it.text)
    if max(img.size) > side:
        k = side / max(img.size)
        img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))))
    buf = io.BytesIO()
    if data.items or i.filename.lower().endswith((".png", ".gif", ".bmp", ".tif", ".tiff")):
        img.save(buf, "PNG")
    else:
        img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


@router.get("/{doc_id}/docx")
def export_docx(doc_id: int, db: Session = Depends(get_db), _: User = Depends(_file_user)) -> Response:
    d = _doc(db, doc_id)
    meta_ = d.meta or {}
    blocks = (d.content or {}).get("blocks", [])
    labels = B.row_labels(blocks, meta_.get("number_start", 1))
    big = {b.get("image_id") for b in blocks if b.get("type") == "figure"}
    big |= {meta_.get("logo_image_id"), meta_.get("cover_image_id")}
    cells = {r.get("image_id") for b in blocks if b.get("type") == "parts" for r in b.get("rows", [])}
    images: dict[int, bytes] = {}
    small: dict[int, bytes] = {}
    orphans: list[str] = []
    for i in d.images:
        if i.id in big or i.id in cells:
            gone = [x.row for x in balloon.Balloons.from_dict(i.balloons).items if x.row and x.row not in labels]
            if gone and i.id in big:
                orphans.append(tx("{0}: {1} balonun ürün tablosu satırı silinmiş", i.filename, len(gone)))
        if i.id in big:
            data = _export_bytes(i, labels)
            if data:
                images[i.id] = data
        if i.id in cells:
            data = _export_bytes(i, labels, CELL_SIDE)
            if data:
                small[i.id] = data
    data = render.build({**meta_, "title": meta_.get("title") or d.title}, d.content or {}, images,
                        logo=images.get(meta_.get("logo_image_id") or 0),
                        cover_image=images.get(meta_.get("cover_image_id") or 0), cell_images=small, orphans=orphans)
    stem = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", (meta_.get("doc_no") or d.title or "dokuman").strip())[:120]
    name = f"{stem}_Rev{meta_.get('revision') or '00'}.docx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
                             "Cache-Control": "no-store"})


# ---------------------------------------------------------------- units from the project BOM

def _bom(db: Session, d: Document, me: User) -> Bom:
    if not d.project_id:
        raise HTTPException(400, tx("Dokümana proje bağlı değil; birim eklemek için önce bir proje seçin."))
    if not can(me, "projects", "view"):
        raise HTTPException(403, tx("Bu işlem için yetkiniz yok"))
    project = project_or_404(db, d.project_id)
    v = db.get(BomVersion, project.current_version_id) if project.current_version_id else None
    path = Path(v.file_path) if v and v.file_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, tx("Projenin onaylı BOM dosyası bulunamadı: {0}", project.name))
    try:
        return load_bom(path.read_bytes(), v.filename)
    except (ValueError, UnicodeError, KeyError) as e:
        raise HTTPException(400, tx(str(e)) if str(e) else tx("BOM okunamadı.")) from e


def _names(db: Session, part_nos: set[str]) -> dict[str, str]:
    if not part_nos:
        return {}
    return {n.part_no: n.name for n in db.scalars(select(PartName).where(PartName.part_no.in_(part_nos)))}


@router.get("/{doc_id}/units")
def bom_units(doc_id: int, db: Session = Depends(get_db), me: User = Depends(view_level)) -> list[dict]:
    """Assemblies of the project's approved BOM, in BOM order, with the sections already in the document."""
    d = _doc(db, doc_id)
    bom = _bom(db, d, me)
    asm = [ln for ln in bom.lines if ln.is_assembly]
    names = _names(db, {ln.stem for ln in asm} | {bom.lines[ln.parent].stem for ln in asm if ln.parent is not None})
    used = {(b.get("unit") or {}).get("part_no") for b in (d.content or {}).get("blocks", []) if b.get("unit")}
    out, seen = [], set()
    for ln in asm:
        if ln.stem in seen:                 # the same assembly used twice is one section
            continue
        seen.add(ln.stem)
        kids = [c for c in bom.lines if c.parent == ln.index]
        parent = bom.lines[ln.parent].stem if ln.parent is not None else ""
        out.append({"part_no": ln.stem, "name": names.get(ln.stem, ""), "level": ln.level, "depth": ln.depth,
                    "parent": parent, "parent_name": names.get(parent, ""), "qty": ln.qty, "children": len(kids),
                    "in_document": ln.stem in used})
    return out


class UnitIn(BaseModel):
    part_no: str = Field(min_length=1, max_length=200)


def unit_rows(bom: Bom, part_no: str, names: dict[str, str], pictures: dict[str, int]) -> list[dict]:
    """Direct children of the first `part_no` line: parts in BOM order, same fasteners merged."""
    line = next((ln for ln in bom.lines if ln.is_assembly and ln.stem == part_no), None)
    if line is None:
        return []
    clf = Classifier()
    rows: list[dict] = []
    fast: dict[tuple, dict] = {}
    for c in (x for x in bom.lines if x.parent == line.index):
        f = clf.match(c.name)
        if f is not None:
            key = f.key
            if key in fast:
                fast[key]["_qty"] += c.qty
                continue
            row = {"part_no": "-", "name": " ".join(x for x in (f.definition, f.standard, f.size) if x),
                   "_qty": c.qty, "torque": "", "image_id": None}
            fast[key] = row
            rows.append(row)
        else:
            rows.append({"part_no": c.stem, "name": names.get(c.stem, ""), "_qty": c.qty, "torque": "",
                         "image_id": pictures.get(c.stem)})
    for r in rows:
        q = r.pop("_qty")
        r["qty"] = str(int(q)) if float(q).is_integer() else f"{q:g}"
    return rows


@router.post("/{doc_id}/units")
def unit_section(doc_id: int, body: UnitIn, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    """The blocks of a standard unit section for `part_no` (the editor inserts them where the user wants)."""
    d = _doc(db, doc_id)
    bom = _bom(db, d, me)
    line = next((ln for ln in bom.lines if ln.is_assembly and ln.stem == body.part_no), None)
    if line is None:
        raise HTTPException(404, tx("BOM'da bu montaj yok: {0}", body.part_no))
    parent = bom.lines[line.parent].stem if line.parent is not None else ""
    kids = {x.stem for x in bom.lines if x.parent == line.index}
    names = _names(db, kids | {line.stem, parent})
    pictures: dict[str, int] = {}
    for i in d.images:                      # a part picture (or an assembly view) per part number
        if i.part_no and i.kind in ("parca", "montaj") and i.part_no not in pictures:
            pictures[i.part_no] = i.id
    rows = unit_rows(bom, body.part_no, names, pictures)
    blocks = B.unit_blocks(line.stem, names.get(line.stem, ""), parent, names.get(parent, ""), rows)
    # put the assembly views of this unit into its figures when they are already uploaded
    views = {k: next((i.id for i in d.images if i.part_no == line.stem and i.kind == k), None)
             for k in ("yer", "kademe", "montaj")}
    figs = [b for b in blocks if b["type"] == "figure"]
    if figs and views["yer"]:
        figs[0]["image_id"] = views["yer"]
    if len(figs) > 1 and (views["kademe"] or views["montaj"]):
        figs[1]["image_id"] = views["kademe"] or views["montaj"]
    return {"blocks": blocks}


# ---------------------------------------------------------------- pictures

def _manifest(data: bytes) -> dict[str, tuple[str, str]]:
    """GorselAktar manifest.tsv: image file name -> (part_no, kind)."""
    text = decode(data)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE) if any(c.strip() for c in r)]
    if not rows:
        return {}
    head = [re.sub(r"[^a-z]", "", h.lower()) for h in rows[0]]
    col = {k: head.index(k) for k in ("image", "kind", "partno", "stage") if k in head}
    if "image" not in col:
        return {}
    kinds = {"assembly": "montaj", "subassembly": "montaj", "stage": "kademe", "part": "parca"}
    out = {}
    for r in rows[1:]:
        get = lambda k: r[col[k]].strip() if k in col and col[k] < len(r) else ""   # noqa: E731
        name = Path(get("image").replace("\\", "/")).name.lower()
        if name:
            out[name] = (get("partno"), kinds.get(get("kind").lower(), "diger"))
    return out


async def _small_read(f: UploadFile) -> bytes:
    data = await f.read(MAX_MANIFEST_MB * 1024 * 1024 + 1)
    if len(data) > MAX_MANIFEST_MB * 1024 * 1024:
        raise HTTPException(413, tx("Dosya çok büyük (en fazla {0} MB).", MAX_MANIFEST_MB))
    return data


def classify(filename: str, known: list[str], assemblies: set[str], manifest: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """(part_no, kind) of an uploaded picture: manifest first, then the file name against BOM part numbers."""
    m = manifest.get(filename.lower())
    if m and (m[0] or m[1] != "diger"):
        return m
    stem = Path(filename).stem
    low = stem.lower()
    part = next((k for k in known if k.lower() == low), "")
    if not part:
        hits = [k for k in known if k and k.lower() in low]
        part = max(hits, key=len) if hits else ""
    if _WHERE.search(low):
        kind = "yer"
    elif _STAGE.search(low):
        kind = "kademe"
    elif part:
        kind = "montaj" if part in assemblies else "parca"
    elif filename.lower().endswith((".jpg", ".jpeg")):
        kind = "foto"
    else:
        kind = "diger"
    return part, kind


def _known_parts(db: Session, d: Document, me: User) -> tuple[list[str], set[str]]:
    if not d.project_id or not can(me, "projects", "view"):
        return [], set()
    try:
        bom = _bom(db, d, me)
    except HTTPException:
        return [], set()
    stems = sorted({ln.stem for ln in bom.lines}, key=len, reverse=True)
    return stems, {ln.stem for ln in bom.lines if ln.is_assembly}


@router.post("/{doc_id}/images", status_code=201)
async def upload_images(doc_id: int, files: list[UploadFile] = File(...), manifest: UploadFile | None = File(None),
                        db: Session = Depends(get_db), me: User = Depends(edit_level)) -> list[dict]:
    """Pictures (several at once). A GorselAktar manifest.tsv, sent as `manifest` or among the files, tells each
    picture's part number and kind; otherwise the file name is matched against the project BOM."""
    d = _doc(db, doc_id)
    man: dict[str, tuple[str, str]] = {}
    pics = []
    for f in files:
        name = uploads.safe_name(f.filename, "gorsel.png")
        if name.lower().endswith((".tsv", ".txt", ".csv")):
            man.update(_manifest(await _small_read(f)))
        else:
            pics.append((f, name))
    if manifest is not None and manifest.filename:
        man.update(_manifest(await _small_read(manifest)))
    count = db.scalar(select(func.count()).select_from(DocImage).where(DocImage.document_id == d.id)) or 0
    if count + len(pics) > MAX_IMAGES:
        raise HTTPException(400, tx("Bir dokümanda en fazla {0} görsel olabilir.", MAX_IMAGES))
    for _f, name in pics:
        if uploads.ext_of(name) not in IMAGE_EXTS:
            raise HTTPException(400, tx("{0}: yalnızca resim dosyası yüklenebilir (PNG, JPG, WEBP, BMP, TIFF)", name))
    known, assemblies = _known_parts(db, d, me)
    folder = get_settings().doc_dir / str(d.id)
    out, written = [], []
    try:
        for f, name in pics:
            try:
                path, size = await uploads.store(f, folder, MAX_IMAGE_MB)
            except uploads.UploadTooLarge as e:
                raise HTTPException(413, str(e)) from e
            written.append(path)
            try:
                img = balloon.open_image(path)
            except Exception as e:          # noqa: BLE001
                raise HTTPException(400, tx("{0}: resim açılamadı", name)) from e
            part, kind = classify(name, known, assemblies, man)
            i = DocImage(document_id=d.id, filename=name, storage_path=str(path), size=size, width=img.width,
                         height=img.height, part_no=part, kind=kind, caption="", uploaded_by=me.username)
            db.add(i)
            db.flush()
            out.append(_img_out(i))
        db.commit()
    except BaseException:
        db.rollback()
        for p in written:
            p.unlink(missing_ok=True)
        raise
    return out


def _thumb(i: DocImage, side: int) -> Path:
    """A small JPEG/PNG of the picture, made once next to it (thumbs/<id>_<side>)."""
    src = Path(i.storage_path)
    out = src.parent / "thumbs" / f"{i.id}_{side}.png"
    if not out.is_file() or out.stat().st_mtime < src.stat().st_mtime:
        img = balloon.open_image(src)
        img.thumbnail((side, side))
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        img.save(tmp, "PNG")
        tmp.replace(out)
    return out


@router.get("/{doc_id}/images/{image_id}/file")
def image_file(doc_id: int, image_id: int, balloons: bool = Query(False), w: int | None = Query(None),
               db: Session = Depends(get_db), _: User = Depends(_file_user)) -> Response:
    """The picture; with balloons=1 the balloons are drawn on it (PNG); w = longest side of a smaller copy."""
    d = _doc(db, doc_id)
    i = _image(db, d, image_id)
    if not Path(i.storage_path).is_file():
        raise HTTPException(404, tx("Dosya bulunamadı"))
    side = min((s for s in THUMB_SIDES if s >= w), default=THUMB_SIDES[-1]) if w else None
    if side and not balloons and max(i.width, i.height) > side:
        return FileResponse(_thumb(i, side), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})
    if balloons:
        blocks = (d.content or {}).get("blocks", [])
        data = _export_bytes(i, B.row_labels(blocks, (d.meta or {}).get("number_start", 1)), side or EXPORT_SIDE)
        if data is None:
            raise HTTPException(400, tx("{0}: resim açılamadı", i.filename))
        return Response(data, media_type="image/png" if data[:4] == b"\x89PNG" else "image/jpeg",
                        headers={"Cache-Control": "no-store"})
    media, _inline = uploads.media_for(i.filename)
    if not media.startswith("image/"):     # tiff and others: send a PNG the browser can show
        data = balloon.to_png(balloon.open_image(i.storage_path))
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
    return FileResponse(i.storage_path, media_type=media, content_disposition_type="inline",
                        headers={"Cache-Control": "private, max-age=86400"})


class ImageIn(BaseModel):
    caption: str | None = Field(default=None, max_length=500)
    part_no: str | None = Field(default=None, max_length=200)
    kind: str | None = Field(default=None, max_length=20)
    balloons: dict[str, Any] | None = None


@router.put("/{doc_id}/images/{image_id}")
def update_image(doc_id: int, image_id: int, body: ImageIn, db: Session = Depends(get_db),
                 me: User = Depends(edit_level)) -> dict:
    d = _doc(db, doc_id)
    i = _image(db, d, image_id)
    if body.caption is not None:
        i.caption = body.caption.strip()
    if body.part_no is not None:
        i.part_no = body.part_no.strip()
    if body.kind is not None:
        if body.kind not in KINDS:
            raise HTTPException(400, tx("Bilinmeyen görsel türü: {0}", body.kind))
        i.kind = body.kind
    if "balloons" in body.model_fields_set:
        i.balloons = balloon.Balloons.from_dict(body.balloons).to_dict() if body.balloons else None
    db.commit()
    return _img_out(i)


@router.delete("/{doc_id}/images/{image_id}")
def delete_image(doc_id: int, image_id: int, db: Session = Depends(get_db), me: User = Depends(edit_level)) -> dict:
    d = _doc(db, doc_id)
    i = _image(db, d, image_id)
    path = i.storage_path
    db.delete(i)
    db.commit()
    Path(path).unlink(missing_ok=True)
    for t in (Path(path).parent / "thumbs").glob(f"{image_id}_*.png"):
        t.unlink(missing_ok=True)
    return {"ok": True}


class LayoutIn(BaseModel):
    targets: list[list[float]] = Field(max_length=balloon.MAX_ITEMS)
    labels: list[str] = Field(max_length=balloon.MAX_ITEMS)
    style: dict[str, Any] | None = None
    fixed: list[dict[str, Any]] = Field(default_factory=list, max_length=balloon.MAX_ITEMS)


@router.post("/{doc_id}/images/{image_id}/layout")
def layout(doc_id: int, image_id: int, body: LayoutIn, db: Session = Depends(get_db),
           _: User = Depends(edit_level)) -> dict:
    """Circle positions for balloon targets: all together, or one by one around `fixed` balloons."""
    d = _doc(db, doc_id)
    i = _image(db, d, image_id)
    if len(body.targets) != len(body.labels) or any(len(t) != 2 for t in body.targets):
        raise HTTPException(400, tx("Geçersiz balon listesi"))
    img = balloon.open_image(i.storage_path)
    style = balloon.Style.from_dict(body.style)
    fixed = []
    for f in body.fixed:
        try:
            fixed.append(((float(f["target"][0]), float(f["target"][1])),
                          (float(f["circle"][0]), float(f["circle"][1])), str(f.get("label") or "")))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    circles = balloon.layout(img, [(t[0], t[1]) for t in body.targets], body.labels, style, fixed or None)
    return {"circles": [[round(x, 1), round(y, 1)] for x, y in circles]}
