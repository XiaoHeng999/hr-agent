"""Human-assisted intake only for unarchived text resumes."""

from hashlib import sha256

from fastapi import APIRouter, HTTPException, Request, Response
import pymupdf
from backend.services.ocr import raster
from sqlalchemy.orm import Session

from backend.api.applications import can_review, views
from backend.models import InboundEmail, WorkflowEvent
from backend.schemas import Contract, Profile, Review
from backend.services import deduplication
from backend.services.grounding import sources

router = APIRouter()
VERSION = "manual-v1"


class Submission(Contract):
    digest: str
    profile: Profile


def read_source(intake, mail):
    if not mail or not can_review(mail) or not mail.job_id:
        raise HTTPException(409, "当前投递不允许人工建档")
    path = intake.checkpoint(mail.id)
    if not path.is_file() or path.stat().st_size > intake.limit:
        raise HTTPException(409, "材料不可用，请重新同步")
    data = path.read_bytes()
    try:
        pages = intake.read_pages(data, manual=True)
    except Review as exc:
        if str(exc).startswith("ocr_"):
            raise HTTPException(409, views.env.globals["reasons"][str(exc)]) from exc
        raise HTTPException(409, "无法提取完整原文，请提供可复制文本的 PDF 或 DOCX") from exc
    return pages, sha256(data).hexdigest()


@router.get("/intake/{mid}/preview/{number}")
def preview(request: Request, mid: int, number: int):
    intake = request.app.state.intake
    with Session(intake.engine) as db:
        mail = db.get(InboundEmail, mid)
        if not mail or not can_review(mail):
            raise HTTPException(404)
        path = intake.checkpoint(mid)
        if path.suffix != ".pdf" or not path.is_file() or path.stat().st_size > intake.limit:
            raise HTTPException(404)
        try:
            with pymupdf.open(path) as doc:
                if doc.needs_pass or not 1 <= number <= len(doc) <= 30:
                    raise HTTPException(404)
                return Response(raster(doc[number-1], 120), media_type="image/png")
        except (RuntimeError, ValueError, Review, pymupdf.FileDataError):
            raise HTTPException(409, "该页无法预览") from None


@router.get("/intake/{mid}/review")
def form(request: Request, mid: int):
    intake = request.app.state.intake
    with intake.lock, Session(intake.engine) as db:
        mail = db.get(InboundEmail, mid)
        try:
            pages, digest = read_source(intake, mail)
        except HTTPException as exc:
            if not mail or mail.error_code != "ocr_review":
                raise
            return views.TemplateResponse(request, "scan.html", {"mail": mail, "reason": exc.detail})
        return views.TemplateResponse(
            request, "review.html", {"pages": pages, "digest": digest, "mail": mail, "pdf": intake.checkpoint(mid).suffix == ".pdf"}
        )


@router.post("/intake/{mid}/review")
def submit(request: Request, mid: int, data: Submission):
    intake = request.app.state.intake
    try:
        with intake.lock, Session(intake.engine) as db, db.begin():
            mail = db.get(InboundEmail, mid)
            pages, digest = read_source(intake, mail)
            if digest != data.digest:
                raise HTTPException(409, "原件已变更，请刷新后重新核对")
            sources(data.profile, pages, mail.sender)
            version = VERSION + (":layout-v1" if intake.layout_enabled else "")
            resume = deduplication.cached(db, mail.sender, digest, version)
            if resume and any(
                resume.parsed_json.get(k) != v
                for k, v in data.profile.model_dump(mode="json").items()
            ):
                raise HTTPException(409, "同一份原件已有不同的人工记录，请核实")
            deduplication.archive(
                db, mail, resume, data.profile, digest, intake.checkpoint(mid).name, version, pages
            )
            aid = mail.application_id
            db.add(
                WorkflowEvent(mail_id=mid, application_id=aid, action="manual_profile")
            )
            if mail.status != "duplicate":
                mail.stage = "analyzing"
                mail.status = "pending"
                mail.attempts = 0
    except Review as exc:
        raise HTTPException(
            422, views.env.globals["reasons"].get(str(exc), "资料与原文不符")
        ) from exc
    intake.sync(False)
    return {"application_id": aid}
