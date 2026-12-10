"""Stage 3: merge the lanes, remove duplicates and exclusions, judge fit, order signal-first."""
from __future__ import annotations

import asyncio
import re

from pydantic import BaseModel, Field

from .llm import LLM
from .models import ICP, Company
from .webtext import company_domain

_SUFFIX = re.compile(r"[,.]?\s+(inc|llc|ltd|limited|gmbh|corp|corporation|co|plc|sa|ag|bv|pty|srl|labs?|technologies|"
                     r"technology|software|ai|hq|group)\.?$", re.I)


def norm_name(name: str) -> str:
    n = (name or "").strip().lower()
    for _ in range(2):
        n = _SUFFIX.sub("", n).strip()
    return re.sub(r"[^a-z0-9]+", "", n)


def merge_candidates(signal: list[Company], fit: list[Company], name_map: dict[str, Company],
                     icp: ICP, exclude: list[str]) -> list[Company]:
    """Signal rows win over fit rows for the same domain; fit rows lend their firmographics."""
    by_norm = {norm_name(k): v for k, v in name_map.items()}
    blocked_domains = {company_domain(x) for x in [icp.own_domain or "", *icp.competitors, *exclude] if x} - {""}
    blocked_names = {norm_name(x) for x in exclude if x and "." not in x}

    def fill_domain(c: Company) -> Company:
        if c.domain:
            return c
        hit = name_map.get(c.name.lower()) or by_norm.get(norm_name(c.name))
        if hit:
            c = c.model_copy(update={
                "domain": hit.domain, "industry": c.industry or hit.industry,
                "headcount": c.headcount or hit.headcount, "location": c.location or hit.location,
                "linkedin_url": c.linkedin_url or hit.linkedin_url,
            })
        return c

    out: dict[str, Company] = {}
    for c in [*map(fill_domain, signal), *fit]:
        d = company_domain(c.domain)  # subdomains and platform hosts (apps.apple.com) are not companies
        if not d or d in blocked_domains or norm_name(c.name) in blocked_names:
            continue
        c = c.model_copy(update={"domain": d})
        prev = out.get(d)
        if prev is None:
            out[d] = c
        elif prev.signal is None and c.signal is not None:
            out[d] = c.model_copy(update={k: getattr(prev, k) or getattr(c, k)
                                          for k in ("industry", "headcount", "location", "linkedin_url")})
        elif prev.signal is not None and c.signal is None:
            out[d] = prev.model_copy(update={k: getattr(prev, k) or getattr(c, k)
                                             for k in ("industry", "headcount", "location", "linkedin_url")})
    return list(out.values())


class _Verdict(BaseModel):
    id: int
    fit_score: int = Field(ge=1, le=5)
    fit_reason: str = ""
    signal_relevant: bool = True


class _Verdicts(BaseModel):
    verdicts: list[_Verdict] = Field(default_factory=list)


JUDGE_SYSTEM = """You qualify companies as prospects for a seller. For EVERY company listed, reply with JSON:
{"verdicts": [{"id", "fit_score", "fit_reason", "signal_relevant"}]}
- fit_score 1-5: 5 = clearly the buyer profile, 3 = plausible, 1 = wrong (e.g. a competitor, a giant enterprise
  when the buyer is SMB, a non-business, a news site, an investor).
- fit_reason: max 15 words, why they fit or not, from the facts given only.
- signal_relevant: does the listed event really make them more likely to need the offer now? false if no event."""


async def judge(llm: LLM, icp: ICP, cands: list[Company], timeout: float = 20) -> None:
    """Sets fit_score / fit_reason in place. On failure, companies keep a neutral score of 3."""
    for c in cands:
        c.fit_score = c.fit_score or 3
    head = (f"Seller offer: {icp.offer_summary}\nBuyer: {icp.buyer_description}\n"
            f"Industries: {', '.join(icp.buyer_industries)}; headcount {icp.headcount_min}-{icp.headcount_max}; "
            f"geos: {', '.join(icp.geos) or 'any'}\nTriggers: {', '.join(icp.trigger_types)}")

    def line(i: int, c: Company) -> str:
        sig = f" | EVENT {c.signal.date}: {c.signal.summary}" if c.signal else ""
        return f"{i}. {c.name} ({c.domain}) | {c.industry or '?'} | {c.headcount or '?'} staff | {c.location or '?'}{sig}"

    idx = list(enumerate(cands))
    chunks = [idx[k:k + 15] for k in range(0, len(idx), 15)]  # small chunks run in parallel: ~5s each
    outs = await asyncio.gather(*(llm.json(
        _Verdicts, JUDGE_SYSTEM, head + "\n\nCompanies:\n" + "\n".join(line(i, c) for i, c in ch),
        max_tokens=2000, timeout=timeout) for ch in chunks), return_exceptions=True)
    for out in outs:
        if isinstance(out, BaseException):
            continue
        for v in out.verdicts:
            if 0 <= v.id < len(cands):
                c = cands[v.id]
                c.fit_score, c.fit_reason = v.fit_score, v.fit_reason.strip()
                if c.signal and not v.signal_relevant:
                    c.signal = None  # keep as a Fit lead


def order(cands: list[Company], keep: int, min_score: int = 3) -> list[Company]:
    good = [c for c in cands if c.fit_score >= min_score]
    # Signal leads first: best fit, then newest event.
    sig = sorted((c for c in good if c.signal), key=lambda c: (-c.fit_score, _neg_date(c.signal.date)))
    fit = sorted((c for c in good if not c.signal), key=lambda c: -c.fit_score)
    return (sig + fit)[:keep]


def _neg_date(d: str) -> str:
    # Sort helper: invert digits so later ISO dates sort first in ascending order.
    return "".join(chr(ord("9") - ord(ch) + ord("0")) if ch.isdigit() else ch for ch in (d or "0000-00-00"))
