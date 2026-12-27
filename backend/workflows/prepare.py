from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from backend.models import Application, Candidate, EmailDraft, InboundEmail, Job, Resume
from backend.services import email_writer, job_matcher


def latest(db, aid):
    return db.scalar(
        select(EmailDraft)
        .filter_by(application_id=aid)
        .order_by(EmailDraft.version.desc())
        .limit(1)
    )


def recover(engine):
    with engine.begin() as conn:
        conn.execute(
            update(EmailDraft)
            .where(EmailDraft.status == "sending")
            .values(status="send_unknown")
        )
        # Upgrade day-one archives without replaying MIME parsing or changing duplicates.
        conn.execute(
            update(InboundEmail)
            .where(InboundEmail.stage == "archived", InboundEmail.status == "done")
            .values(status="pending", stage="analyzing")
        )


def prepare(engine, mid, model):
    with Session(engine, expire_on_commit=False) as db:
        mail = db.get(InboundEmail, mid)
        app = db.get(Application, mail.application_id)
        if app.resume_id == mail.resume_id:
            job = db.get(Job, app.job_id)
            resume = db.get(Resume, app.resume_id)
            person = db.get(Candidate, app.candidate_id)
            draft = latest(db, app.id)
            db.commit()
            if not app.analysis_json:
                app.analysis_json = job_matcher.match(model, job, resume)
                app.job_version = job.version
                mail.stage = "drafting"
                db.commit()
            if not draft or draft.status == "superseded":
                reply = email_writer.write(
                    model, person.name, job.title, app.analysis_json
                )
                # Stage changes may commit while the model is producing a reply.
                db.execute(text("BEGIN IMMEDIATE"))
                db.refresh(app)
                if app.stage != "closed" and app.resume_id == resume.id:
                    db.add(
                        EmailDraft(
                            application_id=app.id,
                            version=draft.version + 1 if draft else 1,
                            recipient=person.normalized_email,
                            **reply.model_dump(),
                        )
                    )
        mail.stage = mail.status = "done"
        mail.error_code = mail.next_retry_at = None
        db.commit()
        return mail.status
