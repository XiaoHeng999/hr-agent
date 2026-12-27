import json
from pathlib import Path
from time import monotonic

from openai import APIStatusError, OpenAI

from backend.schemas import Profile, Review
from backend.services.layout import indexed_pages
from backend.services.grounding import normalize_live_profile
from backend.services.usage import record

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


class OpenAIModel:
    def __init__(self, config, engine=None):
        self.engine = engine
        self.deepseek = config.ai_provider == "deepseek"
        if self.deepseek:
            self.model = config.deepseek_model
            self.version = "deepseek-v4:" + self.model
            self.client = OpenAI(
                api_key=config.deepseek_api_key.get_secret_value(),
                base_url="https://api.deepseek.com", timeout=60, max_retries=0,
            )
            return
        self.model = config.openai_model
        self.version = "openai-v5:" + self.model
        self.client = OpenAI(
            api_key=config.openai_api_key.get_secret_value(), timeout=40, max_retries=0
        )

    def parse_resume(self, pages, digest):
        profile = self.generate("parse", indexed_pages(pages), Profile)
        return normalize_live_profile(profile, pages).model_dump_json()

    def generate(self, task, data, schema):
        prompt = (PROMPTS / f"{task}.md").read_text()
        start = monotonic()
        response = None
        success = False
        try:
            if getattr(self, "deepseek", False):
                response = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": prompt + "\nReturn a JSON object matching this JSON schema: "
                         + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
                        {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
                    ],
                    response_format={"type": "json_object"},
                    extra_body={"thinking": {"type": "disabled"}},
                )
                if not response.choices or response.choices[0].finish_reason != "stop":
                    raise Review("model_refused")
                parsed = schema.model_validate_json(response.choices[0].message.content or "")
                success = True
                return parsed
            response = self.client.responses.parse(
                model=self.model,
                instructions=prompt,
                input=json.dumps(data, ensure_ascii=False),
                text_format=schema,
                store=False,
            )
            if not response.output_parsed:
                raise Review("model_refused")
            success = True
            return response.output_parsed
        except APIStatusError as exc:
            if exc.status_code in (408, 429) or exc.status_code >= 500:
                raise
            raise Review("model_request_rejected") from None
        finally:
            if self.engine is not None:
                record(
                    self.engine,
                    task,
                    self.model,
                    round((monotonic() - start) * 1000),
                    success,
                    getattr(response, "usage", None),
                )
