import pytest

from backend.schemas import Profile, Review
from backend.services.grounding import sources


def sample():
    pages = ["林遥\nlin@example.com\n算法挑战赛\n通过率 98.7% 单卡\n新型测评\n通过率 72%"]
    profile = Profile(name="林遥", email="lin@example.com", phone=None, education=[],
                      experience=[], skills=[], evidence=[], links=[], sections=[
        dict(category="award", title="算法挑战赛", source_id="p1_l3", attributes=[
            dict(label="通过率", value="98.7", unit="%", condition="单卡", source_id="p1_l4")]),
        dict(category="custom", title="新型测评", source_id="p1_l5", attributes=[])])
    return profile, pages


def test_supplements():
    profile, pages = sample()
    refs = sources(profile, pages, profile.email)
    assert refs["sections.0.attributes.0.line"] == 4
    assert refs["sections.1.line"] == 5


@pytest.mark.parametrize("field,value", [("value", "8.7"), ("unit","元"), ("condition","多卡"),
                                         ("source_id","p2_l1"), ("source_id","p1_l6")])
def test_false_attribute(field, value):
    profile, pages = sample()
    setattr(profile.sections[0].attributes[0], field, value)
    with pytest.raises(Review, match="unverified_section"):
        sources(profile, pages, profile.email)
    sources(profile, pages, profile.email, normalize_activities=True)
    assert profile.sections[0].attributes == []
