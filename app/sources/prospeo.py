"""Prospeo through Treg: company search (fit lane + name→domain) and person search.

Treg relays Prospeo's own API (https://prospeo.io/api-docs), so the filter objects are Prospeo's:
- Search: 25 results per page, one charge per page that returns results; a page asked again within
  30 days is free. No results is a 400 with error_code NO_RESULTS, not charged.
Emails are found per person with Treg's routed finder (see contacts.py), not Prospeo's bulk enrich,
which Treg does not carry.
"""
from __future__ import annotations

import asyncio
from typing import Any

from ..models import Company, Contact
from ..treg import Treg
from ..webtext import company_domain, normalize_domain

HOLD_PER_PAGE = 0.05  # USD ceiling per search page (listed price $0.0245)
BAD_TITLE_WORDS = ["Intern", "Engineer", "Developer", "Designer", "Analyst", "Assistant", "Coordinator",
                   "Recruit", "Account Executive", "Sales Development", "Business Development Representative",
                   "Student", "Freelance", "Advisor", "Investor", "Board Member"]
_ENDPOINTS = {"/search-company": "prospeo.companies.search", "/search-person": "prospeo.people.search"}


def fit_filters(icp) -> dict:
    """Prospeo company-search filters from the ICP. Filters Prospeo rejects are dropped on retry."""
    f: dict[str, Any] = {}
    if icp.company_keywords:
        f["company_keywords"] = {"include": icp.company_keywords[:20], "include_all": False}
    if icp.buyer_industries:
        f["company_industry"] = {"include": icp.buyer_industries[:10]}
    if icp.headcount_min or icp.headcount_max:
        f["company_headcount_custom"] = {"min": icp.headcount_min or 1, "max": icp.headcount_max or 100000}
    if icp.geos:
        f["company_location_search"] = {"include": icp.geos[:5]}
    # Own domain and competitors are removed later in rank.py (exclude-only filters are rejected).
    return f


class ProspeoError(Exception):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"Prospeo {code} {detail}".strip())


class Prospeo:
    def __init__(self, treg: Treg):
        self.treg = treg

    @property
    def enabled(self) -> bool:
        return self.treg.enabled

    async def _post(self, path: str, body: dict) -> dict:
        res = await self.treg.call(_ENDPOINTS[path], body, max_cost=HOLD_PER_PAGE, timeout=15)
        data = res.body if isinstance(res.body, dict) else {}
        if data.get("error") or not res.ok:
            code = str(data.get("error_code") or f"HTTP{res.status}")
            raise ProspeoError(code, str(data.get("filter_error") or data.get("message") or "")[:200])
        return data

    # ---- companies -----------------------------------------------------------------------------
    @staticmethod
    def _company(raw: dict, source: str = "prospeo") -> Company | None:
        c = raw.get("company") or raw
        domain = normalize_domain(c.get("domain") or c.get("website") or "")
        if not c.get("name") or not domain:
            return None
        loc = c.get("location") or {}
        loc_s = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x) if isinstance(loc, dict) else str(loc)
        return Company(
            name=c["name"], domain=domain, industry=c.get("industry") or "",
            headcount=str(c.get("employee_range") or c.get("employee_count") or ""),
            location=loc_s, linkedin_url=c.get("linkedin_url") or "", source=source,  # type: ignore[arg-type]
        )

    async def search_companies(self, filters: dict, pages: int = 2) -> list[Company]:
        """Fit lane. Tries the full filter set, then drops filters Prospeo rejects or that find nothing."""
        attempts = [filters]
        for drop in ("company_location_search", "company_industry", "company_headcount_custom"):
            if drop in attempts[-1]:
                attempts.append({k: v for k, v in attempts[-1].items() if k != drop})
        for f in attempts:
            out: list[Company] = []
            try:
                for page in range(1, pages + 1):
                    data = await self._post("/search-company", {"page": page, "filters": f})
                    out += [c for c in (self._company(x) for x in data.get("results", [])) if c]
                    if page >= (data.get("pagination") or {}).get("total_page", 1):
                        break
            except ProspeoError as exc:
                if exc.code in ("INVALID_FILTERS", "NO_RESULTS"):
                    continue
                raise
            if out:
                return out
        return []

    async def domains_for_names(self, names: list[str]) -> dict[str, Company]:
        """Resolve company names (from news/job posts) to companies with domains. Keyed by lower-case name."""
        names = [n for n in dict.fromkeys(n.strip() for n in names) if n][:100]
        if not names:
            return {}
        found: dict[str, Company] = {}
        try:
            for page in (1, 2):
                data = await self._post("/search-company", {
                    "page": page, "filters": {"company": {"names": {"include": names}}}})
                for x in data.get("results", []):
                    c = self._company(x)
                    if c:
                        found.setdefault(c.name.lower(), c)
                if page >= (data.get("pagination") or {}).get("total_page", 1):
                    break
        except ProspeoError:
            pass
        return found

    # ---- people ----------------------------------------------------------------------------------
    async def search_people(self, domains: list[str], titles: list[str], pages: int = 3,
                            seniority: list[str] | None = None) -> list[tuple[str, Contact]]:
        """People at these companies. Returns (company domain, contact) pairs, current employer checked."""
        if not domains:
            return []
        filters: dict[str, Any] = {"company": {"websites": {"include": domains[:500]}}}
        if titles:
            filters["person_job_title"] = {"include": titles[:100], "exclude": BAD_TITLE_WORDS,
                                           "match_mode": "CONTAINS"}
        if seniority:
            filters["person_seniority"] = {"include": seniority}
        async def page(n: int) -> dict | None:
            try:
                return await self._post("/search-person", {"page": n, "filters": filters})
            except ProspeoError as exc:
                if exc.code == "NO_RESULTS":
                    return None
                raise

        first = await page(1)
        if first is None:
            return []
        total = (first.get("pagination") or {}).get("total_page", 1)
        # Later pages together, not one after another: saves ~1.5s a page.
        rest = await asyncio.gather(*(page(n) for n in range(2, min(pages, total) + 1)))
        out: list[tuple[str, Contact]] = []
        wanted = set(domains)
        for data in [first, *rest]:
            for row in (data or {}).get("results", []):
                p, comp = row.get("person") or {}, row.get("company") or {}
                raw_dom = comp.get("domain") or comp.get("website") or ""
                dom = company_domain(raw_dom) or normalize_domain(raw_dom)
                if dom not in wanted or not p.get("full_name"):
                    continue
                em = p.get("email") or {}
                out.append((dom, Contact(
                    full_name=p["full_name"], first_name=p.get("first_name") or p["full_name"].split()[0],
                    title=p.get("current_job_title") or p.get("job_title") or "",
                    linkedin_url=p.get("linkedin_url") or "", person_id=str(p.get("person_id") or ""),
                    prospeo_verified=isinstance(em, dict) and em.get("status") == "VERIFIED",
                )))
        return out
