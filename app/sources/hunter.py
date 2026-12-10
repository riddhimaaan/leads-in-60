"""Fit lane, second source: Hunter Discover through Treg. Free, but rows carry only name and domain.

Hunter turns a plain-language query into its own filters; headcount buckets are passed as a filter.
"""
from __future__ import annotations

from ..models import ICP, Company
from ..treg import Treg
from ..webtext import normalize_domain

ENDPOINT = "hunter.x.discover-companies"
HOLD = 0.02  # free today; $0.01 when Treg serves it through its overflow relay
_BUCKETS = [(1, 10), (11, 50), (51, 200), (201, 500), (501, 1000), (1001, 5000), (5001, 10000), (10001, 10**9)]


def headcount_buckets(lo: int | None, hi: int | None) -> list[str]:
    if not lo and not hi:
        return []
    lo, hi = lo or 1, hi or 10**9
    out = []
    for a, b in _BUCKETS:
        if a <= hi and b >= lo:
            out.append("10001+" if a == 10001 else f"{a}-{b}")
    return out


def discover_body(icp: ICP, limit: int = 50) -> dict:
    where = f" in {', '.join(icp.geos)}" if icp.geos else ""
    body: dict = {"query": f"{icp.buyer_description or icp.offer_summary}{where}"[:400], "limit": limit}
    buckets = headcount_buckets(icp.headcount_min, icp.headcount_max)
    if buckets:
        body["headcount"] = buckets
    return body


async def discover_companies(treg: Treg, icp: ICP) -> list[Company]:
    if not treg.enabled:
        return []
    res = await treg.call(ENDPOINT, discover_body(icp), max_cost=HOLD, timeout=12)
    rows = res.body.get("data") if res.ok and isinstance(res.body, dict) else None
    out = []
    for r in rows if isinstance(rows, list) else []:
        dom = normalize_domain(str(r.get("domain") or ""))
        if dom and r.get("organization"):
            out.append(Company(name=str(r["organization"]), domain=dom, source="hunter"))
    return out
