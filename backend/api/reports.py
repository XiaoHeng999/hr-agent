from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.applications import views
from backend.models import DailyReport
from backend.services.daily_report import generate, local_day, summarize

router = APIRouter()


@router.post("/reports/daily")
def save(request: Request, day: date | None = None):
    state = request.app.state
    try:
        return generate(state.engine, state.config.report_timezone, day)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/reports/daily")
def report(request: Request, day: date | None = None):
    state = request.app.state
    zone = state.config.report_timezone
    now = datetime.now(UTC)
    today = local_day(zone, now)
    day = day or today
    if day > today:
        raise HTTPException(422, "日期超出范围")
    with Session(state.engine) as db:
        db.connection().exec_driver_sql("BEGIN")
        row = db.get(DailyReport, (day, zone))
        history = db.scalars(
            select(DailyReport.report_date)
            .where(DailyReport.timezone == zone)
            .order_by(DailyReport.report_date.desc())
            .limit(30)
        ).all()
        metrics = (
            row.metrics_json
            if row
            else summarize(db, day, zone, now.replace(tzinfo=None))
        )
        cutoff = row.generated_at.replace(tzinfo=UTC) if row else now
        return views.TemplateResponse(
            request,
            "report.html",
            {
                "day": day,
                "today": today,
                "saved": bool(row),
                "history": history,
                "zone": zone,
                "cutoff": cutoff.astimezone(ZoneInfo(zone)),
                "m": metrics,
            },
        )
