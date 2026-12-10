"""Stage 1: read the user's website (or offer text) and produce the ICP."""
from __future__ import annotations

from datetime import date

import httpx

from .llm import LLM
from .models import ICP, RunInput
from .webtext import normalize_domain, read_site

SYSTEM = """You are a B2B go-to-market strategist. From a company's website text (or offer description),
work out who should buy it and what event makes a company need it NOW. Reply with one JSON object only.

Fields:
- offer_summary: one plain sentence, what they sell.
- pain_solved: one sentence.
- buyer_description: one sentence describing the buying company.
- buyer_industries: 2-5 LinkedIn-style industry names (e.g. "Software Development", "Marketing Services").
- headcount_min, headcount_max: integers for the buyer's employee count, or null.
- geos: countries to target (full English names). Use the user's geo if given, else infer, else [].
- target_titles: 6-12 job titles of the person who buys this, most likely first. Use the user's titles if given.
  Include the common ways the same role is written, because titles are matched as text
  (e.g. "VP Sales", "VP of Sales", "Vice President of Sales", "Head of Sales").
- fallback_titles: 3-5 other titles that could approve the purchase (e.g. founder at small companies).
- trigger_types: 3-5 dated events that mean a company needs this now (funding round, hiring for a role this
  replaces or supports, product launch, new leader in the buying role, expansion, rebrand...).
- exa_queries: 4-6 web/news search queries that find SPECIFIC companies having those trigger events recently.
  Write them like news headlines, e.g. "B2B SaaS startup raises Series A to expand sales team".
  Never include a year or date; never name the seller.
- job_keywords: 1-3 job titles a company would post when it has the need (for job-board search).
- company_keywords: 3-8 short keywords (3+ characters) describing buyer companies' business, for a company database search.
- competitors: domains of the seller's direct competitors you are confident about, else [].
- own_domain: the seller's domain if known, else null.
Be concrete. No marketing words."""


async def build_icp(llm: LLM, client: httpx.AsyncClient, inp: RunInput, timeout: float = 25) -> tuple[ICP, str]:
    """Returns the ICP and a short note about what was read."""
    site_text = ""
    note = ""
    if inp.website:
        site_text = await read_site(client, inp.website)
        note = "Read the website." if site_text else "Could not read the website; used the text given."
    if not site_text and not (inp.offer_text or "").strip():
        raise ValueError("The website could not be read. Paste a short description of what you sell instead.")

    parts = [f"Today: {date.today().isoformat()}"]
    if inp.website:
        parts.append(f"Seller website: {inp.website}")
    if inp.offer_text:
        parts.append(f"What the user says they sell / who they want:\n{inp.offer_text.strip()[:3000]}")
    if inp.target_titles:
        parts.append(f"User's target titles (use these): {', '.join(inp.target_titles)}")
    if inp.geo:
        parts.append(f"User's target geography: {inp.geo}")
    if site_text:
        parts.append(f"Website text:\n{site_text}")

    icp = await llm.json(ICP, SYSTEM, "\n\n".join(parts), max_tokens=1500, timeout=timeout)

    # The user's explicit choices always win over the model's guesses.
    if inp.target_titles:
        icp.target_titles = list(dict.fromkeys(inp.target_titles + icp.target_titles))[:14]
    if inp.geo:
        icp.geos = [inp.geo]
    if inp.website:
        icp.own_domain = normalize_domain(inp.website)
    icp.company_keywords = [k for k in icp.company_keywords if 3 <= len(k) <= 100][:20]
    icp.exa_queries = icp.exa_queries[:6]
    icp.job_keywords = icp.job_keywords[:3]
    return icp, note
