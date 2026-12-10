import time

from sqlalchemy import insert, update


def test_worker_claim_is_exclusive_and_expired_lease_can_resume(tmp_path):
    import pytest
    from ledgerlens.db import connect, documents, initialize
    from ledgerlens.settings import Settings
    from ledgerlens.worker import LeaseLost, checkpoint, claim

    cfg = Settings(f"sqlite:///{tmp_path}/q.db", tmp_path / "blobs", tmp_path / "users")
    engine = connect(cfg)
    initialize(engine)
    try:
        with engine.begin() as c:
            pk = c.execute(
                insert(documents).values(filename="x.csv", format="csv", sha256="a" * 64, bytes=5)
            ).inserted_primary_key[0]
        d = claim(cfg, engine)
        assert d["id"] == pk and d["lease_id"]
        assert claim(cfg, engine) is None
        with engine.begin() as c:
            c.execute(update(documents).where(documents.c.id == pk).values(lease_until=time.time() - 1))
        newer = claim(cfg, engine)
        assert newer["lease_id"] != d["lease_id"] and newer["attempts"] == 2
        with pytest.raises(LeaseLost), engine.begin() as c:
            checkpoint(c, cfg, d, stage="extracting")
    finally:
        engine.dispose()
