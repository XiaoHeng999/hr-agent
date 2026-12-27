from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.models import (
    Application,
    Approval,
    Candidate,
    EmailDraft,
    InboundEmail,
    Job,
    Resume,
)
from backend.schemas import Contract, Reply
from backend.services.daily_report import queue_condition
from backend.workflows import approval
from backend.workflows.prepare import latest

router = APIRouter()
views = Jinja2Templates(directory=Path(__file__).resolve().parents[1] / "templates")
views.env.globals.update(
    stages={
        "applied": "已投递",
        "reviewing": "审核中",
        "interview": "面试中",
        "closed": "已关闭",
    },
    states={
        "pending": "待处理",
        "retry_wait": "等待重试",
        "manual_review": "需人工处理",
        "done": "已处理",
        "duplicate": "重复投递",
        "simulated": "已模拟发送",
        "sent": "已发送",
        "sending": "发送中",
        "send_unknown": "结果未知",
        "superseded": "已失效",
    },
    evidence={
        "supported": "有证据",
        "partial": "部分支持",
        "not_mentioned": "未提及",
        "unverified": "待核实",
    },
)


@router.get("/")
def home():
    return RedirectResponse("/applications")


@router.get("/applications")
def inbox(
    request: Request,
    job: int | None = None,
    status: str = "",
    queue: Literal["manual_review", "pending", "overdue", "send_unknown"] | None = None,
):
    with Session(request.app.state.engine) as db:
        q = (
            select(InboundEmail, Job, Candidate, Application)
            .outerjoin(Job, InboundEmail.job_id == Job.id)
            .outerjoin(Application, InboundEmail.application_id == Application.id)
            .outerjoin(Candidate, Application.candidate_id == Candidate.id)
            .order_by(InboundEmail.id.desc())
        )
        if queue:
            q = q.where(queue_condition(queue, datetime.now(UTC).replace(tzinfo=None)))
            if queue != "manual_review":
                q = q.where(
                    InboundEmail.resume_id == Application.resume_id,
                    InboundEmail.status != "duplicate",
                )
        if job:
            q = q.where(InboundEmail.job_id == job)
        if status:
            q = q.where(InboundEmail.status == status)
        drafts = {}
        for draft in db.scalars(select(EmailDraft).order_by(EmailDraft.version)):
            drafts[draft.application_id] = draft
        rows = db.execute(q).all()
        return views.TemplateResponse(
            request,
            "inbox.html",
            {
                "rows": rows,
                "queue": queue,
                "drafts": drafts,
                "jobs": db.scalars(select(Job)).all(),
                "job": job,
                "status": status,
                "pending": sum(d.status == "pending" for d in drafts.values()),
            },
        )


@router.get("/applications/{aid}")
def detail(request: Request, aid: int):
    with Session(request.app.state.engine) as db:
        app = db.get(Application, aid)
        if not app:
            raise HTTPException(404)
        draft = latest(db, aid)
        return views.TemplateResponse(
            request,
            "application.html",
            {
                "app": app,
                "job": db.get(Job, app.job_id),
                "person": db.get(Candidate, app.candidate_id),
                "profile": db.get(Resume, app.resume_id).parsed_json,
                "draft": draft,
                "digest": approval.fingerprint(draft) if draft else None,
                "record": db.get(Approval, draft.id) if draft else None,
            },
        )


class Stage(Contract):
    stage: Literal["applied", "reviewing", "interview", "closed"]


@router.patch("/applications/{aid}")
def stage(request: Request, aid: int, data: Stage):
    with Session(request.app.state.engine) as db, db.begin():
        app = db.get(Application, aid)
        if not app or app.stage == "closed":
            raise HTTPException(409, "申请已关闭")
        app.stage = data.stage
        if data.stage == "closed":
            db.execute(
                update(EmailDraft)
                .filter_by(application_id=aid, status="pending")
                .values(status="cancelled")
            )
    return data


class Retry(Contract):
    job_id: int | None = None


@router.post("/intake/{mid}/retry")
def retry(request: Request, mid: int, data: Retry):
    intake = request.app.state.intake
    with intake.lock, Session(intake.engine) as db, db.begin():
        mail = db.get(InboundEmail, mid)
        if not mail or mail.status not in ("manual_review", "retry_wait"):
            raise HTTPException(409, "该邮件不可重试")
        if data.job_id:
            if mail.job_id or not db.get(Job, data.job_id):
                raise HTTPException(409, "不能覆盖已有岗位")
            mail.job_id = data.job_id
        mail.status = "pending"
        mail.attempts = 0
        mail.error_code = mail.next_retry_at = None
    return intake.sync(False)


class Edit(Reply):
    version: int


class Confirm(Contract):
    version: int
    content_hash: str
    mode: Literal["dry_run", "gmail"]


@router.post("/applications/{aid}/drafts")
def edit(request: Request, aid: int, data: Edit):
    return approval.edit(request.app.state.engine, aid, data)


@router.post("/drafts/{did}/approve-and-send")
def approve(request: Request, did: int, data: Confirm):
    return approval.approve(
        request.app.state.engine, request.app.state.config, did, data
    )


views.env.globals["reasons"] = {
    "unknown_job": "未识别岗位，请补选",
    "invalid_sender": "无法确认发件人",
    "missing_attachment": "缺少简历附件",
    "multiple_attachments": "多个附件，请核对",
    "attachment_too_large": "文件超过大小限制",
    "invalid_pdf": "不是有效 PDF",
    "unsupported_pdf": "加密或页数超限",
    "no_text": "没有可提取文本",
    "identity_conflict": "联系方式存在冲突",
    "unverified_identity": "姓名或邮箱无法核对",
    "missing_fixture": "无匹配的模拟结果",
    "invalid_model_output": "模型结果校验失败",
    "processing_error": "处理失败，请稍后重试",
    "newer_submission_exists": "已有更新投递，请核实",
    "invalid_findings": "岗位分析不完整",
    "model_refused": "模型未返回结果",
    "model_request_rejected": "模型请求被拒绝",
    "missing_message": "邮件已不可用",
    "text_too_long": "简历文本过长",
}
views.env.globals["states"]["cancelled"] = "已取消"


class Verification(Contract):
    result: Literal["sent", "simulated", "not_sent"]
    receipt: str | None = None
    version: int


@router.post("/drafts/{did}/reconcile")
def reconcile(request: Request, did: int, data: Verification):
    return approval.reconcile(request.app.state.engine, did, data)
