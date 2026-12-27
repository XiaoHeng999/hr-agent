from pydantic import ValidationError

from backend.schemas import Profile, Review


def parse(model, pages, digest, sender):
    for _ in range(2):
        try:
            result = Profile.model_validate_json(model.parse_resume(pages, digest))
        except ValidationError:
            continue
        if not result.email or result.email.casefold() != sender:
            raise Review("identity_conflict")
        text = "\n".join(pages).casefold()
        if sender not in text or not result.name or result.name.casefold() not in text:
            raise Review("unverified_identity")
        if any(
            e.page > len(pages) or e.quote not in pages[e.page - 1]
            for e in result.evidence
        ):
            continue
        if any(str(link).rstrip("/") not in "\n".join(pages) for link in result.links):
            continue
        if result.phone and result.phone not in "\n".join(pages):
            continue
        return result
    raise Review("invalid_model_output")
