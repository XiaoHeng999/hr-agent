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


@pytest.mark.parametrize("fix", [True, False])
def test_scoped_repair(fix):
    from backend.services.resume_parser import parse
    from backend.schemas import Supplements

    profile, pages = sample()

    class Model:
        calls = 0

        def parse_resume(self, pages, digest):
            incorrect = profile.model_copy(deep=True)
            incorrect.sections[0].attributes[0].value = "999"
            return incorrect.model_dump_json()

        def generate(self, task, data, schema):
            assert task == "repair" and "lin@example.com" not in str(data)
            self.calls += 1
            if not fix:
                raise TimeoutError
            return Supplements(sections=profile.sections)

    model = Model()
    output = parse(model, pages, "", profile.email)
    assert model.calls == 1
    assert bool(output.sections[0].attributes) == fix
    assert bool(output.review_fields) != fix


def test_unknown_material_stays_available():
    from backend.services.supplements import uncovered_lines

    profile, pages = sample()
    pages[0] += "\n未分类内容 Q42"
    refs = sources(profile, pages, profile.email)
    indexes = uncovered_lines(pages, refs, profile)
    assert [1, 7] in indexes and [1, 4] not in indexes


def test_extended_demo(tmp_path):
    from fastapi.testclient import TestClient
    from backend.demo import seed
    from backend.main import create_app

    with TestClient(create_app(seed(tmp_path, extended=True))) as c:
        assert c.post("/sync").json()["done"] == 2
        content = c.get("/applications/4").text
        assert "98.7%" in content and "单卡" in content
        assert "数据核验平台" in content and "极光实验室" in content
        assert 'href="#edu-1-23"' in content
        assert c.post("/sync").json()["registered"] == 0


def test_skill_retry_preserves_identity_and_other_groups():
    from backend.services.resume_parser import parse

    profile, pages = sample()
    pages[0] += "\n使用 Python"
    profile.skills = ["Java"]

    class Model:
        def parse_resume(self, pages, digest):
            return profile.model_dump_json()

        def generate(self, task, data, schema):
            assert task == "recheck" and set(schema.model_fields) == {"skills"}
            return schema(skills=["Python"])

    repaired = parse(Model(), pages, "", profile.email)
    assert repaired.email == profile.email and repaired.skills == ["Python"]
    assert repaired.sections == profile.sections
