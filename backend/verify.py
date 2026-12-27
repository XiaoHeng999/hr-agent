"""Local integration checks. No command in this module sends email."""

import argparse
import json
import os
import sqlite3
import tempfile
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path
from time import monotonic

import pymupdf
from google_auth_oauthlib.flow import InstalledAppFlow
from sqlalchemy.engine import make_url

from backend.config import Settings
from backend.integrations.gmail import Gmail
from backend.integrations.local import ROOT
from backend.integrations.openai_client import OpenAIModel
from backend.schemas import Review
from backend.services import documents, resume_parser
from backend.workflows.approval import snapshot_digest

SCOPE = "https://www.googleapis.com/auth/gmail."
SUBJECT = "[AI-ENG] VAUX integration test"
SAMPLE = Path("var/checks/application.pdf")


def status(config):
    return {
        "oauth_client_present": config.gmail_client_file.is_file(),
        "oauth_token_present": config.gmail_token_file.is_file(),
        "model_key_present": bool((config.deepseek_api_key if config.ai_provider == "deepseek" else config.openai_api_key).get_secret_value().strip()),
        "recipient_configured": bool(config.allowed_recipients),
    }


def authorize(config, with_send=False):
    if not config.gmail_client_file.is_file():
        raise Review("missing_client")
    token = config.gmail_token_file
    if token.resolve() == config.gmail_client_file.resolve():
        raise Review("invalid_token_path")
    scopes = [SCOPE + "readonly"]
    if with_send:
        scopes.append(SCOPE + "send")
    flow = InstalledAppFlow.from_client_secrets_file(
        str(config.gmail_client_file), scopes=scopes
    )
    creds = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        timeout_seconds=180,
        prompt="consent",
        authorization_prompt_message=None,
        success_message="Authorization complete. Close this tab.",
    )
    if not creds.refresh_token or (
        creds.granted_scopes and not set(scopes).issubset(creds.granted_scopes)
    ):
        raise Review("incomplete_authorization")
    token.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=token.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(creds.to_json())
            f.flush()
            os.replace(tmp, token)
        finally:
            tmp.unlink(missing_ok=True)
    return {"authorized": True, "send_requested": with_send}


def sample(config):
    if not config.allowed_recipients:
        raise Review("set_test_recipient_first")
    SAMPLE.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with pymupdf.open(ROOT / "resumes/A1.pdf") as pdf:
        page = pdf[0]
        (rect,) = page.search_for("alex@example.com")
        page.add_redact_annot(rect)
        page.apply_redactions()
        if (
            page.insert_textbox(
                (55, 145, 550, 190), config.allowed_recipients, fontsize=11
            )
            < 0
        ):
            raise Review("address_too_long")
        data = pdf.tobytes(garbage=4, deflate=True)
    if config.allowed_recipients not in documents.extract(data)[0]:
        raise Review("address_not_rendered")
    SAMPLE.write_bytes(data)
    return {"sample": str(SAMPLE), "subject": SUBJECT}


def check_gmail(config, *, self_test=False):
    if not SAMPLE.is_file():
        raise Review("generate_sample_first")
    gmail = Gmail(config)
    if gmail.mailbox != config.allowed_recipients.casefold():
        raise Review("account_mismatch")
    expected = SAMPLE.read_bytes()
    if self_test:
        # Only the explicit verification command can bypass the intake label.
        page = gmail.users.messages().list(
            userId="me",
            q=f'from:me to:me subject:"{SUBJECT}" has:attachment filename:pdf',
            maxResults=10,
        ).execute()
        keys = [item["id"] for item in page.get("messages", [])]
    else:
        try:
            keys = list(reversed(list(gmail.list_messages())))
        except RuntimeError as exc:
            if str(exc) == "label_missing":
                raise Review("label_missing") from None
            raise
    for key in keys:
        msg, sender, subject = documents.envelope(gmail.get_message(key))
        if sender != gmail.mailbox or subject != SUBJECT:
            continue
        data = documents.attachment(msg, config.max_attachment_mb * 1024**2)
        if data == expected and sender in documents.extract(data)[0].casefold():
            return {
                "message_verified": True,
                "message_ref": sha256(key.encode()).hexdigest()[:12],
            }
    raise Review("sample_not_found")


def check_model(config):
    if not status(config)["model_key_present"]:
        raise Review("missing_model_key")
    data = (ROOT / "resumes/A1.pdf").read_bytes()
    model = OpenAIModel(config)
    start = monotonic()
    try:
        actual = resume_parser.parse(
            model, documents.extract(data), sha256(data).hexdigest(), "alex@example.com"
        )
        expected = json.loads((ROOT / "model_responses/A1.json").read_text())
        output = actual.model_dump(mode="json")
        # The legacy reference predates the optional education fields.
        output["education"] = [
            {k: record[k] for k in ("school", "degree", "year")}
            for record in output["education"]
        ]
        output["experience"] = [
            {k: record[k] for k in ("company", "role", "start", "end")}
            for record in output["experience"]
        ]
        # Check a fixed reference without printing candidate data. Evidence wording may vary.
        mismatches = [
            k
            for k, v in expected.items()
            if k not in {"evidence", "skills", "links"} and v != output[k]
        ]
        for key in ("skills", "links"):
            if set(expected[key]) != set(output[key]):
                mismatches.append(key)
        if mismatches:
            return {"error": "reference_mismatch", "fields": mismatches}
        return {
            "structured_parse": True,
            "elapsed_ms": round((monotonic() - start) * 1000),
        }
    finally:
        model.client.close()


def receipt(config, draft_id):
    path = Path(make_url(config.database_url).database).resolve()
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute(
            """SELECT d.provider_message_id,d.recipient,d.subject,d.body,d.version,a.content_hash
                          FROM email_drafts d JOIN approvals a ON d.id=a.draft_id
                          WHERE d.id=? AND d.status='sent'""",
            (draft_id,),
        ).fetchone()
    finally:
        db.close()
    if not row:
        raise Review("no_sent_approval")
    key, recipient, subject, body, version, digest = row
    if (
        snapshot_digest(draft_id, version, recipient, subject, body) != digest
        or recipient != config.allowed_recipients.casefold()
    ):
        raise Review("snapshot_mismatch")
    gmail = Gmail(config)
    if gmail.mailbox != recipient:
        raise Review("account_mismatch")
    item = gmail.users.messages().get(userId="me", id=key, format="minimal").execute()
    if not {"INBOX", "SENT"}.issubset(item.get("labelIds", [])):
        raise Review("inbox_confirmation_missing")
    msg = BytesParser(policy=policy.default).parsebytes(gmail.get_message(key))
    if (
        msg.get_all("To") != [recipient]
        or msg["Subject"] != subject
        or any(msg.get(h) for h in ("Cc", "Bcc", "Reply-To"))
        or msg.get_content().replace("\r\n", "\n").rstrip("\n")
        != body.replace("\r\n", "\n").rstrip("\n")
    ):
        raise Review("receipt_mismatch")
    return {"verified": True, "draft": draft_id, "version": version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    actions = {
        "status": status,
        "sample": sample,

        "model": check_model,
    }
    for name in actions:
        commands.add_parser(name)
    commands.add_parser("gmail").add_argument("--self-test", action="store_true")
    commands.add_parser("authorize").add_argument("--with-send", action="store_true")
    commands.add_parser("receipt").add_argument("draft_id", type=int)
    args = parser.parse_args()
    try:
        # Bootstrap authorization independently from the application's startup gates.
        config = Settings(
            mail_source="fixture", ai_provider="fixture", email_send_mode="dry_run"
        )
        if args.command in {"model", "status"}:
            config = Settings(mail_source="fixture", email_send_mode="dry_run")
        if args.command == "authorize":
            result = authorize(config, args.with_send)
        elif args.command == "gmail":
            result = check_gmail(config, self_test=args.self_test)
        elif args.command == "receipt":
            result = receipt(config, args.draft_id)
        else:
            result = actions[args.command](config)
    except Review as exc:
        result = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - never print raw provider exceptions or secrets
        result = {"error": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
