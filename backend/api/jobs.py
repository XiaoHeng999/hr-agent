"""Immutable job versions: a different subject code keeps old filings intact."""
import re
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.api.applications import views
from backend.models import Job
from backend.schemas import Contract

router = APIRouter()


class JobInput(Contract):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9-]{0,31}$")
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=6000)
    previous_version: int = Field(default=0, ge=0, le=9999)


def split_requirements(text):
    parts = (re.sub(r"^(?:[-•*]|\d+[.)、])\s*", "", row.strip())
             for row in re.split(r"[\n;；。]+", text))
    items = list(dict.fromkeys(row for row in parts if row))
    if not items or len(items) > 30 or any(len(row) > 300 for row in items):
        raise HTTPException(422, "请拆成 1–30 条要求，每条不超过 300 字")
    return [{"id": f"R{i}", "text": row} for i, row in enumerate(items, 1)]


@router.get("/jobs")
def jobs(request: Request):
    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(Job).order_by(Job.id.desc())).all()
        return views.TemplateResponse(request, "jobs.html", {"jobs": rows})


@router.post("/jobs")
def create(request: Request, payload: JobInput):
    if re.search(r"-V\d+$", payload.code):
        raise HTTPException(422, "请填写不含版本后缀的基础代码")
    requirements = split_requirements(payload.description)
    version = payload.previous_version + 1
    code = payload.code if version == 1 else f"{payload.code}-V{version}"
    try:
        with Session(request.app.state.engine) as db, db.begin():
            if version > 1:
                previous = payload.code if version == 2 else f"{payload.code}-V{version-1}"
                if not db.scalar(select(Job.id).filter_by(code=previous, version=version-1)):
                    raise HTTPException(409, "找不到指定的上一版岗位")
            db.add(Job(code=code, title=payload.title, requirements_json=requirements,
                       version=version))
    except IntegrityError:
        raise HTTPException(409, "岗位版本已存在，请刷新后查看") from None
    return {"code": code, "version": version, "items": requirements}
