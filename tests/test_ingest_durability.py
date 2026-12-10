"""Private originals and the queue share a commit boundary, not a filesystem transaction."""

import os
import stat
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from threading import Barrier

import pytest
from fastapi import HTTPException
from ledgerlens import storage
from ledgerlens.db import connect, documents, events, initialize
from ledgerlens.settings import Settings
from sqlalchemy import event, select
from starlette.datastructures import UploadFile


@pytest.fixture
def store(tmp_path, request):
    url = f"sqlite:///{tmp_path}/ingest.db"
    if os.getenv("LEDGERLENS_ISOLATED_PG") == "1":
        url = request.getfixturevalue("auth_database")  # Guarded Unix-socket cluster, fresh schema.
    cfg = Settings(url, tmp_path / "originals", tmp_path / "users.json")
    engine = connect(cfg)
    try:
        initialize(engine)
        yield cfg, engine
    finally:
        engine.dispose()


def upload(name, data):
    return UploadFile(BytesIO(data), filename=name)


@pytest.mark.parametrize(
    ("header", "wrong", "right", "canonical"),
    [
        (b"%PDF-1.7\n", "csv", "pdf", "pdf"),
        (b"\x89PNG\r\n\x1a\n", "pdf", "png", "png"),
        (b"\xff\xd8\xff\xe0", "png", "jpeg", "jpg"),
        (b"II*\0", "jpg", "tif", "tiff"),
        (b"PK\x03\x04", "xls", "xlsx", "xlsx"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "csv", "xls", "xls"),
    ],
)
def test_contradictory_extension_cannot_claim_the_digest(store, header, wrong, right, canonical):
    cfg, engine = store
    with pytest.raises(HTTPException) as error:
        storage.accept(cfg, engine, [upload("other.csv", b"other"), upload(f"wrong.{wrong}", header)])
    assert error.value.status_code == 415
    assert not list(cfg.storage.iterdir())
    with engine.connect() as c:
        assert not c.execute(select(documents.c.id)).all()
        assert not c.execute(select(events.c.id)).all()

    [receipt] = storage.accept(cfg, engine, [upload(f"right.{right}", header)])["documents"]
    assert not receipt["duplicate"] and receipt["format"] == canonical
    assert storage.storage_path(cfg, receipt).read_bytes() == header


def test_new_files_and_their_final_names_are_synced_before_commit(store, monkeypatch):
    cfg, engine = store
    real_sync = os.fsync
    synced_files = set()
    synced_names = set()

    def sync(fd):
        real_sync(fd)
        info = os.fstat(fd)
        if os.path.samestat(info, cfg.storage.stat()):
            synced_names.update(cfg.storage.glob("*.csv"))
        elif stat.S_ISREG(info.st_mode):
            synced_files.add((info.st_dev, info.st_ino, info.st_size))

    monkeypatch.setattr(os, "fsync", sync)

    @event.listens_for(engine, "commit")
    def before_commit(_):
        finals = set(cfg.storage.glob("*.csv"))
        assert len(finals) == 2
        for path in finals:
            info = path.stat()
            assert (info.st_dev, info.st_ino, info.st_size) in synced_files, "original contents not synced"
        assert finals <= synced_names, "final names not synced before database commit"

    storage.accept(cfg, engine, [upload("one.csv", b"one"), upload("two.csv", b"two")])


@pytest.mark.parametrize("committed", [True, False], ids=["lost-ack", "not-committed"])
def test_uncertain_commit_keeps_finals_and_cleans_staging(store, monkeypatch, committed):
    cfg, engine = store
    commit = engine.dialect.do_commit

    def lose_ack(conn):
        if committed:
            commit(conn)
        else:
            conn.rollback()
        raise ConnectionError("commit outcome unknown")

    with monkeypatch.context() as m:
        m.setattr(engine.dialect, "do_commit", lose_ack)
        with pytest.raises(ConnectionError, match="outcome unknown"):
            storage.accept(cfg, engine, [upload("one.csv", b"one"), upload("copy.csv", b"one")])

    [original] = cfg.storage.iterdir()  # A final, not a duplicate's .upload-* temp.
    assert original.suffix == ".csv" and original.read_bytes() == b"one"
    with engine.connect() as c:
        ids = c.execute(select(documents.c.id)).scalars().all()
        queued = c.execute(select(events.c.document_id)).scalars().all()
    assert ids == queued == ([original.stem] if committed else [])
    [receipt] = storage.accept(cfg, engine, [upload("retry.csv", b"one")])["documents"]
    assert receipt["duplicate"] is committed
    assert (receipt["id"] == original.stem) is committed
    assert original.read_bytes() == storage.storage_path(cfg, receipt).read_bytes() == b"one"


@pytest.mark.parametrize("failure", ["staged file sync", "second rename", "queue event", "directory sync"])
def test_known_precommit_failure_rolls_back_only_this_batch(store, monkeypatch, failure):
    cfg, engine = store
    [old] = storage.accept(cfg, engine, [upload("existing.csv", b"keep")])["documents"]
    real_sync, real_rename = os.fsync, os.replace
    renames = 0

    def sync(fd):
        directory = stat.S_ISDIR(os.fstat(fd).st_mode)
        if failure == ("directory sync" if directory else "staged file sync"):
            raise OSError(failure)
        real_sync(fd)

    def rename(src, dst):
        nonlocal renames
        renames += 1
        if renames == 2 and failure == "second rename":
            raise OSError(failure)
        real_rename(src, dst)

    def fail_record(*args):
        raise OSError(failure)

    if failure == "queue event":
        monkeypatch.setattr(storage, "record", fail_record)
    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(os, "replace", rename)
    with pytest.raises(OSError, match=failure):
        storage.accept(
            cfg, engine, [upload("copy.csv", b"keep"), upload("a.csv", b"a"), upload("b.csv", b"b")]
        )

    [remaining] = cfg.storage.iterdir()
    assert remaining == storage.storage_path(cfg, old) and remaining.read_bytes() == b"keep"
    with engine.connect() as c:
        assert c.execute(select(documents.c.id)).scalars().all() == [old["id"]]
        assert c.execute(select(events.c.document_id)).scalars().all() == [old["id"]]


def inserted_digest(ctx):
    if ctx.isinsert and ctx.compiled.statement.table is documents:
        return ctx.compiled_parameters[0]["sha256"]


def test_digest_insert_order_is_independent_of_receipt_order(store):
    cfg, engine = store
    claims = []

    @event.listens_for(engine, "before_cursor_execute")
    def observe(conn, cursor, statement, params, ctx, many):
        if digest := inserted_digest(ctx):
            claims.append(digest)

    low, high = sorted((b"one", b"two"), key=lambda data: sha256(data).digest())
    receipts = storage.accept(
        cfg,
        engine,
        [upload(r"C:\sender\z-first.csv", high), upload("second.csv", low), upload("a-copy.csv", high)],
    )["documents"]
    assert claims == [sha256(low).hexdigest(), sha256(high).hexdigest()]
    assert [(r["filename"], r["duplicate"]) for r in receipts] == [
        ("z-first.csv", False),
        ("second.csv", False),
        ("z-first.csv", True),
    ]
    assert receipts[0]["id"] == receipts[2]["id"] != receipts[1]["id"]


def test_concurrent_reversed_batches_share_one_original_and_queue_event_per_digest(store):
    cfg, engine = store
    gate = Barrier(2, timeout=10)
    if engine.dialect.name == "postgresql":
        first = {}

        @event.listens_for(engine, "before_cursor_execute")
        def align_claims(conn, cursor, statement, params, ctx, many):
            digest = inserted_digest(ctx)
            if not digest:
                return
            if conn not in first:
                first[conn] = digest
                gate.wait()  # Both transactions saw a miss; neither has reserved its first digest yet.
            elif len(set(first.values())) == 2:
                # Opposite first locks: each must hold its first before either can request its second.
                gate.wait()

    a, b = ("a.csv", b"a"), ("b.csv", b"b")

    def submit(batch):
        gate.wait()
        return storage.accept(cfg, engine, [upload(*item) for item in batch])["documents"]

    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(submit, [(a, b), (b, a)])

    expected_files = {}
    ids = []
    for (name, data), x, y in zip((a, b), left, reversed(right), strict=True):
        assert x["filename"] == y["filename"] == name
        assert x["id"] == y["id"] and {x["duplicate"], y["duplicate"]} == {False, True}
        ids.append(x["id"])
        expected_files[f"{x['id']}.csv"] = data
    assert {p.name: p.read_bytes() for p in cfg.storage.iterdir()} == expected_files
    with engine.connect() as c:
        assert sorted(c.execute(select(documents.c.id)).scalars()) == sorted(ids)
        assert sorted(c.execute(select(events.c.document_id, events.c.stage))) == sorted(
            (i, "queued") for i in ids
        )
