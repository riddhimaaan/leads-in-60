"""Signal lane 1: Exa news search (through Treg) for dated trigger events; the fast model pulls out companies.

Treg relays Exa's own /search (https://docs.exa.ai/reference/search) as `exa.web.search.news`,
about $0.007 a call for 10 results.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from ..llm import LLM
from ..models import ICP, Company, Signal
from ..treg import Treg
from ..webtext import normalize_domain

ENDPOINT = "exa.web.search.news"
HOLD_PER_SEARCH = 0.02


async def search(treg: Treg, query: str, days: int = 14, n: int = 10) -> list[dict]:
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    body = {
        "query": query,
        "numResults": n,
        "category": "news",
        "startPublishedDate": start,
        "contents": {"highlights": {"maxCharacters": 700}},
    }
    res = await treg.call(ENDPOINT, body, max_cost=HOLD_PER_SEARCH, timeout=12)
    if not res.ok or not isinstance(res.body, dict):
        return []
    return res.body.get("results") or []


class _Found(BaseModel):
    i: int  # index of the search result it came from
    company_name: str
    domain: str | None = None
    event_kind: str
    event_summary: str = Field(description="max 20 words, facts only")
    date: str | None = None


class _Extraction(BaseModel):
    companies: list[_Found] = Field(default_factory=list)


EXTRACT_SYSTEM = """You read news search results and list the companies that are having a buying-trigger event.
Reply with JSON: {"companies": [{"i", "company_name", "domain", "event_kind", "event_summary", "date"}]}.
Rules:
- Only a specific, named company that IS the subject of the event (the one raising, hiring, launching...).
  Never the news site, an investor, a list article, or a big public company in passing.
- Only companies that could plausibly buy the seller's offer (see buyer profile).
- domain: only if the text shows it, else null. Never guess a domain.
- event_kind: one of funding, hiring, launch, new leader, expansion, partnership, other.
- event_summary: max 20 words, only facts in the text (amount, round, role, product...).
- date: YYYY-MM-DD from the result's published date.
- i: the result number. Skip results with no qualifying company."""


async def find_signal_companies(treg: Treg, llm: LLM, icp: ICP, days: int = 14) -> list[Company]:
    if not treg.enabled or not icp.exa_queries:
        return []
    batches = await asyncio.gather(*(search(treg, q, days) for q in icp.exa_queries), return_exceptions=True)
    if batches and all(isinstance(b, BaseException) for b in batches):
        raise batches[0]  # e.g. a rejected Treg token: say so instead of "found nothing"
    results: list[dict] = []
    seen: set[str] = set()
    for b in batches:
        if isinstance(b, BaseException):
            continue
        for r in b:
            if r.get("url") and r["url"] not in seen:
                seen.add(r["url"])
                results.append(r)
    if not results:
        return []

    def render(chunk: list[tuple[int, dict]]) -> str:
        lines = []
        for i, r in chunk:
            hl = " … ".join(r.get("highlights") or [])[:700]
            lines.append(f"[{i}] {r.get('title','')} | {r.get('publishedDate','')[:10]} | {r.get('url')}\n{hl}")
        return "\n\n".join(lines)

    head = (f"Seller offer: {icp.offer_summary}\nBuyer profile: {icp.buyer_description} "
            f"Industries: {', '.join(icp.buyer_industries)}. Triggers that matter: {', '.join(icp.trigger_types)}")
    indexed = list(enumerate(results))
    chunks = [indexed[k:k + 25] for k in range(0, len(indexed), 25)]
    outs = await asyncio.gather(*(llm.json(_Extraction, EXTRACT_SYSTEM, f"{head}\n\nResults:\n{render(ch)}",
                                           max_tokens=2500, timeout=20) for ch in chunks),
                                return_exceptions=True)
    companies: list[Company] = []
    for out in outs:
        if isinstance(out, BaseException):
            continue
        for f in out.companies:
            if not (0 <= f.i < len(results)):
                continue
            src = results[f.i]
            dom = normalize_domain(f.domain or "")
            if dom and dom == normalize_domain(src.get("url", "")):
                dom = ""  # that is the news site, not the company
            companies.append(Company(
                name=f.company_name.strip(), domain=dom, source="exa",
                signal=Signal(kind=f.event_kind, summary=f.event_summary,
                              date=(f.date or src.get("publishedDate", ""))[:10], url=src.get("url", "")),
            ))
    return companies
