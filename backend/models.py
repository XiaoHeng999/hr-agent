from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def timestamp():
    return Column(DateTime, nullable=False, server_default=func.current_timestamp())


class Job(Base):
    __tablename__ = "jobs"
    id = Column(Integer, primary_key=True)
    code = Column(String, nullable=False, unique=True)
    title = Column(String, nullable=False)
    requirements_json = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False)


class Candidate(Base):
    __tablename__ = "candidates"
    id = Column(Integer, primary_key=True)
    name = Column(String)
    normalized_email = Column(String, nullable=False, unique=True)
    phone = Column(String)
    created_at = timestamp()
    updated_at = Column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class Resume(Base):
    __tablename__ = "resumes"
    __table_args__ = (UniqueConstraint("candidate_id", "file_hash", "parser_version"),)
    id = Column(Integer, primary_key=True)
    candidate_id = Column(ForeignKey("candidates.id"), nullable=False)
    file_hash = Column(String, nullable=False)
    storage_key = Column(String, nullable=False)
    parsed_json = Column(JSON, nullable=False)
    parser_version = Column(String, nullable=False)
    created_at = timestamp()


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (
        Index(
            "uq_open_application",
            "candidate_id",
            "job_id",
            unique=True,
            sqlite_where=text("stage != 'closed'"),
        ),
    )
    id = Column(Integer, primary_key=True)
    candidate_id = Column(ForeignKey("candidates.id"), nullable=False)
    job_id = Column(ForeignKey("jobs.id"), nullable=False)
    resume_id = Column(ForeignKey("resumes.id"), nullable=False)
    stage = Column(String, nullable=False, default="applied")
    analysis_json = Column(JSON)
    job_version = Column(Integer, nullable=False)
    created_at = timestamp()


class InboundEmail(Base):
    __tablename__ = "inbound_emails"
    __table_args__ = (UniqueConstraint("mailbox", "message_id"),)
    id = Column(Integer, primary_key=True)
    mailbox = Column(String, nullable=False)
    message_id = Column(String, nullable=False)
    sender = Column(String)
    subject = Column(String)
    job_id = Column(ForeignKey("jobs.id"))
    application_id = Column(ForeignKey("applications.id"))
    resume_id = Column(ForeignKey("resumes.id"))
    received_at = timestamp()
    stage = Column(String, nullable=False, default="received")
    status = Column(String, nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    next_retry_at = Column(DateTime)
    error_code = Column(String)


class EmailDraft(Base):
    __tablename__ = "email_drafts"
    __table_args__ = (UniqueConstraint("application_id", "version"),)
    id = Column(Integer, primary_key=True)
    application_id = Column(ForeignKey("applications.id"), nullable=False)
    version = Column(Integer, nullable=False)
    recipient = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    body = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    provider_message_id = Column(String)
    sent_at = Column(DateTime)
    created_at = timestamp()


class Approval(Base):
    __tablename__ = "approvals"
    draft_id = Column(ForeignKey("email_drafts.id"), primary_key=True)
    reviewer = Column(String, nullable=False)
    approved_at = timestamp()
    content_hash = Column(String, nullable=False)


class DailyReport(Base):
    __tablename__ = "daily_reports"
    report_date = Column(Date, primary_key=True)
    timezone = Column(String, primary_key=True)
    generated_at = timestamp()
    metrics_json = Column(JSON, nullable=False)


class WorkflowEvent(Base):
    __tablename__ = "workflow_events"
    id = Column(Integer, primary_key=True)
    mail_id = Column(ForeignKey("inbound_emails.id"), index=True)
    application_id = Column(ForeignKey("applications.id"), index=True)
    action = Column(String, nullable=False)
    detail = Column(String)
    created_at = timestamp()


class ModelCall(Base):
    __tablename__ = "model_calls"
    id = Column(Integer, primary_key=True)
    service = Column(String, nullable=False)
    model = Column(String, nullable=False)
    elapsed_ms = Column(Integer, nullable=False)
    success = Column(Integer, nullable=False)
    input_tokens = Column(Integer)
    cached_tokens = Column(Integer)
    output_tokens = Column(Integer)
    cost_nano_usd = Column(Integer)
    created_at = timestamp()
    __table_args__ = (Index("ix_calls_date_service", "created_at", "service"),)
