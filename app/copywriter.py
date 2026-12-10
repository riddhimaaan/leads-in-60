"""Stage 5: first line, email, LinkedIn DM and follow-up for each lead (writer model)."""
from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field

from .llm import LLM
from .models import ICP, Copy, Lead


class _OneCopy(Copy):
    id: int


class _Copies(BaseModel):
    leads: list[_OneCopy] = Field(default_factory=list)


SYSTEM = """You write cold outreach for a seller, one set per lead. Reply with JSON:
{"leads": [{"id", "first_line", "email_subject", "email_body", "linkedin_dm", "follow_up"}]}

Rules:
- first_line: one sentence to the contact about THEIR company's specific event (if an EVENT is given) or
  specific fit fact. It must only use facts given for that lead. Never invent numbers, names, or praise.
- email_subject: 2-5 words, lower case, no clickbait.
- email_body: under 90 words. Starts with the first_line, then one line linking the event to the problem the
  seller solves, one line on what the seller does, then a low-friction question (no meeting links).
  Greet with the contact's first name if given, else "Hi there". Sign off with "[Your name]".
- linkedin_dm: under 300 characters, casual, no pitch dump, ends with a question.
- follow_up: under 50 words, adds one new angle, polite.
- Plain words. Never use: "hope this finds you well", "I came across", "synergy", "game-changer",
  "revolutionize", "leverage", "unlock", "excited", exclamation marks, emojis."""


def _lead_block(i: int, lead: Lead) -> str:
    c, ct = lead.company, lead.contact
    lines = [f"[{i}] Company: {c.name} ({c.domain}) | {c.industry or '?'} | {c.headcount or '?'} staff"]
    if c.signal:
        lines.append(f"EVENT ({c.signal.date}): {c.signal.summary}")
    if c.fit_reason:
        lines.append(f"Fit: {c.fit_reason}")
    if ct and ct.full_name:
        lines.append(f"Contact: {ct.first_name or ct.full_name.split()[0]}, {ct.title}")
    return "\n".join(lines)


async def write_copy(llm: LLM, icp: ICP, leads: list[Lead], timeout: float = 25, batch: int = 3) -> str | None:
    """Fills lead.copy_ in place; batches run in parallel. Batches that fail leave copy empty.
    Returns the first batch error, if any, so the run can say why copy is missing."""
    head = (f"Seller offer: {icp.offer_summary}\nProblem it solves: {icp.pain_solved}\n"
            f"Buyer: {icp.buyer_description}")
    idx = list(enumerate(leads))
    chunks = [idx[k:k + batch] for k in range(0, len(idx), batch)]
    outs = await asyncio.gather(*(llm.json(
        _Copies, SYSTEM, head + "\n\nLeads:\n\n" + "\n\n".join(_lead_block(i, l) for i, l in ch),
        writer=True, max_tokens=3000, timeout=timeout) for ch in chunks), return_exceptions=True)
    first_err: str | None = None
    for out in outs:
        if isinstance(out, BaseException):
            first_err = first_err or (str(out) or type(out).__name__)
            continue
        for item in out.leads:
            if 0 <= item.id < len(leads):
                leads[item.id].copy_ = Copy(**item.model_dump(exclude={"id"}))
    return first_err
