import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Lock

from sqlalchemy import or_, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from backend.models import InboundEmail, Job, WorkflowEvent
from backend.schemas import Review
from backend.services import deduplication, documents, resume_parser
from backend.workflows.prepare import prepare


def now():
    return datetime.now(UTC).replace(tzinfo=None)


class Intake:
    def __init__(self, engine, source, model, limit, *, layout_enabled=False, ocr_enabled=False):
        self.ocr_enabled = ocr_enabled
        self.layout_enabled = layout_enabled
        self.engine = engine
        self.source = source
        self.model = model
        self.limit = limit
        self.folder = Path(engine.url.database).parent / "attachments"
        self.lock = Lock()
        self.discovery_error = None

    def checkpoint(self, mid):
        word = self.folder / f"{mid}.docx"
        return word if word.is_file() else self.folder / f"{mid}.pdf"

    def read_pages(self, data, *, manual=False):
        try:
            return self._read_text(data)
        except Review as exc:
            if not (self.ocr_enabled and data.startswith(b"%PDF-")
                    and str(exc) in {"no_text", "mixed_scan"}):
                raise
            if not manual:
                raise Review("ocr_review") from None
            return documents.scanned_pages(data)

    def _read_text(self, data):
        if self.layout_enabled and data.startswith(b"%PDF-"):
            from backend.services.layout import LayoutText
            return LayoutText(documents.extract_layout(data))
        return documents.extract(data)

    def sync(self, discover=True):
        if not self.lock.acquire(blocking=False):
            return {"busy": True}
        try:
            counts = {
                "registered": 0,
                "done": 0,
                "duplicate": 0,
                "manual_review": 0,
                "retry_wait": 0,
            }
            try:
                mailbox = self.source.mailbox
                if discover:
                    keys = list(self.source.list_messages())
                    with self.engine.begin() as conn:
                        for key in keys:
                            counts["registered"] += conn.execute(
                                insert(InboundEmail)
                                .values(mailbox=mailbox, message_id=key)
                                .on_conflict_do_nothing(
                                    index_elements=["mailbox", "message_id"]
                                )
                            ).rowcount
                    self.discovery_error = None
            except Exception as exc:  # Never expose provider exceptions or mailbox content.
                code = "label_missing" if isinstance(exc, RuntimeError) and exc.args == ("label_missing",) else "source_unavailable"
                if discover:
                    self.discovery_error = code
                return {"error": code}
            with Session(self.engine) as db:
                ids = db.scalars(
                    select(InboundEmail.id)
                    .where(
                        InboundEmail.mailbox == mailbox,
                        InboundEmail.status.in_(["pending", "retry_wait"]),
                        or_(
                            InboundEmail.next_retry_at.is_(None),
                            InboundEmail.next_retry_at <= now(),
                        ),
                    )
                    .order_by(InboundEmail.id)
                ).all()
            for mid in ids:
                try:
                    result = self.process(mid)
                except Review as exc:
                    result = self.fail(mid, str(exc))
                except Exception:  # noqa: BLE001 - isolate provider failures without logging personal data
                    result = self.fail(mid, "processing_error", retry=True)
                counts[result] += 1
            return counts
        finally:
            self.lock.release()

    def fail(self, mid, code, retry=False):
        with Session(self.engine) as db, db.begin():
            mail = db.get(InboundEmail, mid)
            mail.error_code = code
            mail.next_retry_at = None
            mail.status = "manual_review"
            if retry and mail.attempts < 3:
                mail.status = "retry_wait"
                mail.next_retry_at = now() + timedelta(
                    seconds=(10, 30, 90)[mail.attempts]
                )
                mail.attempts += 1
            return mail.status

    def process(self, mid):
        with Session(self.engine, expire_on_commit=False) as db:
            mail = db.get(InboundEmail, mid)
            db.commit()
            if mail.status == "retry_wait":
                db.add(WorkflowEvent(mail_id=mid, action="auto_retry"))
                db.commit()
            if mail.application_id:
                return prepare(self.engine, mid, self.model)
            checkpoint = self.checkpoint(mid)
            if mail.stage == "parsing" and checkpoint.exists():
                data = checkpoint.read_bytes()
            else:
                raw = self.source.get_message(mail.message_id)
                msg, mail.sender, mail.subject = documents.envelope(raw)
                match = re.match(r"^\[([A-Z0-9-]+)\]", mail.subject)
                if not mail.job_id and match:
                    mail.job_id = db.scalar(select(Job.id).filter_by(code=match[1]))
                mail.stage = "attachment"
                db.commit()
                if not mail.job_id:
                    raise Review("unknown_job")
                data = documents.attachment(msg, self.limit)
                self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                checkpoint = checkpoint.with_suffix(".pdf" if data.startswith(b"%PDF-") else ".docx")
                temp = checkpoint.with_suffix(".tmp")
                temp.write_bytes(data)
                temp.replace(checkpoint)
                mail.stage = "parsing"
                db.commit()
            digest = sha256(data).hexdigest()
            version = self.model.version + (":layout-v1" if self.layout_enabled else "")
            resume = deduplication.cached(db, mail.sender, digest, version)
            db.commit()
            profile = None
            pages = []
            if resume is None:
                pages = self.read_pages(data)

                def start_attempt(attempt):
                    db.add(
                        WorkflowEvent(
                            mail_id=mid,
                            action="parse_retry" if attempt else "parse_start",
                        )
                    )
                    db.commit()

                profile = resume_parser.parse(
                    self.model, pages, digest, mail.sender, on_attempt=start_attempt
                )
            else:
                db.add(WorkflowEvent(mail_id=mid, action="cache_hit"))
                db.commit()
            with db.begin():
                deduplication.archive(
                    db, mail, resume, profile, digest, checkpoint.name, version, pages
                )
                if mail.status == "duplicate":
                    return mail.status
                mail.stage = "analyzing"
                mail.status = "pending"
            return prepare(self.engine, mid, self.model)
