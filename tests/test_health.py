from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import app, create_app


def test_offline_startup_and_health():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "ok"}
        assert Path("var/talent.db").is_file()
        with app.state.engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_damaged_database_returns_503_without_details(tmp_path):
    database = tmp_path / "private.db"
    database.write_bytes(b"invalid sqlite content")
    settings = Settings(database_url=f"sqlite:///{database}")
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")
        assert response.status_code == 503
        assert response.json() == {"status": "error", "database": "unavailable"}
