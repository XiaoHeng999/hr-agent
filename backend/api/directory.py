from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import String, func, or_, select
from sqlalchemy.orm import Session, load_only

from backend.api.applications import views
from backend.models import (
    Application,
    Candidate,
    InboundEmail,
    Job,
    Resume,
    WorkflowEvent,
)
from backend.schemas import Contract
from backend.services.usage import summary

router = APIRouter()
SIZE = 20


class Search(Contract):
    term: str = Field(default="", max_length=100)
    job: int = 0
    stage: Literal["", "applied", "reviewing", "interview", "closed"] = ""
    page: int = Field(default=1, ge=1, le=100000)


def directory(request, filters, template):
    with Session(request.app.state.engine) as db:
        stmt = (
            select(Candidate.id)
            .join(Application)
            .join(Resume, Application.resume_id == Resume.id)
        )
        if filters.job:
            stmt = stmt.where(Application.job_id == filters.job)
        if filters.stage:
            stmt = stmt.where(Application.stage == filters.stage)
        if filters.term:
            text = filters.term
            stmt = stmt.where(
                or_(
                    Candidate.name.icontains(text, autoescape=True),
                    Candidate.normalized_email.icontains(text, autoescape=True),
                    func.json_extract(
                        Resume.parsed_json, "$.skills", type_=String
                    ).icontains(text, autoescape=True),
                )
            )
        stmt = stmt.distinct()
        count = db.scalar(select(func.count()).select_from(stmt.subquery()))
        ids = db.scalars(
            stmt.order_by(Candidate.id.desc())
            .limit(SIZE)
            .offset((filters.page - 1) * SIZE)
        ).all()
        people = {
            c.id: {"candidate": c, "applications": [], "skills": []}
            for c in db.scalars(
                select(Candidate)
                .where(Candidate.id.in_(ids))
                .order_by(Candidate.id.desc())
            )
        }
        for app, job, skills in db.execute(
            select(Application, Job.title, Resume.parsed_json["skills"])
            .options(
                load_only(Application.id, Application.candidate_id, Application.stage)
            )
            .join(Job)
            .join(Resume, Application.resume_id == Resume.id)
            .where(Application.candidate_id.in_(ids))
            .order_by(Application.id.desc())
        ):
            person = people[app.candidate_id]
            person["applications"].append((app, job))
            person["skills"] = list(dict.fromkeys([*person["skills"], *(skills or [])]))
        return views.TemplateResponse(
            request,
            template,
            {
                "people": people.values(),
                "jobs": db.scalars(select(Job)).all(),
                "total": count,
                "page": filters.page,
                "pages": max(1, (count + SIZE - 1) // SIZE),
            },
        )


@router.get("/candidates")
def candidates(request: Request):
    return directory(request, Search(), "candidates.html")


@router.post("/candidates/search")
def search(request: Request, data: Search):
    return directory(request, data, "candidate_rows.html")


@router.get("/intake/{mid}/events")
def intake_events(request: Request, mid: int):
    with Session(request.app.state.engine) as db:
        mail = db.get(InboundEmail, mid)
        if not mail:
            raise HTTPException(404)
        events = db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.mail_id == mid)
            .order_by(WorkflowEvent.id.desc())
        ).all()
        return views.TemplateResponse(
            request, "mail_events.html", {"mail": mail, "events": events}
        )


@router.get("/usage")
def usage(request: Request, day: date | None = None):
    state = request.app.state
    zone = state.config.report_timezone
    today = datetime.now(ZoneInfo(zone)).date()
    day = day or today
    if not date(1970, 1, 1) <= day <= today:
        raise HTTPException(422, "日期超出范围")
    with Session(state.engine) as db:
        rows = summary(db, day, zone)
        return views.TemplateResponse(
            request,
            "usage.html",
            {
                "rows": rows,
                "day": day,
                "today": today,
                "zone": zone,
                "cost": sum(x.cost or 0 for x in rows) / 1e9,
            },
        )
