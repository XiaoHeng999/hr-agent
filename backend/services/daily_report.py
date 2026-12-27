"""Daily activity in local calendar time and a point-in-time view of the queue."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from backend.models import (
    Application,
    Candidate,
    DailyReport,
    EmailDraft,
    InboundEmail,
    Job,
)


def local_day(zone, now):
    return now.astimezone(ZoneInfo(zone)).date()


def summarize(db, day, zone, cutoff):
    def midnight(date):
        return (
            datetime.combine(date, time.min, ZoneInfo(zone))
            .astimezone(UTC)
            .replace(tzinfo=None)
        )

    start = midnight(day)
    end = midnight(day + timedelta(days=1))

    def during(column):
        return (column >= start) & (column < end) & (column <= cutoff)

    def count(model, *conditions):
        return db.scalar(select(func.count()).select_from(model).where(*conditions))

    jobs = []
    for job in db.scalars(select(Job).order_by(Job.code)):
        progress = dict(
            db.execute(
                select(Application.stage, func.count())
                .where(Application.job_id == job.id, Application.created_at <= cutoff)
                .group_by(Application.stage)
            ).all()
        )
        jobs.append(
            {
                "code": job.code,
                "title": job.title,
                "new": count(
                    Application,
                    Application.job_id == job.id,
                    during(Application.created_at),
                ),
                "stages": progress,
                "total": sum(progress.values()),
            }
        )
    latest = (
        select(func.max(EmailDraft.version))
        .where(
            EmailDraft.application_id == Application.id, EmailDraft.created_at <= cutoff
        )
        .correlate(Application)
        .scalar_subquery()
    )
    pending = db.scalar(
        select(func.count())
        .select_from(Application)
        .join(EmailDraft)
        .where(
            Application.stage != "closed",
            EmailDraft.version == latest,
            EmailDraft.status == "pending",
        )
    )
    replied = (
        select(EmailDraft.id)
        .where(
            EmailDraft.application_id == Application.id,
            EmailDraft.status.in_(["sent", "simulated"]),
            EmailDraft.created_at <= cutoff,
        )
        .exists()
    )
    return {
        "new_candidates": count(Candidate, during(Candidate.created_at)),
        "new_applications": sum(j["new"] for j in jobs),
        "duplicates": count(
            InboundEmail,
            during(InboundEmail.received_at),
            InboundEmail.status == "duplicate",
        ),
        "sent": count(
            EmailDraft, EmailDraft.status == "sent", during(EmailDraft.sent_at)
        ),
        "pending": pending,
        "overdue": count(
            Application,
            Application.stage != "closed",
            Application.created_at < cutoff - timedelta(hours=24),
            ~replied,
        ),
        "manual_review": count(
            InboundEmail,
            InboundEmail.status == "manual_review",
            InboundEmail.received_at <= cutoff,
        ),
        "send_unknown": count(
            EmailDraft,
            EmailDraft.status == "send_unknown",
            EmailDraft.created_at <= cutoff,
        ),
        "jobs": jobs,
    }


def generate(engine, zone, day=None, *, now=None):
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        current = now or datetime.now(UTC)
        today = local_day(zone, current)
        day = day or today
        if day > today:
            raise ValueError("不能生成未来日报")
        cutoff = current.astimezone(UTC).replace(tzinfo=None)
        metrics = summarize(db, day, zone, cutoff)
        values = {"generated_at": cutoff, "metrics_json": metrics}
        db.execute(
            insert(DailyReport)
            .values(report_date=day, timezone=zone, **values)
            .on_conflict_do_update(
                index_elements=["report_date", "timezone"], set_=values
            )
        )
        return {
            "report_date": day,
            "timezone": zone,
            "generated_at": current.astimezone(ZoneInfo(zone)),
            "metrics": metrics,
        }


def queue_condition(queue, cutoff):
    if queue == "manual_review":
        return InboundEmail.status == "manual_review"
    if queue == "overdue":
        return (
            (Application.stage != "closed")
            & (Application.created_at < cutoff - timedelta(hours=24))
            & ~select(EmailDraft.id)
            .where(
                EmailDraft.application_id == Application.id,
                EmailDraft.status.in_(["sent", "simulated"]),
            )
            .exists()
        )
    return (
        select(EmailDraft.id)
        .where(EmailDraft.application_id == Application.id, EmailDraft.status == queue)
        .exists()
    )
