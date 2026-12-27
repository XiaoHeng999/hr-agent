from sqlalchemy import select, update

from backend.models import Application, Candidate, EmailDraft, InboundEmail, Job, Resume
from backend.schemas import Review
from backend.services.grounding import phone_digits, sources
from backend.services.supplements import uncovered_lines


def cached(session, sender, digest, version):
    return session.scalar(
        select(Resume)
        .join(Candidate)
        .where(
            Candidate.normalized_email == sender,
            Resume.file_hash == digest,
            Resume.parser_version == version,
        )
    )


def archive(session, mail, resume, profile, digest, key, version, pages):
    # Registration order is stable across retries. Never roll back a newer filing.
    newer = session.scalar(
        select(InboundEmail.id)
        .where(
            InboundEmail.sender == mail.sender,
            InboundEmail.job_id == mail.job_id,
            InboundEmail.id > mail.id,
            InboundEmail.application_id.is_not(None),
        )
        .limit(1)
    )
    if newer is not None:
        raise Review("newer_submission_exists")
    if resume is None:
        person = session.scalar(
            select(Candidate).filter_by(normalized_email=mail.sender)
        )
        if person is None:
            person = Candidate(normalized_email=mail.sender, name=profile.name)
            session.add(person)
        elif (person.name and person.name.casefold() != profile.name.casefold()) or (
            person.phone
            and profile.phone
            and phone_digits(person.phone) != phone_digits(profile.phone)
        ):
            raise Review("identity_conflict")
        person.name = profile.name
        person.phone = profile.phone or person.phone
        session.flush()
        refs = sources(profile, pages, mail.sender)
        resume = Resume(
            candidate_id=person.id,
            file_hash=digest,
            storage_key=key,
            parser_version=version,
            parsed_json={
                **profile.model_dump(mode="json"),
                "pages": pages,
                "sources": refs,
                "uncited": uncovered_lines(pages, refs, profile),
            },
        )
        session.add(resume)
        session.flush()
    app = session.scalar(
        select(Application)
        .filter_by(candidate_id=resume.candidate_id, job_id=mail.job_id)
        .where(Application.stage != "closed")
    )
    job = session.get(Job, mail.job_id)
    mail.status = "done"
    if app is None:
        app = Application(
            candidate_id=resume.candidate_id,
            job_id=job.id,
            job_version=job.version,
            resume_id=resume.id,
        )
        session.add(app)
        session.flush()
    elif session.get(Resume, app.resume_id).file_hash == digest:
        mail.status = "duplicate"
    else:
        app.resume_id = resume.id
        app.analysis_json = None
        app.job_version = job.version
        session.execute(
            update(EmailDraft)
            .where(
                EmailDraft.application_id == app.id,
                EmailDraft.status.in_(["pending", "approved"]),
            )
            .values(status="superseded")
        )
    mail.application_id = app.id
    mail.resume_id = resume.id
    mail.stage = "archived"
    mail.next_retry_at = mail.error_code = None
