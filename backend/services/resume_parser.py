from pydantic import ValidationError

from backend.schemas import Profile, Review
from backend.services.grounding import sources
from backend.services.supplements import retry_facts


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
            before = result.model_copy(deep=True)
            result.review_fields = []
            sources(result, pages, sender, normalize_activities=True)
            retry_facts(model, result, pages, before.sections)
            if len(result.sections) != len(before.sections) or any(
                len(x.attributes) != len(y.attributes)
                for x, y in zip(before.sections, result.sections)
            ):
                result.review_fields.append("补充章节或指标")
            if len(result.projects) != len(before.projects):
                result.review_fields.append("项目标题归属")
            for group, title in (("experience", "任职"), ("projects", "项目")):
                for old, new in zip(getattr(before, group), getattr(result, group)):
                    if (len(old.contributions) != len(new.contributions)
                            or len(old.technologies) != len(new.technologies)
                            or (old.role, old.start, old.end) != (new.role, new.start, new.end)):
                        result.review_fields.append(title + "内容")
                        break
        except Review as exc:
            if str(exc) in {"identity_conflict", "ambiguous_email"}:
                raise
            problem = str(exc)
            continue
        return result
    raise Review(problem)
