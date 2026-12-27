import json
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import make_url

from backend.models import Base, Job
from backend.services.timeline import install


def create_database(database_url: str) -> Engine:
    url = make_url(database_url)
    Path(url.database).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    engine = create_engine(url, hide_parameters=True)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    return engine


def check_database(engine: Engine) -> None:
    # Read the schema so that a corrupt SQLite file also fails the health check.
    with engine.connect() as connection:
        connection.exec_driver_sql("SELECT count(*) FROM sqlite_schema").scalar_one()


def initialize_database(engine: Engine) -> None:
    jobs_file = Path(__file__).resolve().parents[1] / "fixtures/jobs.json"
    jobs = json.loads(jobs_file.read_text(encoding="utf-8"))
    with engine.begin() as connection:
        Base.metadata.create_all(connection)
        install(connection)
        connection.execute(
            insert(Job).on_conflict_do_nothing(index_elements=["code"]), jobs
        )
