"""Orchestrator: runs the six stages with deadlines and streams progress events."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from . import contacts as contacts_stage
from . import copywriter, rank
from .config import Keys, Settings
from .export import to_rows, write_csv
from .icp import build_icp
from .llm import LLM
from .meter import LimitReached, Meter
from .models import ICP, Company, Lead, RunInput
from .sources import exa, hunter, jobs
from .sources.prospeo import Prospeo, fit_filters
from .treg import Treg, TregError


@dataclass
class Run:
    id: str
    input: RunInput
    status: str = "running"  # running | done | error
    created: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    events: list[dict] = field(default_factory=list)
    icp: ICP | None = None
    leads: list[Lead] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    spend: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: str = ""
    _subs: list[asyncio.Queue] = field(default_factory=list, repr=False)

    def emit(self, kind: str, **data: Any) -> None:
        ev = {"type": kind, "t": round(time.monotonic(), 2), **data}
        self.events.append(ev)
        for q in list(self._subs):
            q.put_nowait(ev)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subs:
            self._subs.remove(q)

    def to_json(self) -> dict:
        return {
            "id": self.id, "status": self.status, "created": self.created, "error": self.error,
            "input": self.input.model_dump(), "icp": self.icp.model_dump() if self.icp else None,
            "rows": to_rows(self.leads), "timings": self.timings, "spend": self.spend, "notes": self.notes,
        }


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)


async def _bounded(coro, seconds: float, default):
    try:
        return await asyncio.wait_for(coro, timeout=max(seconds, 1))
    except asyncio.TimeoutError:
        return default


async def run_pipeline(run: Run, settings: Settings, keys: Keys,
                       client: httpx.AsyncClient | None = None) -> Run:
    t0 = time.monotonic()
    runs_dir = settings.data_dir / "runs"
    meter = Meter(run.id, settings.limit_per_run_usd, settings.limit_per_day_usd, settings.data_dir / "ledger.jsonl")
    own_client = client is None
    client = client or httpx.AsyncClient(limits=httpx.Limits(max_connections=60))
    llm = LLM(settings, keys.llm, client, meter)
    treg = Treg(settings, keys.treg, client, meter)
    prospeo = Prospeo(treg)

    def mark(stage: str, started: float) -> None:
        run.timings[stage] = round(time.monotonic() - started, 2)
        run.emit("stage_done", stage=stage, seconds=run.timings[stage], elapsed=round(time.monotonic() - t0, 2))

    if not keys.treg:
        run.notes.append("No Treg token was given, so no companies or contacts could be looked up.")

    try:
        # 1. Understand the offer
        s = time.monotonic()
        run.emit("stage", stage="icp", label="Reading your website")
        icp, note = await asyncio.wait_for(build_icp(llm, client, run.input, timeout=settings.t_icp + 8),
                                           timeout=settings.t_icp + 10)
        run.icp = icp
        if note:
            run.notes.append(note)
        run.emit("icp", icp=icp.model_dump())
        mark("icp", s)

        # 2. Find companies: signal lanes + fit lane in parallel
        s = time.monotonic()
        run.emit("stage", stage="sourcing", label="Finding companies with fresh buying signals")
        lanes = {
            "news": asyncio.create_task(exa.find_signal_companies(treg, llm, icp)),
            "jobs": asyncio.create_task(jobs.find_hiring_companies(treg, icp)),
            "fit": asyncio.create_task(prospeo.search_companies(fit_filters(icp), pages=2)
                                       if prospeo.enabled else _empty()),
            "hunter": asyncio.create_task(hunter.discover_companies(treg, icp)),
        }
        done, pending = await asyncio.wait(lanes.values(), timeout=settings.t_sourcing)
        for t in pending:
            t.cancel()
        found: dict[str, list[Company]] = {}
        fatal: Exception | None = None
        for name, t in lanes.items():
            if t in done and not t.cancelled() and t.exception() is None:
                found[name] = t.result()
            else:
                found[name] = []
                err = t.exception() if t in done and not t.cancelled() else None
                if isinstance(err, (TregError, LimitReached)):
                    fatal = fatal or err  # a bad token or empty balance: no point going on
                    continue
                run.notes.append(f"{name} lane: {'timed out' if err is None else str(err)[:160]}")
        if fatal:
            raise fatal
        signal_cos = found["news"] + found["jobs"]
        no_domain = [c.name for c in signal_cos if not c.domain]
        name_map = await _bounded(prospeo.domains_for_names(no_domain), 6, {}) if (no_domain and prospeo.enabled) else {}
        run.emit("sourced", news=len(found["news"]), jobs=len(found["jobs"]), fit=len(found["fit"]),
                 hunter=len(found["hunter"]))
        mark("sourcing", s)

        # 3. Rank
        s = time.monotonic()
        run.emit("stage", stage="rank", label="Checking which ones really fit")
        cands = rank.merge_candidates(signal_cos, found["fit"] + found["hunter"], name_map, icp, run.input.exclude)
        await _bounded(rank.judge(llm, icp, cands, timeout=settings.t_rank), settings.t_rank, None)
        shortlist = rank.order(cands, keep=settings.lead_count + 8)
        run.emit("ranked", candidates=len(cands), shortlist=len(shortlist),
                 signal=sum(1 for c in shortlist if c.signal))
        mark("rank", s)
        if not shortlist:
            raise RuntimeError("No matching companies were found. Try adding a short description of who you sell to.")

        # 4. Contacts
        s = time.monotonic()
        run.emit("stage", stage="contacts", label="Finding the right person and their email")
        chosen: dict = {}  # filled as contacts are found, so the deadline keeps partial results
        await _bounded(contacts_stage.find_contacts(prospeo, treg, client, icp, shortlist, chosen),
                       settings.t_contacts, None)
        chosen = dict(chosen)  # stop late writes from a cancelled search changing the result
        with_ct = [c for c in shortlist if c.domain in chosen and chosen[c.domain].full_name]
        without = [c for c in shortlist if c not in with_ct]
        final = (with_ct + without)[: settings.lead_count]
        final.sort(key=lambda c: shortlist.index(c))  # keep signal-first order
        run.leads = [Lead(company=c, contact=chosen.get(c.domain)) for c in final]
        for lead in run.leads:
            if not lead.contact or not lead.contact.full_name:
                lead.notes.append("No named contact found")
        run.emit("contacts", with_contact=len(with_ct), with_email=sum(1 for l in run.leads if l.contact and l.contact.email))
        mark("contacts", s)

        # 5. Copy
        s = time.monotonic()
        run.emit("stage", stage="copy", label="Writing first lines and scripts")
        copy_err = await _bounded(copywriter.write_copy(llm, icp, run.leads, timeout=settings.t_copy),
                                  settings.t_copy + 2, "timed out")
        if copy_err:
            run.notes.append(f"copy: {copy_err[:160]}")
        for lead in run.leads:
            if not lead.copy_:
                lead.notes.append("Copy not written in time")
        mark("copy", s)
        run.status = "done"
    except (LimitReached, TregError) as exc:
        run.status, run.error = "error", str(exc)
    except Exception as exc:  # deliver whatever we have
        run.status, run.error = "error", str(exc)[:500] or type(exc).__name__
    finally:
        # 6. Deliver
        run.timings["total"] = round(time.monotonic() - t0, 2)
        run.spend = meter.summary()
        if run.leads:
            write_csv(runs_dir / f"{run.id}.csv", run.leads)
        save(run, runs_dir)
        run.emit("done", status=run.status, error=run.error, rows=to_rows(run.leads),
                 timings=run.timings, spend=run.spend, notes=run.notes)
        if own_client:
            await client.aclose()
    return run


async def _empty() -> list:
    return []


def save(run: Run, runs_dir: Path) -> None:
    runs_dir.mkdir(parents=True, exist_ok=True)
    (runs_dir / f"{run.id}.json").write_text(json.dumps(run.to_json(), indent=1), encoding="utf-8")
