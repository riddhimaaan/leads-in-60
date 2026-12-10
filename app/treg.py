"""The one data client. Every outside data call goes through Treg with the user's own token.

Docs: https://treg.to/docs and https://treg.to/skill.md
- POST {base}/call/<endpoint id> with header X-Treg-Token. The body is the provider's own request
  (direct endpoints such as prospeo.companies.search) or a short routed request (treg.people.search).
- The answer body is relayed unchanged. Routed tools answer {output, raw, _treg}.
- What was charged is the response header X-Treg-Cost-Micro. X-Treg-Route-Max-Cost caps one call.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings
from .meter import Meter


class TregError(Exception):
    """Treg refused the call itself (bad token, empty balance). Retrying elsewhere will not help."""


# Treg's own refusals that mean the user has to act. Provider errors are relayed, not raised.
_FATAL = {
    401: "The Treg token was rejected. Check the token you entered.",
    402: "Your Treg balance is too low for this call. Top up at https://treg.to/app.",
    403: "Treg refused the call for this team (funds or permissions). Check your Treg account.",
}
_FATAL_402_REASONS = {"insufficient_balance", "credit_insufficient", "funds_required", "payment_required"}


@dataclass
class TregResult:
    status: int
    body: Any
    cost_usd: float
    served_by: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def output(self) -> dict:
        """The normalized part of a routed answer ({} for direct calls)."""
        return (self.body.get("output") or {}) if isinstance(self.body, dict) else {}

    @property
    def meta(self) -> dict:
        return (self.body.get("_treg") or {}) if isinstance(self.body, dict) else {}


def _reason(body: Any) -> str:
    if isinstance(body, dict):
        for k in ("error", "reason", "code"):
            v = body.get(k)
            if isinstance(v, str):
                return v
    return ""


class Treg:
    def __init__(self, settings: Settings, token: str, client: httpx.AsyncClient, meter: Meter):
        self.s, self.token, self.http, self.meter = settings, token, client, meter
        self._sem = asyncio.Semaphore(max(1, settings.treg_concurrency))

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def call(self, endpoint_id: str, body: dict, *, max_cost: float, headers: dict | None = None,
                   timeout: float = 20) -> TregResult:
        """One call. `max_cost` (USD) is both Treg's per-call ceiling and the meter's hold."""
        if not self.token:
            raise TregError("No Treg token was given.")
        hdrs = {"X-Treg-Token": self.token, "X-Treg-Route-Max-Cost": f"{max_cost:.4f}", **(headers or {})}
        url = f"{self.s.treg_base_url}/call/{endpoint_id}"
        async with self._sem, self.meter.charge("treg", endpoint_id, max_cost) as c:
            r = None
            for attempt in range(2):
                r = await self.http.post(url, json=body, headers=hdrs, timeout=timeout)
                if r.status_code == 429 and attempt == 0:
                    wait = r.headers.get("Retry-After", "1")
                    await asyncio.sleep(min(float(wait) if wait.replace(".", "", 1).isdigit() else 1.0, 3.0))
                    continue
                break
            assert r is not None
            micro = r.headers.get("X-Treg-Cost-Micro")
            if micro is not None and micro.strip().lstrip("-").isdigit():
                c.actual = int(micro) / 1_000_000
            elif r.status_code >= 400:
                c.actual = 0.0  # refusals and relayed provider errors are not charged
            try:
                data: Any = r.json()
            except ValueError:
                data = r.text
            fatal = _FATAL.get(r.status_code)
            if fatal and (r.status_code != 402 or _reason(data) in _FATAL_402_REASONS or not _reason(data)):
                # A 401/402/403 from Treg itself. A provider's own 4xx carries X-Treg-Served-By.
                if not r.headers.get("X-Treg-Served-By"):
                    raise TregError(fatal)
            return TregResult(status=r.status_code, body=data, cost_usd=c.actual or 0.0,
                              served_by=r.headers.get("X-Treg-Served-By", ""))
