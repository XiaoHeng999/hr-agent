from apscheduler.schedulers.background import BackgroundScheduler

from backend.integrations.local import LocalMail, LocalModel
from backend.services.daily_report import generate
from backend.workflows.intake import Intake


def setup(engine, config):
    if config.mail_source == "gmail":
        from backend.integrations.gmail import Gmail

        source = Gmail(config)
    else:
        source = LocalMail(config.fixture_dir) if config.fixture_dir else LocalMail()
    if config.ai_provider in {"openai", "deepseek"}:
        from backend.integrations.openai_client import OpenAIModel

        model = OpenAIModel(config, engine)
    else:
        model = LocalModel()
    intake = Intake(engine, source, model, config.max_attachment_mb * 1024**2,
                    layout_enabled=config.layout_enabled, ocr_enabled=config.ocr_enabled)
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(intake.sync, "interval", seconds=config.poll_seconds, id="poll")
    scheduler.add_job(intake.sync, "interval", seconds=5, args=[False], id="recover")
    scheduler.add_job(
        generate,
        "cron",
        hour=config.report_hour,
        minute=0,
        timezone=config.report_timezone,
        args=[engine, config.report_timezone],
        id="daily",
        misfire_grace_time=3600,
    )
    return intake, scheduler
