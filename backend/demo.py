"""Start a disposable offline demo, with one application left for manual sync."""

import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import uvicorn

from backend.config import Settings
from backend.database import create_database, initialize_database
from backend.integrations.local import ROOT, LocalMail, LocalModel
from backend.main import create_app
from backend.workflows.intake import Intake


def add_sample(folder, number):
    name = f"M{number}.eml"
    src = ROOT / ("emails" if number == 1 else "scenarios") / name
    copyfile(src, folder / name)


def seed(folder, *, extended=False):
    inbox = folder / "inbox"
    inbox.mkdir()
    config = Settings(
        _env_file=None,
        mail_source="fixture",
        ai_provider="fixture",
        email_send_mode="dry_run",
        allowed_recipients="",
        poll_seconds=3600,
        max_attachment_mb=10,
        report_timezone="Asia/Shanghai",
        report_hour=18,
        fixture_dir=inbox,
        database_url=f"sqlite:///{folder}/demo.db",
    )
    for number in (1, 2, 3, 6):
        add_sample(inbox, number)
    engine = create_database(config.database_url)
    try:
        initialize_database(engine)
        result = Intake(engine, LocalMail(inbox), LocalModel(), 10 * 1024**2).sync()
        if result.get("done") != 2 or result.get("manual_review") != 1:
            raise RuntimeError("Demo intake failed")
    finally:
        engine.dispose()
    add_sample(inbox, 5)
    if extended:
        add_sample(inbox, 8)
    return config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--extended", action="store_true", help="Include the grounded multi-section sample")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="vaux-demo-") as folder:
        uvicorn.run(create_app(seed(Path(folder), extended=args.extended)), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
