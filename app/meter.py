"""Spend meter, ported from TriggerLeads' engine/ledger.py (async, simpler).

Users pay with their own keys, so the per-run limit is the guard that matters; the daily limit
(shared by everyone using this server) is off when set to 0.

Rules (same as TriggerLeads):
- Every paid call goes through Meter.charge(). Before the call it reserves the most
  the call could cost (the hold) and checks the per-run and per-day limits.
- After the call the caller sets c.actual. If the real cost stays unknown, the hold
  is recorded and marked estimated, so we never show less than was spent.
- Paid calls are appended to data/ledger.jsonl, which feeds the daily limit.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

EPS = 1e-9


class LimitReached(Exception):
    def __init__(self, scope: str, limit: float, spent: float, wanted: float):
        self.scope = scope
        super().__init__(
            f"Stopped before a paid call: the {scope} limit is ${limit:.2f}, "
            f"${spent:.4f} is already spent or reserved, and this call can cost up to ${wanted:.4f}."
        )


@dataclass
class Charge:
    hold: float
    actual: float | None = None
    units: float = 0  # provider units, e.g. Prospeo credits


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _spent_today(path: Path, now: datetime) -> float:
    if not path.exists():
        return 0.0
    day = now.date().isoformat()
    total = 0.0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if str(e.get("ts", "")).startswith(day):
            total += float(e.get("usd", 0))
    return total


class Meter:
    def __init__(self, run_id: str, per_run: float, per_day: float, ledger_path: Path):
        self.run_id = run_id
        self.per_run, self.per_day = per_run, per_day
        self.ledger_path = ledger_path
        self.day_spent = _spent_today(ledger_path, _now())
        self.run_spent = 0.0
        self.estimated = 0.0
        self.by_provider: dict[str, float] = defaultdict(float)
        self.units: dict[str, float] = defaultdict(float)
        self.calls: dict[str, int] = defaultdict(int)
        self._pending = 0.0
        self._lock = asyncio.Lock()

    def _check(self, usd: float) -> None:
        for scope, spent, limit in (
            ("per-run", self.run_spent + self._pending, self.per_run),
            ("daily", self.day_spent + self._pending, self.per_day),
        ):
            if limit > 0 and spent + usd > limit + EPS:  # a limit of 0 is off
                raise LimitReached(scope, limit, spent, usd)

    @asynccontextmanager
    async def charge(self, provider: str, endpoint: str, hold: float) -> AsyncIterator[Charge]:
        async with self._lock:
            self._check(hold)
            self._pending += hold
        c = Charge(hold=hold)
        try:
            yield c
        finally:
            async with self._lock:
                self._pending -= hold
                self._record(provider, endpoint, c)

    def _record(self, provider: str, endpoint: str, c: Charge) -> None:
        estimated = c.actual is None
        usd = float(c.hold if estimated else c.actual)
        self.calls[f"{provider}:{endpoint}"] += 1
        self.units[provider] += c.units
        if usd <= 0:
            return
        self.run_spent += usd
        self.day_spent += usd
        self.by_provider[provider] += usd
        if estimated:
            self.estimated += usd
        try:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.ledger_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": _now().isoformat(), "run": self.run_id, "provider": provider,
                    "endpoint": endpoint, "usd": round(usd, 6), "units": c.units,
                    "estimated": estimated,
                }) + "\n")
        except OSError:
            pass

    def summary(self) -> dict:
        return {
            "usd_total": round(self.run_spent, 4),
            "usd_estimated_part": round(self.estimated, 4),
            "usd_by_provider": {k: round(v, 4) for k, v in self.by_provider.items()},
            "units": dict(self.units),
            "calls": dict(self.calls),
        }
