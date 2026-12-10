"""The one LLM client. Speaks the OpenAI-compatible chat API.

Today it points at OpenRouter; later at the project's own LiteLLM on the VPS.
Per-user usage limits (virtual keys, budgets) will plug in here.
"""
from __future__ import annotations

import json
import re
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .config import Settings
from .meter import Meter

T = TypeVar("T", bound=BaseModel)

# Most a single call may cost, reserved by the meter before the call (USD).
HOLD_FAST = 0.02
HOLD_WRITER = 0.12


class LLMError(Exception):
    pass


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(text: str):
    """Parse JSON from a model reply, tolerating code fences and leading prose."""
    text = _FENCE.sub("", text.strip()).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise LLMError("No JSON in model reply.")
    end = max(text.rfind("}"), text.rfind("]"))
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"Bad JSON in model reply: {exc}") from exc


class LLM:
    def __init__(self, settings: Settings, api_key: str, client: httpx.AsyncClient, meter: Meter):
        self.s, self.key, self.http, self.meter = settings, api_key, client, meter

    async def _chat(self, model: str, messages: list[dict], max_tokens: int, timeout: float, hold: float,
                    reasoning: dict | None = None) -> str:
        if not self.key:
            raise LLMError("LLM_API_KEY is not set.")
        body = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
            "usage": {"include": True},  # OpenRouter: returns the real cost in usage.cost
        }
        if reasoning:
            # OpenRouter's reasoning control. Left alone, DeepSeek flash thinks ~10s per call and can use up
            # max_tokens before writing any JSON; Sonnet at default effort needs ~20s for 5 leads of copy.
            body["reasoning"] = reasoning
        headers = {"Authorization": f"Bearer {self.key}", "X-Title": "leads-in-60"}
        must_reason = False
        async with self.meter.charge("llm", model, hold) as c:
            r = await self.http.post(
                f"{self.s.llm_base_url}/chat/completions", json=body, headers=headers, timeout=timeout
            )
            if r.status_code >= 400:
                if r.status_code < 500:
                    c.actual = 0.0  # a refused request is not billed
                must_reason = bool(reasoning) and r.status_code == 400 and "reasoning" in r.text.lower()
                if not must_reason:
                    raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
            else:
                data = r.json()
                usage = data.get("usage") or {}
                if isinstance(usage.get("cost"), (int, float)):
                    c.actual = float(usage["cost"])
                c.units = float(usage.get("total_tokens") or 0)
        if must_reason:  # this model rejects that setting (e.g. Sonnet 5.5 can't turn reasoning off): ask plainly
            return await self._chat(model, messages, max_tokens, timeout, hold, reasoning=None)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected LLM response: {str(data)[:300]}") from exc

    async def json(
        self,
        schema: type[T],
        system: str,
        user: str,
        *,
        writer: bool = False,
        max_tokens: int = 2000,
        timeout: float = 30,
    ) -> T:
        """Ask for JSON matching `schema`. One retry with the validation error on failure."""
        model = self.s.model_writer if writer else self.s.model_fast
        hold = HOLD_WRITER if writer else HOLD_FAST
        reasoning = None
        if self.s.llm_light_reasoning:
            reasoning = {"effort": "low"} if writer else {"enabled": False}
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_err: Exception | None = None
        for _ in range(2):
            text = await self._chat(model, messages, max_tokens, timeout, hold, reasoning=reasoning)
            try:
                return schema.model_validate(parse_json(text))
            except (LLMError, ValidationError) as exc:
                last_err = exc
                messages = messages + [
                    {"role": "assistant", "content": text[:4000]},
                    {"role": "user", "content": f"That reply was not valid. Error: {str(exc)[:500]}. "
                                                "Reply again with only the corrected JSON object."},
                ]
        raise LLMError(f"Model did not return valid JSON: {last_err}")
