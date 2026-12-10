import hashlib
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from .db import documents, record

FORMATS = {"pdf", "png", "jpg", "jpeg", "tif", "tiff", "xlsx", "xls", "csv"}
# Leading bytes can rule out a declared format, but cannot prove a file is valid.
# Among supported formats only XLSX uses ZIP and only legacy XLS uses OLE.
_BINARY_HEADERS = {
    "pdf": (b"%PDF-",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "tiff": (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"),
    "xlsx": (b"PK\x03\x04",),
    "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}
PUBLIC = (
    "id",
    "filename",
    "format",
    "status",
    "stage",
    "pages_done",
    "invoice_count",
    "needs_review",
    "created_at",
    "error",
    "bytes",
    "attempts",
)


def public(row):
    return {k: row[k] for k in PUBLIC}


def storage_path(cfg, row):
    return cfg.storage / f"{row['id']}.{row['format']}"


def _fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def stage_files(cfg, files):
    if not files or len(files) > cfg.max_files:
        raise HTTPException(422, f"Choose between 1 and {cfg.max_files} files.")
    staged = []
    paths = []
    try:
        total = 0
        for f in files:
            name = unicodedata.normalize("NFKC", (f.filename or "").replace("\\", "/").split("/")[-1])
            name = re.sub(r"[\x00-\x1f\x7f]", "", name)[:200].strip()
            ext = Path(name).suffix.lower().lstrip(".")
            if ext not in FORMATS:
                raise HTTPException(415, "Allowed formats: PDF, JPG, PNG, TIFF, XLSX, XLS and CSV.")
            ext = {"jpeg": "jpg", "tif": "tiff"}.get(ext, ext)
            digest = hashlib.sha256()
            size = 0
            header = b""
            fd, tmp = tempfile.mkstemp(dir=cfg.storage, prefix=".upload-")
            paths.append(Path(tmp))
            with os.fdopen(fd, "wb") as dest:
                while part := f.file.read(1024 * 1024):
                    size += len(part)
                    total += len(part)
                    if size > cfg.max_file or total > cfg.max_request:
                        raise HTTPException(413, "File or batch size limit exceeded.")
                    if len(header) < 8:
                        header += part[: 8 - len(header)]
                    digest.update(part)
                    dest.write(part)
                if any(fmt != ext and header.startswith(magic) for fmt, magic in _BINARY_HEADERS.items()):
                    raise HTTPException(415, "File signature conflicts with its extension.")
                dest.flush()
                os.fsync(dest.fileno())
            if size == 0:
                raise HTTPException(422, "Empty file received.")
            staged.append((Path(tmp), name, ext, size, digest.hexdigest()))
        return staged
    except BaseException:
        for p in paths:
            p.unlink(missing_ok=True)
        raise


def _publish_batch(cfg, c, staged):
    """Undo these renames only on errors known to precede the outer COMMIT."""
    moved = []
    receipts = {}
    try:
        # Acquire unique-index entries in the same order across batches. Stable ties keep the
        # first submitted filename. Each staged path identifies one input, even for identical bytes.
        for tmp, name, ext, size, digest in sorted(staged, key=lambda item: item[-1]):
            by_digest = select(documents).where(documents.c.sha256 == digest)
            existing = c.execute(by_digest).mappings().first()
            duplicate = existing is not None
            if existing is None:
                doc_id = str(uuid4())
                try:
                    with c.begin_nested():
                        c.execute(
                            insert(documents).values(
                                id=doc_id, filename=name, format=ext, bytes=size, sha256=digest
                            )
                        )
                except IntegrityError:
                    existing = c.execute(by_digest).mappings().one()
                    duplicate = True
                else:
                    existing = c.execute(select(documents).where(documents.c.id == doc_id)).mappings().one()
                    dest = storage_path(cfg, existing)
                    os.replace(tmp, dest)
                    moved.append(dest)
                    record(c, doc_id, "queued", "Original stored; awaiting worker.")
            receipts[tmp] = {**public(existing), "duplicate": duplicate}
        if moved:
            # File fsync in stage_files covers contents, not the names installed by rename.
            _fsync_directory(cfg.storage)
        return [receipts[tmp] for tmp, *_ in staged]
    except BaseException:
        for p in moved:
            p.unlink(missing_ok=True)
        raise


def accept(cfg, db, files):
    staged = stage_files(cfg, files)
    try:
        with db.begin() as c:
            if db.dialect.name == "sqlite":
                c.exec_driver_sql("BEGIN IMMEDIATE")
            result = _publish_batch(cfg, c, staged)
        # A commit error can mean a lost acknowledgement. Never unlink finals here.
        return {"documents": result}
    finally:
        for tmp, *_ in staged:
            tmp.unlink(missing_ok=True)
