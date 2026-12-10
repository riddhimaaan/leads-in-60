"""Signal lane 2: job posts from the last 7 days, through Treg's routed job search.

`treg.companies.jobs.search` asks several job indexes (cheapest first) and returns each provider's own
rows in `output.jobs`, so the fields are read defensively. The 60-second promise never depends on
this lane.
"""
from __future__ import annotations

import asyncio

from ..models import ICP, Company, Signal
from ..treg import Treg
from ..webtext import normalize_domain

ENDPOINT = "treg.companies.jobs.search"
HOLD_PER_SEARCH = 0.08  # USD ceiling per keyword (about $0.0015 per row on the cheapest index)

_COMPANY = ("company_name", "companyName", "company", "employer_name", "employer", "organization",
            "hiring_organization", "hiringOrganization")
_DOMAIN = ("company_domain", "companyDomain", "domain", "company_website", "companyWebsite", "website")
_TITLE = ("title", "job_title", "jobTitle", "position", "name")
_DATE = ("date_posted", "datePosted", "posted_at", "postedAt", "published_at", "publishedAt", "postedDate",
         "first_seen_at", "discovered_at", "listedAt", "date")
_URL = ("url", "job_url", "jobUrl", "final_url", "apply_url", "applyUrl", "link")
_LOCATION = ("location", "job_location", "jobLocation", "locations")


def _pick(item: dict, keys: tuple[str, ...], sub: tuple[str, ...] = ("name", "url")) -> str:
    for k in keys:
        v = item.get(k)
        if isinstance(v, dict):
            v = next((v.get(s) for s in sub if v.get(s)), None)
        elif isinstance(v, list):
            v = next((x if isinstance(x, str) else (x or {}).get("name") for x in v), None) if v else None
        if v:
            return str(v)
    return ""


def items_to_companies(items: list[dict], keyword: str) -> list[Company]:
    by_name: dict[str, Company] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        name = _pick(it, _COMPANY)
        if not name or name.lower() in by_name:
            continue
        domain = _pick(it, _DOMAIN, ("domain", "website", "url"))
        nested = it.get("company") if isinstance(it.get("company"), dict) else {}
        domain = domain or str(nested.get("domain") or nested.get("website") or "")
        title = _pick(it, _TITLE) or keyword
        by_name[name.lower()] = Company(
            name=name, domain=normalize_domain(domain) if domain else "", source="jobs",
            linkedin_url=_pick(it, ("companyUrl", "companyLinkedinUrl", "company_linkedin_url", "company_url")),
            location=_pick(it, _LOCATION),
            signal=Signal(kind="hiring", summary=f"Hiring: {title}", date=_pick(it, _DATE)[:10],
                          url=_pick(it, _URL)),
        )
    return list(by_name.values())


async def find_hiring_companies(treg: Treg, icp: ICP, days: int = 7) -> list[Company]:
    if not treg.enabled or not icp.job_keywords:
        return []

    async def one(keyword: str) -> list[Company]:
        body: dict = {"title": keyword, "posted_within_days": days, "limit": 20}
        if icp.geos:
            body["location"] = icp.geos[0]
        res = await treg.call(ENDPOINT, body, max_cost=HOLD_PER_SEARCH, timeout=18,
                              headers={"X-Treg-Route-Strict-Filters": "1"})
        jobs = res.output.get("jobs") if res.ok else None
        return items_to_companies(jobs if isinstance(jobs, list) else [], keyword)

    results = await asyncio.gather(*(one(k) for k in icp.job_keywords[:2]), return_exceptions=True)
    if results and all(isinstance(r, BaseException) for r in results):
        raise results[0]
    out: list[Company] = []
    for r in results:
        if not isinstance(r, BaseException):
            out += r
    return out
