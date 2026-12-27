"""Generate the synthetic suite, or explicitly request a live baseline."""
import argparse
import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import monotonic

from sqlalchemy import select
from backend.database import create_database, initialize_database
from backend.models import ModelCall
from backend.config import Settings
from backend.integrations.openai_client import OpenAIModel, PROMPTS
from backend.schemas import Review
from backend.services.layout import LayoutText
from backend.services import documents, resume_parser
from evals.layouts import cases, render
from evals.score import save


def evaluate(model, person, data, layout=False):
    started = monotonic()
    attempts = []
    result = {"education": [], "status": "accepted"}
    try:
        pages = (LayoutText(documents.extract_layout(data))
                 if layout else documents.extract(data))
        profile = resume_parser.parse(
            model, pages, sha256(data).hexdigest(), person["email"],
            on_attempt=attempts.append,
        )
        result["education"] = profile.model_dump(mode="json")["education"]
    except Review as exc:
        result.update(status="review", reason=str(exc))
    except Exception as exc:
        result.update(status="error", reason=type(exc).__name__)
    return dict(result, calls=len(attempts), elapsed_ms=round(1000*(monotonic()-started)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Send synthetic text to DeepSeek (billable)")
    parser.add_argument("--layout", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--unseen", action="store_true", help="Different candidates and layouts")
    group.add_argument("--holdout", action="store_true", help="Use independent synthetic candidates")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    folder = Path("var/evals") / now.strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    model = None
    if args.live:
        config = Settings(ai_provider="deepseek", mail_source="fixture", email_send_mode="dry_run")
        engine = create_database(f"sqlite:///{folder}/usage.db")
        initialize_database(engine)
        model = OpenAIModel(config, engine)
        last = 0
    report = dict(education_v2=True, unseen=args.unseen, holdout=args.holdout, layout_enabled=args.layout, created=now.isoformat(), model=model.version if model else None,
                  prompt_sha256=sha256((PROMPTS / "parse.md").read_bytes()).hexdigest(), rows=[])
    try:
        for key, person, layout in cases(args.holdout, args.unseen):
            data = render(person, layout)
            (folder / (key + ".pdf")).write_bytes(data)
            row = dict(case=key, education_v2=True, expected=person["records"], layout=layout,
                       pdf_sha256=sha256(data).hexdigest())
            if model:
                row.update(evaluate(model, person, data, args.layout))
                with engine.connect() as db:
                    calls = db.execute(select(ModelCall).where(ModelCall.id > last)
                                       .order_by(ModelCall.id)).mappings().all()
                if calls:
                    last = calls[-1]["id"]
                row["usage"] = [{k: x[k] for k in ("service", "input_tokens", "output_tokens",
                                "cached_tokens", "cost_nano_usd", "elapsed_ms")} for x in calls]
                row["attempts"] = row["calls"]
                row["calls"] = len(calls)
                print(key, row["status"], row.get("reason", ""), flush=True)
            report["rows"].append(row)
            (folder / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
            if model and row.get("reason") in {"model_request_rejected", "AuthenticationError","RateLimitError"}:
                raise SystemExit("Provider rejected request. Partial results saved.")
    finally:
        if model:
            model.client.close()
            engine.dispose()
    if model:
        save(folder, report)


if __name__ == "__main__":
    main()
