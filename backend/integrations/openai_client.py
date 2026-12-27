import json
from pathlib import Path

from openai import APIStatusError, OpenAI

from backend.schemas import Profile, Review


class OpenAIModel:
    def __init__(self, config):
        self.model = config.openai_model
        self.version = "openai-v1:" + self.model
        self.client = OpenAI(
            api_key=config.openai_api_key.get_secret_value(), timeout=40, max_retries=0
        )
        self.prompt = (
            Path(__file__).resolve().parents[1] / "prompts/parse.md"
        ).read_text()

    def parse_resume(self, pages, digest):
        try:
            response = self.client.responses.parse(
                model=self.model,
                instructions=self.prompt,
                input=json.dumps(pages, ensure_ascii=False),
                text_format=Profile,
                store=False,
            )
        except APIStatusError as exc:
            if exc.status_code in (408, 429) or exc.status_code >= 500:
                raise
            raise Review("model_request_rejected") from None
        if not response.output_parsed:
            raise Review("model_refused")
        return response.output_parsed.model_dump_json()

    def generate(self, task, data, schema):
        prompt = (
            Path(__file__).resolve().parents[1] / "prompts" / f"{task}.md"
        ).read_text()
        result = self.client.responses.parse(
            model=self.model,
            instructions=prompt,
            input=json.dumps(data, ensure_ascii=False),
            text_format=schema,
            store=False,
        )
        if not result.output_parsed:
            raise Review("model_refused")
        return result.output_parsed
