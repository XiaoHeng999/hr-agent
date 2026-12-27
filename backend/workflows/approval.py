import base64
import json
from datetime import UTC, datetime
from email.message import EmailMessage
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import text, update
from sqlalchemy.orm import Session

from backend.models import Application, Approval, Candidate, EmailDraft
from backend.workflows.prepare import latest


def fingerprint(draft):
    return snapshot_digest(
        draft.id, draft.version, draft.recipient, draft.subject, draft.body
    )


def snapshot_digest(draft_id, version, recipient, subject, body):
    return sha256(
        json.dumps(
            [draft_id, version, recipient, subject, body],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def guard(db, draft, version):
    if (
        not draft
        or draft.status != "pending"
        or draft.version != version
        or latest(db, draft.application_id).id != draft.id
    ):
        raise HTTPException(409, "草稿已变化，请刷新后核对最新版本")
    app = db.get(Application, draft.application_id)
    if (
        app.stage == "closed"
        or draft.recipient != db.get(Candidate, app.candidate_id).normalized_email
    ):
        raise HTTPException(409, "申请已关闭或收件人有变化")


def edit(engine, aid, data):
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        old = latest(db, aid)
        guard(db, old, data.version)
        old.status = "superseded"
        draft = EmailDraft(
            application_id=aid,
            version=old.version + 1,
            recipient=old.recipient,
            subject=data.subject,
            body=data.body,
        )
        db.add(draft)
        db.flush()
        return {"id": draft.id, "version": draft.version}


def dispatch(config, folder, snapshot):
    message = EmailMessage()
    message["To"] = snapshot["recipient"]
    message["Subject"] = snapshot["subject"]
    message.set_content(snapshot["body"])
    if config.email_send_mode == "dry_run":
        folder.mkdir(mode=0o700, exist_ok=True, parents=True)
        path = folder / f"draft-{snapshot['id']}.eml"
        with path.open("xb") as f:
            f.write(message.as_bytes())
        return path.name
    from backend.integrations.gmail import Gmail

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    return (
        Gmail(config)
        .users.messages()
        .send(userId="me", body={"raw": raw})
        .execute(num_retries=0)["id"]
    )


def approve(engine, config, did, data):
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        draft = db.get(EmailDraft, did)
        guard(db, draft, data.version)
        if (
            data.mode != config.email_send_mode
            or fingerprint(draft) != data.content_hash
        ):
            raise HTTPException(409, "内容或发送模式已变更，请刷新确认")
        if (
            config.email_send_mode == "gmail"
            and draft.recipient.casefold() != config.allowed_recipients.casefold()
        ):
            raise HTTPException(403, "收件人不在测试白名单")
        snapshot = {
            k: getattr(draft, k) for k in ("id", "recipient", "subject", "body")
        }
        db.add(
            Approval(
                draft_id=did, reviewer="local-operator", content_hash=data.content_hash
            )
        )
        draft.status = "approved"
        db.flush()
        claimed = db.execute(
            update(EmailDraft)
            .where(EmailDraft.id == did, EmailDraft.status == "approved")
            .values(status="sending")
        )
        if claimed.rowcount != 1:
            raise HTTPException(409, "已处理")
    try:
        receipt = dispatch(
            config, Path(engine.url.database).parent / "outbox", snapshot
        )
        state = "simulated" if config.email_send_mode == "dry_run" else "sent"
    except Exception:  # noqa: BLE001 - a provider may accept the message before the connection fails
        state, receipt = "send_unknown", None
    with engine.begin() as conn:
        conn.execute(
            update(EmailDraft)
            .where(EmailDraft.id == did, EmailDraft.status == "sending")
            .values(
                status=state,
                provider_message_id=receipt,
                sent_at=datetime.now(UTC).replace(tzinfo=None)
                if state == "sent"
                else None,
            )
        )
    return {"status": state, "receipt": receipt}


def reconcile(engine, did, data):
    """Record a human check without contacting a provider or reusing approval."""
    with Session(engine) as db, db.begin():
        db.execute(text("BEGIN IMMEDIATE"))
        draft = db.get(EmailDraft, did)
        if (
            not draft
            or draft.status != "send_unknown"
            or draft.version != data.version
            or latest(db, draft.application_id).id != did
        ):
            raise HTTPException(409, "该版本不需要核对")
        if data.result == "not_sent":
            draft.status = "cancelled"
            if db.get(Application, draft.application_id).stage != "closed":
                db.add(
                    EmailDraft(
                        application_id=draft.application_id,
                        version=draft.version + 1,
                        recipient=draft.recipient,
                        subject=draft.subject,
                        body=draft.body,
                    )
                )
        else:
            if not data.receipt:
                raise HTTPException(422, "请填写已核对的邮件回执")
            draft.status = data.result
            draft.provider_message_id = data.receipt
            if data.result == "sent":
                draft.sent_at = datetime.now(UTC).replace(tzinfo=None)
        return {"status": draft.status}
