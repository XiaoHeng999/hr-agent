from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, model_serializer

Text = Annotated[str, Field(min_length=1, max_length=1000)]


class Review(Exception):
    """Only internal error codes may be passed here."""


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Education(Contract):
    major: Text | None = None
    level: Text | None = None
    status: Text | None = None
    start: Text | None = None
    end: Text | None = None
    school: Text
    degree: Text | None
    year: Annotated[int, Field(strict=True, ge=1900, le=2200)] | None


    @model_serializer(mode="wrap")
    def preserve_legacy_shape(self, handler):
        data = handler(self)
        # Existing snapshots and manual submissions omit the optional keys.
        if not any(getattr(self, key) for key in ("major", "level", "status", "start", "end")):
            return {k: v for k, v in data.items() if k in ("school", "degree", "year")}
        return data


class Activity(Contract):
    contributions: list[Text] = Field(default_factory=list, max_length=12)
    technologies: list[Text] = Field(default_factory=list, max_length=40)
    role: Text | None
    start: Text | None
    end: Text | None


class Experience(Activity):
    company: Text
    kind: Literal["employment", "internship"] | None = None

    @model_serializer(mode="wrap")
    def legacy_shape(self, handler):
        data = handler(self)
        if not (self.contributions or self.technologies or self.kind):
            return {k: data[k] for k in ("company", "role", "start", "end")}
        return data


class Project(Activity):
    name: Text
    employer: Text | None = None


class Evidence(Contract):
    page: int = Field(ge=1, strict=True)
    quote: Text


class Attribute(Contract):
    label: Text
    value: Text
    unit: Text | None
    condition: Text | None
    source_id: Text


class Supplement(Contract):
    category: Literal["research", "publication", "award", "certificate", "custom", "unknown"]
    title: Text
    source_id: Text
    attributes: list[Attribute] = Field(max_length=30)


class Supplements(Contract):
    sections: list[Supplement] = Field(default_factory=list, max_length=60)


class Profile(Supplements):
    review_fields: list[Text] = Field(default_factory=list, max_length=100)
    name: Text | None
    email: EmailStr | None
    phone: Annotated[str, Field(pattern=r"^\+?[0-9() .-]{6,30}$")] | None
    education: list[Education]
    experience: list[Experience]
    skills: list[Text]
    links: list[HttpUrl]
    evidence: list[Evidence]
    projects: list[Project] = Field(default_factory=list, max_length=60)

    @model_serializer(mode="wrap")
    def legacy_shape(self, handler):
        data = handler(self)
        if not self.review_fields:
            data.pop("review_fields", None)
        if not self.sections:
            data.pop("sections", None)
        if not self.projects:
            data.pop("projects", None)
        return data


class Finding(Contract):
    id: Text
    status: Literal["supported", "partial", "not_mentioned"]
    quote: Text | None
    page: int | None
    question: Text


class Findings(Contract):
    findings: list[Finding]


class Reply(Contract):
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\r\n]+$")
    body: str = Field(min_length=1, max_length=6000)
