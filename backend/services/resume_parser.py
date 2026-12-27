from functools import lru_cache

from pydantic import ValidationError, create_model

from backend.schemas import Contract, Profile, Review
from backend.services.layout import indexed_pages
from backend.services.grounding import sources
from backend.services.supplements import retry_facts


@lru_cache(maxsize=8)
def repair_schema(group):
    return create_model("Recheck" + group.title(), __base__=Contract,
                        **{group: (Profile.model_fields[group].annotation, ...)})


def recheck(model, result, pages, sender, problem):
    # Replace only the failing group. Identity fields are never rewritten.
    group = {"unverified_skill": "skills", "unverified_link": "links"}.get(problem)
    if problem in {"invalid_dates", "unverified_record"}:
        for field in ("education", "experience"):
            probe = result.model_copy(deep=True)
            setattr(probe, field, [])
            try:
                sources(probe, pages, sender, normalize_activities=True)
            except Review as exc:
                if str(exc) != "missing_section":
                    continue
            group = field
            break
    if not group:
        return None
    patch = model.generate("recheck", {"field": group, "pages": indexed_pages(pages)},
                           repair_schema(group))
    replacement = getattr(patch, group)
    if not replacement and getattr(result, group):
        raise Review(problem)
    return result.model_copy(update={group: replacement})


def parse(model, pages, digest, sender, *, on_attempt=None):
    problem = "invalid_model_output"
    previous = None
    for attempt in range(2):
        if on_attempt:
            on_attempt(attempt)
        try:
            result = None
            if previous is not None and getattr(type(model), "generate", None):
                result = recheck(model, previous, pages, sender, problem)
            if result is None:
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
            previous = before
            problem = str(exc)
            continue
        return result
    raise Review(problem)
