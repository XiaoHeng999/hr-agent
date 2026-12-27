"""SQLite triggers capture committed transitions, including conditional bulk updates."""

from sqlalchemy import or_, select

from backend.models import InboundEmail, WorkflowEvent

TRIGGERS = {
    "mail_received": ("INSERT ON inbound_emails", "", "NEW.id,NULL,'received',NULL"),
    "intake_step": (
        "UPDATE OF stage,status,attempts ON inbound_emails",
        "NEW.stage!=OLD.stage OR NEW.status!=OLD.status OR NEW.attempts!=OLD.attempts",
        """NEW.id,NEW.application_id,
    CASE WHEN NEW.status IN ('retry_wait','manual_review','duplicate','done') THEN NEW.status
         WHEN OLD.status='manual_review' AND NEW.status='pending' AND NEW.application_id IS NULL THEN 'retry'
         ELSE NEW.stage END,NEW.error_code""",
    ),
    "stage_changed": (
        "UPDATE OF stage ON applications",
        "NEW.stage!=OLD.stage",
        "NULL,NEW.id,'stage',NEW.stage",
    ),
    "new_draft": (
        "INSERT ON email_drafts",
        "",
        "NULL,NEW.application_id,'draft',NEW.version",
    ),
    "draft_state": (
        "UPDATE OF status ON email_drafts",
        "NEW.status!=OLD.status",
        "NULL,NEW.application_id,NEW.status,NEW.version",
    ),
}


def install(connection):
    for key, (trigger, condition, values) in TRIGGERS.items():
        when = f"WHEN {condition}" if condition else ""
        connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS event_{key}
            AFTER {trigger} {when} BEGIN
            INSERT INTO workflow_events(mail_id,application_id,action,detail) VALUES({values});
            END""")


def history(db, aid):
    mails = select(InboundEmail.id).where(InboundEmail.application_id == aid)
    return db.scalars(
        select(WorkflowEvent)
        .where(
            or_(WorkflowEvent.application_id == aid, WorkflowEvent.mail_id.in_(mails))
        )
        .order_by(WorkflowEvent.id.desc())
    ).all()
