"""A request with several parameter types and a nested JSON body."""

from typing import Literal

from pydantic import BaseModel, Field

from src.instrumentation import instrument_branches


class Configuration(BaseModel):
    level: Literal["low", "high"]


class ProcessPayload(BaseModel):
    label: Literal["new", "old"]
    tags: list[int] = Field(min_length=1, max_length=3)
    config: Configuration
    active: bool


@instrument_branches
def process(item_id, score, mode, enabled, x_tier, session, note, payload):
    result = 0
    if item_id == 7:
        result += 1
    if score > 0.7:
        result += 2
    if mode == "advanced":
        result += 4
    if enabled:
        result += 8
    if x_tier == "gold":
        result += 16
    if session == "warm":
        result += 32
    if note:
        result += 64
    if payload.label == "new":
        result += 128
    if len(payload.tags) > 1:
        result += 256
    if payload.config.level == "high":
        result += 512
    if payload.active:
        result += 1024
    return result
