def test_account_rotation_fails_closed_without_a_shared_default(tmp_path):
    import secrets

    from ledgerlens.accounts import save_user, verify

    path = tmp_path / "users.json"
    first, second = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    assert not verify(path, "reader", first)
    save_user(path, "reader", first)
    assert verify(path, "reader", first) and not verify(path, "bad", first)
    assert first not in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    save_user(path, "reader", second)
    assert verify(path, "reader", second) and not verify(path, "reader", first)
