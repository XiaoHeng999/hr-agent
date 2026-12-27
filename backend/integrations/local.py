from email.parser import BytesHeaderParser
from hashlib import sha256
from pathlib import Path

from backend.schemas import Review

ROOT = Path(__file__).resolve().parents[2] / "fixtures"


class LocalMail:
    mailbox = "fixture:jobs@example.com"

    def __init__(self, folder=ROOT / "emails"):
        self.folder = folder
        self.files = {}

    def list_messages(self):
        for path in sorted(self.folder.glob("*.eml")):
            with path.open("rb") as f:
                header = BytesHeaderParser().parsebytes(f.read(65536))
            key = header.get("Message-ID") or path.name
            self.files[key] = path
            yield key

    def get_message(self, key):
        if key not in self.files:
            list(self.list_messages())
        if key not in self.files:
            raise Review("missing_message")
        return self.files[key].read_bytes()


class LocalModel:
    version = "fixture-v1"

    def __init__(self):
        self.responses = {
            sha256(p.read_bytes()).hexdigest(): ROOT
            / "model_responses"
            / (p.stem + ".json")
            for p in (ROOT / "resumes").glob("*.pdf")
        }

    def parse_resume(self, pages, digest):
        path = self.responses.get(digest)
        if not path or not path.exists():
            raise Review("missing_fixture")
        return path.read_text(encoding="utf-8")
