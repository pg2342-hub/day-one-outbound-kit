"""Thin wrapper around the Anthropic SDK: one-off calls, batches, and a cost tally.

Every model call in the kit goes through here so the cost of a run is counted in one place.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

MODEL = "claude-opus-5-5"
# USD per million tokens for claude-opus-5-5 (standard API). Batches are half price.
PRICE = {"input": 4.00, "output": 20.00, "cache_write": 5.00, "cache_read": 0.20}


@dataclass
class Tally:
    calls: int = 0
    usd: float = 0.0
    by_stage: dict = field(default_factory=dict)

    def add(self, stage: str, usage, batch: bool) -> float:
        f = 0.5 if batch else 1.0
        cost = f * (
            (getattr(usage, "input_tokens", 0) or 0) * PRICE["input"]
            + (getattr(usage, "output_tokens", 0) or 0) * PRICE["output"]
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * PRICE["cache_write"]
            + (getattr(usage, "cache_read_input_tokens", 0) or 0) * PRICE["cache_read"]
        ) / 1_000_000
        self.calls += 1
        self.usd += cost
        self.by_stage[stage] = self.by_stage.get(stage, 0.0) + cost
        return cost

    def as_dict(self) -> dict:
        return {"calls": self.calls, "usd": round(self.usd, 4),
                "by_stage": {k: round(v, 4) for k, v in self.by_stage.items()}}


def _client():
    import anthropic  # imported lazily so tests run without the SDK

    return anthropic.Anthropic()


def _text(msg) -> str:
    if msg.stop_reason == "refusal":
        raise RuntimeError("model refused")
    return next(b.text for b in msg.content if b.type == "text")


def call_json(system: list, user: str, schema: dict, tally: Tally, stage: str,
              effort: str = "medium", max_tokens: int = 16000) -> dict:
    """One structured call. `system` is a list of text blocks (put cache_control on the stable one)."""
    msg = _client().messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    tally.add(stage, msg.usage, batch=False)
    return json.loads(_text(msg))


def batch_json(requests: list[tuple[str, list, str]], schema: dict, tally: Tally, stage: str,
               effort: str = "medium", max_tokens: int = 16000, poll: int = 30) -> dict[str, dict]:
    """Run (custom_id, system, user) requests through the Batches API. Returns {custom_id: parsed}.

    Failed items come back as {"_error": "..."} so the caller can count them instead of losing them.
    """
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    client = _client()
    batch = client.messages.batches.create(requests=[
        Request(custom_id=cid, params=MessageCreateParamsNonStreaming(
            model=MODEL, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        ))
        for cid, system, user in requests
    ])
    while True:
        b = client.messages.batches.retrieve(batch.id)
        if b.processing_status == "ended":
            break
        time.sleep(poll)
    out: dict[str, dict] = {}
    for r in client.messages.batches.results(batch.id):
        if r.result.type == "succeeded":
            msg = r.result.message
            tally.add(stage, msg.usage, batch=True)
            try:
                out[r.custom_id] = json.loads(_text(msg))
            except Exception as e:  # refusal or bad JSON
                out[r.custom_id] = {"_error": str(e)}
        else:
            out[r.custom_id] = {"_error": r.result.type}
    return out
