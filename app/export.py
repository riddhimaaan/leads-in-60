"""Stage 6: the CSV deliverable."""
from __future__ import annotations

import csv
from pathlib import Path

from .models import Lead

COLUMNS = ["#", "Lead type", "Company", "Domain", "Why now", "Signal date", "Proof URL", "Fit reason",
           "Contact name", "Title", "Email", "Email status", "LinkedIn URL", "First line", "Email subject",
           "Email body", "LinkedIn DM", "Follow-up", "Industry", "Headcount", "Location", "Notes"]


def to_rows(leads: list[Lead]) -> list[dict[str, str]]:
    rows = []
    for n, lead in enumerate(leads, 1):
        c, ct, cp = lead.company, lead.contact, lead.copy_
        rows.append({
            "#": str(n),
            "Lead type": lead.lead_type,
            "Company": c.name,
            "Domain": c.domain,
            "Why now": c.signal.summary if c.signal else "",
            "Signal date": c.signal.date if c.signal else "",
            "Proof URL": c.signal.url if c.signal else "",
            "Fit reason": c.fit_reason,
            "Contact name": ct.full_name if ct else "",
            "Title": ct.title if ct else "",
            "Email": ct.email if ct else "",
            "Email status": ct.email_status if ct else "",
            "LinkedIn URL": ct.linkedin_url if ct else "",
            "First line": cp.first_line if cp else "",
            "Email subject": cp.email_subject if cp else "",
            "Email body": cp.email_body if cp else "",
            "LinkedIn DM": cp.linkedin_dm if cp else "",
            "Follow-up": cp.follow_up if cp else "",
            "Industry": c.industry,
            "Headcount": c.headcount,
            "Location": c.location,
            "Notes": "; ".join(lead.notes),
        })
    return rows


def _safe(v: str) -> str:
    # Stop spreadsheet formula injection from scraped text.
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def write_csv(path: Path, leads: list[Lead]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for row in to_rows(leads):
            w.writerow({k: _safe(v) for k, v in row.items()})
    return path
