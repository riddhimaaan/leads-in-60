"""Data shapes shared by every stage."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class RunInput(BaseModel):
    website: str | None = None
    offer_text: str | None = None
    target_titles: list[str] = Field(default_factory=list)
    geo: str | None = None
    exclude: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _need_something(self) -> "RunInput":
        if not (self.website or "").strip() and not (self.offer_text or "").strip():
            raise ValueError("Give a website or describe what you sell.")
        return self


class ICP(BaseModel):
    """What the user sells and who should buy it now. Produced by the fast model."""

    offer_summary: str
    pain_solved: str = ""
    buyer_description: str = ""
    buyer_industries: list[str] = Field(default_factory=list)
    headcount_min: int | None = None
    headcount_max: int | None = None
    geos: list[str] = Field(default_factory=list)
    target_titles: list[str] = Field(default_factory=list)
    fallback_titles: list[str] = Field(default_factory=list)
    trigger_types: list[str] = Field(default_factory=list)
    exa_queries: list[str] = Field(default_factory=list)
    job_keywords: list[str] = Field(default_factory=list)
    company_keywords: list[str] = Field(default_factory=list)
    competitors: list[str] = Field(default_factory=list)
    own_domain: str | None = None


class Signal(BaseModel):
    kind: str  # e.g. "funding", "hiring", "launch", "new leader", "expansion"
    summary: str
    date: str = ""  # ISO date when known
    url: str = ""


class Company(BaseModel):
    name: str
    domain: str = ""
    industry: str = ""
    headcount: str = ""
    location: str = ""
    linkedin_url: str = ""
    source: Literal["exa", "jobs", "prospeo", "hunter"] = "prospeo"
    signal: Signal | None = None
    fit_score: int = 0
    fit_reason: str = ""


class Contact(BaseModel):
    full_name: str
    first_name: str = ""
    title: str = ""
    linkedin_url: str = ""
    person_id: str = ""
    email: str = ""
    # "Verified" | "Catch-all, unconfirmed" | "Found, not checked" | "Found on website" |
    # "Company inbox (website)" (a site address that is not this person's) | ""
    email_status: str = ""
    prospeo_verified: bool = False  # Prospeo's search row says it holds an SMTP-verified address
    tier: int = 9


class Copy(BaseModel):
    first_line: str = ""
    email_subject: str = ""
    email_body: str = ""
    linkedin_dm: str = ""
    follow_up: str = ""


class Lead(BaseModel):
    company: Company
    contact: Contact | None = None
    copy_: Copy | None = Field(default=None, alias="copy")
    notes: list[str] = Field(default_factory=list)

    model_config = {"populate_by_name": True}

    @property
    def lead_type(self) -> str:
        return "Signal" if self.company.signal else "Fit"
