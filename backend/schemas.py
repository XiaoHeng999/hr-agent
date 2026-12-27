from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl

Text = Annotated[str, Field(min_length=1, max_length=1000)]


class Review(Exception):
    """Only internal error codes may be passed here."""


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Education(Contract):
    school: Text
    degree: Text | None
    year: Annotated[int, Field(strict=True, ge=1900, le=2200)] | None


class Experience(Contract):
    company: Text
    role: Text | None
    start: Text | None
    end: Text | None


class Evidence(Contract):
    page: int = Field(ge=1, strict=True)
    quote: Text


class Profile(Contract):
    name: Text | None
    email: EmailStr | None
    phone: Annotated[str, Field(pattern=r"^\+?[0-9() .-]{6,30}$")] | None
    education: list[Education]
    experience: list[Experience]
    skills: list[Text]
    links: list[HttpUrl]
    evidence: list[Evidence]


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
