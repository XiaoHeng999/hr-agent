from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from email_validator import EmailNotValidError, validate_email
from pydantic import Field, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", hide_input_in_errors=True
    )

    layout_enabled: bool = False
    ocr_enabled: bool = False
    fixture_dir: Path | None = None
    mail_source: Literal["fixture", "gmail"] = "fixture"
    ai_provider: Literal["fixture", "openai", "deepseek"] = "fixture"
    email_send_mode: Literal["dry_run", "gmail"] = "dry_run"
    allowed_recipients: str = Field(default="", repr=False)
    database_url: str = Field(default="sqlite:///./var/talent.db", repr=False)

    openai_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    openai_model: str = "gpt-5.4-mini"
    deepseek_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    deepseek_model: str = "deepseek-flash"
    gmail_client_file: Path = Path("var/secrets/client.json")
    gmail_token_file: Path = Path("var/secrets/token.json")
    gmail_label: str = "VAUX-Applications"

    poll_seconds: PositiveInt = 120
    report_timezone: str = "Asia/Shanghai"
    report_hour: int = Field(default=18, ge=0, le=23)
    max_attachment_mb: PositiveInt = 10

    @field_validator("database_url")
    @classmethod
    def local_sqlite_file(cls, value: str) -> str:
        try:
            url = make_url(value)
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a SQLite file URL") from None
        if (
            url.drivername != "sqlite"
            or url.host
            or url.username
            or url.password
            or url.port
            or url.query
            or not url.database
            or url.database == ":memory:"
        ):
            raise ValueError("DATABASE_URL must be a local SQLite file URL")
        return value

    @field_validator("report_timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError("Unknown REPORT_TIMEZONE") from None
        return value

    @field_validator("allowed_recipients")
    @classmethod
    def single_test_address(cls, value: str) -> str:
        if not value.strip():
            return ""
        try:
            return validate_email(value.strip(), check_deliverability=False).normalized
        except EmailNotValidError:
            raise ValueError(
                "ALLOWED_RECIPIENTS requires one plain email address"
            ) from None

    @model_validator(mode="after")
    def validate_modes(self) -> Self:
        if self.email_send_mode == "gmail" and not self.allowed_recipients:
            raise ValueError("Gmail sending requires ALLOWED_RECIPIENTS")
        if (
            self.ai_provider == "openai"
            and not self.openai_api_key.get_secret_value().strip()
        ):
            raise ValueError("OpenAI requires OPENAI_API_KEY")
        if self.ai_provider == "deepseek" and not self.deepseek_api_key.get_secret_value().strip():
            raise ValueError("DeepSeek requires DEEPSEEK_API_KEY")
        uses_gmail = self.mail_source == "gmail" or self.email_send_mode == "gmail"
        if uses_gmail and (
            not self.gmail_client_file.is_file() or not self.gmail_token_file.is_file()
        ):
            raise ValueError("Gmail requires local OAuth client and token files")
        return self
