from pydantic import ValidationError

from backend.schemas import Profile, Review
from backend.services.grounding import sources


def parse(model, pages, digest, sender, *, on_attempt=None):
    problem = "invalid_model_output"
    for attempt in range(2):
        if on_attempt:
            on_attempt(attempt)
        try:
            result = Profile.model_validate_json(model.parse_resume(pages, digest))
        except ValidationError:
            problem = "invalid_model_output"
            continue
        try:
            sources(result, pages, sender, normalize_activities=True)
        except Review as exc:
            if str(exc) in {"identity_conflict", "ambiguous_email"}:
                raise
            problem = str(exc)
            continue
        return result
    raise Review(problem)
