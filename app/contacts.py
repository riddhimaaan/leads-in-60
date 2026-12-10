"""Stage 4: pick the right person per company and get an email.

Tier rule (same idea as hiring-leads/BRIEF.md):
  1 = the ICP's target titles (earlier in the list = better)
  2 = the ICP's fallback approver titles
  3 = founder / CEO / owner, only at small companies or when nobody else exists

People: Prospeo person search by title and by seniority (one call each for every company, at once),
then Treg's routed people search with strict filters for companies Prospeo had nobody at.
Emails: Treg's routed finder, checked in the same call, for up to 3 people per company in rank order
(a dead address usually means the person left). A free scan of each company's own pages runs alongside.

Everything is written into the `chosen` dict the caller passes in, as it is found, so a stage
deadline keeps whatever was finished instead of throwing it all away.
"""
from __future__ import annotations

import asyncio
import re

import httpx

from .meter import LimitReached
from .models import ICP, Company, Contact
from .sources.prospeo import Prospeo, ProspeoError
from .treg import Treg, TregError
from .webtext import find_site_email, normalize_domain

LEADER_WORDS = ("founder", "ceo", "chief executive", "owner", "president", "managing director")
PEOPLE_ENDPOINT = "treg.people.search"
EMAIL_ENDPOINT = "treg.people.email.find"
HOLD_PEOPLE = 0.03
HOLD_EMAIL = 0.012  # keeps the finder on the cheap providers; the check is about $0.00075 of it
MAX_EMAIL_TRIES = 3  # people tried per company when the best one's address is missing or dead
SITE_INBOX = "Company inbox (website)"

_VALID = {"valid", "deliverable", "ok", "verified", "safe"}
_INVALID = {"invalid", "undeliverable", "dead", "bounce", "disposable"}
_CATCH_ALL = {"catch_all", "catch-all", "accept_all", "accept-all", "risky"}


# Titles that name someone else's role ("Executive Assistant to the Creative Director", "Project Manager,
# Office of the President") would otherwise match the role they mention.
_NOT_THE_ROLE = re.compile(
    r"\b(assistant|intern|internship|student|office of|founder\W?s office|ea|pa"
    r"|to\s+(the\s+)?(ceo|cmo|coo|cfo|founder|president|chair\w*|md|managing director|director|vp|head))\b", re.I)
# Leader words; "president" only on its own, not "Vice President of Operations".
_LEADER = re.compile(r"\b(founder|ceo|chief executive|owner|managing director)\b|(?<!vice )\bpresident\b", re.I)
_TECH_ROLE = re.compile(r"\b(cto|chief technology|chief technical|engineering|technical)\b", re.I)


def _title_rank(title: str, titles: list[str]) -> int | None:
    t = title.lower()
    for i, want in enumerate(titles):
        if want.lower() in t:
            return i
    return None


def tier_of(contact: Contact, icp: ICP) -> tuple[int, int]:
    title = contact.title
    odd = _NOT_THE_ROLE.search(title)
    if odd:  # allowed only when the buyer's own wanted titles use that word ("Marketing Assistant")
        word = re.compile(rf"\b{re.escape(odd.group(0))}\b", re.I)
        if not any(word.search(t) for t in icp.target_titles + icp.fallback_titles):
            return 9, 0
    # A technical leader ("Co-Founder & CTO") ranks after a CEO or founder unless the buyer is technical.
    tech = 50 if _TECH_ROLE.search(title) and not any(_TECH_ROLE.search(t) for t in icp.target_titles) else 0
    r = _title_rank(title, icp.target_titles)
    if r is not None:
        return 1, r + tech
    r = _title_rank(title, icp.fallback_titles)
    if r is not None:
        return 2, r + tech
    if _LEADER.search(title):
        return 3, tech
    return 9, 0


def _small(company: Company) -> bool:
    hc = company.headcount.replace("+", "").split("-")[-1].strip()
    return hc.isdigit() and int(hc) <= 100


def rank_people(pairs: list[tuple[str, Contact]], companies: list[Company], icp: ICP) -> dict[str, list[Contact]]:
    """Usable people per company, best first, in the companies' order. Same person listed once."""
    by_domain = {c.domain: c for c in companies}
    scored: dict[str, list[tuple[tuple[int, int, int], Contact]]] = {}
    seen: set[tuple[str, str]] = set()
    for dom, ct in pairs:
        comp = by_domain.get(dom)
        ident = (dom, ct.person_id or ct.full_name.lower())
        if comp is None or ident in seen:
            continue
        seen.add(ident)
        tier, rank = tier_of(ct, icp)
        if tier == 9:
            continue
        if tier == 3 and not _small(comp) and comp.headcount:
            tier = 4  # at bigger companies the CEO is a last resort
        ct.tier = tier
        scored.setdefault(dom, []).append(((tier, rank, 0 if ct.person_id else 1), ct))
    return {c.domain: [ct for _, ct in sorted(scored[c.domain], key=lambda x: x[0])]
            for c in companies if c.domain in scored}


def pick_best(pairs: list[tuple[str, Contact]], companies: list[Company], icp: ICP) -> dict[str, Contact]:
    return {d: people[0] for d, people in rank_people(pairs, companies, icp).items()}


def email_matches_name(email: str, full_name: str) -> bool:
    """Is this address plausibly the person's own (jane@, jane.doe@, jdoe@, doe@)?"""
    local = re.sub(r"[^a-z]", "", email.split("@")[0].lower())
    parts = [re.sub(r"[^a-z]", "", p) for p in full_name.lower().split()]
    parts = [p for p in parts if p]
    if not local or not parts:
        return False
    first, last = parts[0], parts[-1]
    return (len(first) >= 3 and first in local) or (len(parts) > 1 and len(last) >= 3 and last in local) \
        or (len(parts) > 1 and local == first[0] + last)


def clean_name(name: str) -> str:
    """Drop emoji and decorations people put in profile names ('Katie Berg 🔎')."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.'\-]", "", name, flags=re.UNICODE)).strip()


def email_status(verdict: str, provider_verified: object, prospeo_verified: bool) -> str | None:
    """Label for a found email. None means the check called it dead: do not use it."""
    v = (verdict or "").strip().lower()
    if v in _INVALID:
        return None
    if v in _VALID:
        return "Verified"
    if v in _CATCH_ALL:
        return "Catch-all, unconfirmed" + (" (Prospeo holds a verified address)" if prospeo_verified else "")
    return "Verified" if provider_verified is True else "Found, not checked"


async def routed_people(treg: Treg, domain: str, titles: list[str]) -> list[tuple[str, Contact]]:
    """Treg's routed people search for one company. Strict filters: rows must be at this company.
    All titles are searched at once; rows come back in title order."""
    async def one(title: str) -> list[tuple[str, Contact]]:
        res = await treg.call(PEOPLE_ENDPOINT, {"company_domain": domain, "title": title, "limit": 5},
                              max_cost=HOLD_PEOPLE, timeout=12, headers={"X-Treg-Route-Strict-Filters": "1"})
        rows = res.output.get("people") if res.ok else None
        out = []
        for p in rows if isinstance(rows, list) else []:
            name = clean_name(str(p.get("name") or ""))
            row_dom = normalize_domain(str(p.get("company_domain") or ""))
            if not name or (row_dom and row_dom != domain):
                continue
            out.append((domain, Contact(full_name=name, first_name=name.split()[0], title=str(p.get("title") or ""),
                                        linkedin_url=str(p.get("profile_url") or ""))))
        return out

    found = await asyncio.gather(*(one(t) for t in titles), return_exceptions=True)
    return [p for f in found if isinstance(f, list) for p in f]


async def find_email(treg: Treg, domain: str, ct: Contact) -> None:
    """Fills ct.email / ct.email_status in place when an on-domain address passes the check."""
    body = {"domain": domain, "full_name": ct.full_name}
    if ct.linkedin_url.startswith("http"):
        body["linkedin_url"] = ct.linkedin_url
    res = await treg.call(EMAIL_ENDPOINT, body, max_cost=HOLD_EMAIL, timeout=20,
                          headers={"X-Treg-Route-Verify": "true"})
    email = str(res.output.get("email") or "").strip().lower() if res.ok else ""
    if not email or "@" not in email:
        return
    meta = res.meta
    on_domain = email.endswith("@" + domain) or email.endswith("." + domain)
    if meta.get("domain_match") is False or not on_domain:
        return  # usually a former employer's address
    status = email_status(str((meta.get("verification") or {}).get("verdict") or ""),
                          res.output.get("verified"), ct.prospeo_verified)
    if status:
        ct.email, ct.email_status = email, status


async def _email_chain(treg: Treg, domain: str, people: list[Contact], chosen: dict[str, Contact]) -> None:
    """Try the best people in order until one has a usable email. The best person stays the named
    contact if none does (or the deadline comes first)."""
    chosen.setdefault(domain, people[0])
    for ct in people[:MAX_EMAIL_TRIES]:
        try:
            await find_email(treg, domain, ct)
        except (TregError, LimitReached):
            return  # bad token, empty balance or spend cap: more tries would fail the same way
        except Exception:  # noqa: BLE001 - one provider hiccup should not end the chain
            continue
        if ct.email:
            chosen[domain] = ct
            return


async def _search(prospeo: Prospeo, domains: list[str], titles: list[str], pages: int,
                  seniority: list[str] | None = None, fallback_titles: list[str] | None = None
                  ) -> list[tuple[str, Contact]]:
    try:
        return await prospeo.search_people(domains, titles, pages=pages, seniority=seniority)
    except ProspeoError:
        if fallback_titles:  # seniority filter rejected: search the leader titles instead
            return await _search(prospeo, domains, fallback_titles, pages)
        return []  # e.g. a filter Prospeo rejects: Treg's people search still covers these companies


async def find_contacts(prospeo: Prospeo, treg: Treg, client: httpx.AsyncClient, icp: ICP,
                        companies: list[Company], chosen: dict[str, Contact]) -> None:
    """Everything starts at once: Prospeo by title, Prospeo leaders, and a free scan of each company's
    own pages. Then one email chain per company, best companies first, and Treg's people search for
    companies Prospeo had nobody at."""
    domains = [c.domain for c in companies]
    site_found: dict[str, str] = {}

    async def scan(d: str) -> None:
        try:
            if e := await find_site_email(client, d):
                site_found[d] = e
        except Exception:  # noqa: BLE001 - a site that will not load just has no email
            pass

    site_task = asyncio.ensure_future(asyncio.gather(*(scan(d) for d in domains)))
    try:
        if treg.enabled and domains:
            titles = list(dict.fromkeys(icp.target_titles + icp.fallback_titles))
            by_title, leaders = await asyncio.gather(
                _search(prospeo, domains, titles, pages=3),
                _search(prospeo, domains, [], pages=3, seniority=["Founder/Owner", "C-Suite"],
                        fallback_titles=list(LEADER_WORDS)))
            ranked = rank_people(by_title + leaders, companies, icp)

            async def via_treg(comp: Company) -> None:
                # Two buyer titles plus the CEO, who is the fallback at a small company.
                titles = list(dict.fromkeys(icp.target_titles[:2] + ["CEO"]))
                people = rank_people(await routed_people(treg, comp.domain, titles), [comp], icp)
                if comp.domain in people:
                    await _email_chain(treg, comp.domain, people[comp.domain], chosen)

            await asyncio.gather(*(
                _email_chain(treg, c.domain, ranked[c.domain], chosen) if c.domain in ranked else via_treg(c)
                for c in companies), return_exceptions=True)
        await site_task
    finally:
        site_task.cancel()  # on a deadline: stop scanning, but keep what was found
        _apply_site_emails(companies, chosen, site_found)


def _apply_site_emails(companies: list[Company], chosen: dict[str, Contact], site_found: dict[str, str]) -> None:
    """Free fallback for companies still without an email. An address is only called the contact's own
    when it matches their name; anything else is labeled as the company's inbox."""
    for c in companies:
        e = site_found.get(c.domain)
        ct = chosen.get(c.domain)
        if not e or (ct and ct.email):
            continue
        if ct is None:
            chosen[c.domain] = Contact(full_name="", email=e, email_status=SITE_INBOX, tier=5)
        else:
            ct.email = e
            ct.email_status = "Found on website" if email_matches_name(e, ct.full_name) else SITE_INBOX
