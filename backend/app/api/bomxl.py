"""BOM → Excel: SolidWorks BOM files (or a project's current BOM) to a fastener + parts list workbook.

The workbook stays Turkish on purpose (its formulas and drop-down lists compare Turkish values), like the
tracking workbook. Warnings go out as kind + name; the UI translates the text.
"""
from __future__ import annotations

import io
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..core.bomxl.book import build_workbook, default_filename
from ..core.bomxl.model import Bom, load_bom, preview
from ..core.xlsxguard import check_xlsx
from ..models import BomVersion, User
from ..permissions import can, require
from ..services.tracking import read_upload_sync
from .deps import get_db, project_or_404
from .gridexport import _save
from app.core.i18n import tx

router = APIRouter(prefix="/bom-excel", tags=["bom-excel"])
parts_view = require("parts", "view")
MAX_FILES = 20
MAX_MB = 50
EXTS = (".csv", ".txt", ".tsv", ".xlsx", ".xlsm")


def _parse(name: str, data: bytes) -> Bom:
    if name.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        check_xlsx(io.BytesIO(data))
    try:
        return load_bom(data, name)
    except (ValueError, UnicodeError, KeyError) as e:
        raise ValueError(tx(str(e)) if str(e) else tx("BOM okunamadı.")) from e


def _project_bom(db: Session, pid: int) -> tuple[str, bytes]:
    project = project_or_404(db, pid)
    v = db.get(BomVersion, project.current_version_id) if project.current_version_id else None
    path = Path(v.file_path) if v and v.file_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, tx("Projenin onaylı BOM dosyası bulunamadı: {0}", project.name))
    return v.filename, path.read_bytes()


def _collect(db: Session, me: User, files: list[UploadFile], project_ids: str) -> tuple[list[Bom], list[dict]]:
    if len(files) > MAX_FILES:
        raise HTTPException(400, tx("En fazla {0} dosya yüklenebilir.", MAX_FILES))
    sources: list[tuple[str, bytes]] = []
    for f in files:
        name = Path(f.filename or "bom.csv").name
        if not name.lower().endswith(EXTS):
            raise HTTPException(400, tx("Desteklenmeyen dosya türü: {0}", name))
        sources.append((name, read_upload_sync(f, MAX_MB)))
    pids = [int(x) for x in project_ids.split(",") if x.strip().isdigit()] if project_ids else []
    if pids:
        if not can(me, "projects", "view"):
            raise HTTPException(403, tx("Bu işlem için yetkiniz yok"))
        sources += [_project_bom(db, pid) for pid in pids]
    boms, errors = [], []
    for name, data in sources:
        try:
            boms.append(_parse(name, data))
        except ValueError as e:
            errors.append({"file": name, "error": str(e)})
    return boms, errors


@router.post("/preview")
def preview_files(files: list[UploadFile] = File(default=[]), project_ids: str = Form(""),
                  db: Session = Depends(get_db), me: User = Depends(parts_view)) -> dict:
    """What the workbook will contain: counts per BOM and the warnings, without building it."""
    boms, errors = _collect(db, me, files, project_ids)
    out = []
    for b in boms:
        p = preview(b)
        p.pop("source", None)
        p["file"] = b.source
        for w in p["warnings"]:
            w.pop("text", None)
        out.append(p)
    return {"boms": out, "errors": errors, "file_name": default_filename(boms) if boms else ""}


@router.post("/build")
def build(files: list[UploadFile] = File(default=[]), project_ids: str = Form(""), merge: bool = Form(False),
          db: Session = Depends(get_db), me: User = Depends(parts_view)) -> dict:
    """Builds the workbook and returns an id; the file is fetched with GET /export/grid/{id}?name=…"""
    boms, errors = _collect(db, me, files, project_ids)
    if errors:
        raise HTTPException(400, "; ".join(f"{e['file']}: {e['error']}" for e in errors))
    if not boms:
        raise HTTPException(400, tx("BOM dosyası seçilmedi."))
    wb = build_workbook(boms, merge_fasteners=merge)
    name = default_filename(boms)
    return {"id": _save(wb, me.id), "name": name[:-5] if name.endswith(".xlsx") else name}
