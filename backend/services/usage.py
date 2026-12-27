"""Estimate standard text prices, stored as integer billionths of a dollar."""

import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from backend.models import ModelCall


def estimate(model, inputs, cached, outputs):
    # Peak USD rates from https://api-docs.deepseek.com/quick_start/pricing
    prices = {
        "gpt-5.4-mini": (750, 75, 4500),
        "gpt-5.4-mini-2026-03-17": (750, 75, 4500),
        "deepseek-flash": (300, 6, 1200),
        "deepseek-v4-pro": (1320, 44, 3960),
    }
    if model not in prices or None in (
        inputs,
        cached,
        outputs,
    ):
        return None
    if not (0 <= cached <= inputs and outputs >= 0):
        return None
    miss, hit, generated = prices[model]
    return (inputs - cached) * miss + cached * hit + outputs * generated


def record(engine, service, model, elapsed_ms, success, usage):
    inputs = getattr(usage, "input_tokens", None)
    outputs = getattr(usage, "output_tokens", None)
    cached = getattr(
        getattr(usage, "input_tokens_details", None), "cached_tokens", None
    )
    if hasattr(usage, "prompt_tokens"):
        inputs = usage.prompt_tokens
        outputs = usage.completion_tokens
        cached = getattr(usage, "prompt_cache_hit_tokens", None)
    try:
        with engine.begin() as conn:
            conn.execute(
                ModelCall.__table__.insert().values(
                    service=service,
                    model=model,
                    elapsed_ms=elapsed_ms,
                    success=int(success),
                    input_tokens=inputs,
                    cached_tokens=cached,
                    output_tokens=outputs,
                    cost_nano_usd=estimate(model, inputs, cached, outputs),
                )
            )
    except SQLAlchemyError:
        # A telemetry failure must never cause another billable model request.
        logging.getLogger(__name__).warning("model_usage_write_failed")


def summary(db, day, timezone):
    def midnight(d):
        return (
            datetime.combine(d, time.min, ZoneInfo(timezone))
            .astimezone(UTC)
            .replace(tzinfo=None)
        )

    c = ModelCall
    stmt = (
        select(
            c.service,
            c.model,
            func.count().label("calls"),
            func.sum(c.success).label("success"),
            func.avg(c.elapsed_ms).label("ms"),
            func.sum(c.input_tokens).label("inputs"),
            func.sum(c.output_tokens).label("outputs"),
            func.sum(c.cost_nano_usd).label("cost"),
            (func.count() - func.count(c.cost_nano_usd)).label("unknown"),
        )
        .where(
            c.created_at >= midnight(day),
            c.created_at < midnight(day + timedelta(days=1)),
        )
        .group_by(c.service, c.model)
        .order_by(c.service, c.model)
    )
    return db.execute(stmt).all()
