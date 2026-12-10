import secrets

from sqlalchemy.engine import make_url


def test_secret_file_config_round_trips_non_url_safe_database_password(tmp_path, monkeypatch):
    from ledgerlens.settings import Settings

    pw = secrets.token_urlsafe(16) + ":/@!"
    f = tmp_path / "password"
    f.write_text(pw + "\n")
    monkeypatch.setenv("LEDGERLENS_DB_PASSWORD_FILE", str(f))
    monkeypatch.setenv("DATABASE_HOST", "db")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    url = make_url(Settings.from_env().database)
    assert url.drivername == "postgresql+psycopg" and url.host == "db" and url.password == pw
