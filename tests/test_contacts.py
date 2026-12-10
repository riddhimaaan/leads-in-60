"""Contacts stage: ranked people per company, trying the next person when an address is dead, and
labeling website emails honestly."""
from dataclasses import replace
import json

import httpx
import respx

from app.config import Settings
from app.contacts import (SITE_INBOX, _apply_site_emails, _email_chain, email_matches_name, rank_people)
from app.meter import Meter
from app.models import ICP, Company, Contact
from app.treg import Treg

ICP_ = ICP(offer_summary="x", buyer_description="y", target_titles=["Head of Social", "Social Media Manager"],
           fallback_titles=["Founder", "CEO"])


def test_rank_people_orders_by_tier_and_lists_each_person_once():
    comps = [Company(name="A", domain="a.com", headcount="11-50")]
    ceo = Contact(full_name="Ceo A", title="CEO", person_id="1")
    smm = Contact(full_name="Smm A", title="Social Media Manager", person_id="2")
    head = Contact(full_name="Head A", title="Head of Social", person_id="3")
    ranked = rank_people([("a.com", ceo), ("a.com", smm), ("a.com", head), ("a.com", smm)], comps, ICP_)
    assert [c.full_name for c in ranked["a.com"]] == ["Head A", "Smm A", "Ceo A"]


@respx.mock
async def test_email_chain_moves_to_the_next_person_when_the_address_is_dead(tmp_path):
    def reply(request: httpx.Request) -> httpx.Response:
        name = json.loads(request.content)["full_name"]
        verdict = "invalid" if name == "Gone Person" else "valid"
        email = name.lower().replace(" ", ".") + "@a.com"
        return httpx.Response(200, json={"output": {"email": email},
                                         "_treg": {"domain_match": True, "verification": {"verdict": verdict}}},
                              headers={"X-Treg-Cost-Micro": "4000", "X-Treg-Served-By": "x"})

    route = respx.post("https://treg.test/call/treg.people.email.find").mock(side_effect=reply)
    settings = replace(Settings(), data_dir=tmp_path, treg_base_url="https://treg.test")
    people = [Contact(full_name="Gone Person", title="Head of Social"),
              Contact(full_name="Still Here", title="Social Media Manager"),
              Contact(full_name="Never Asked", title="CEO")]
    chosen: dict = {}
    async with httpx.AsyncClient() as client:
        treg = Treg(settings, "t", client, Meter("r", 2.0, 0.0, tmp_path / "ledger.jsonl"))
        await _email_chain(treg, "a.com", people, chosen)
    assert chosen["a.com"].full_name == "Still Here" and chosen["a.com"].email == "still.here@a.com"
    assert chosen["a.com"].email_status == "Verified"
    assert route.call_count == 2  # stops at the first usable address


def test_site_emails_are_only_called_personal_when_they_match_the_name():
    assert email_matches_name("jane.doe@a.com", "Jane Doe")
    assert email_matches_name("jdoe@a.com", "Jane Doe")
    assert not email_matches_name("hello@a.com", "Jane Doe")
    comps = [Company(name=n, domain=f"{n}.com") for n in ("a", "b", "c", "d")]
    chosen = {"a.com": Contact(full_name="Jane Doe"), "b.com": Contact(full_name="Sam Roe"),
              "d.com": Contact(full_name="Kim Lee", email="kim@d.com", email_status="Verified")}
    _apply_site_emails(comps, chosen, {"a.com": "jane@a.com", "b.com": "hello@b.com", "c.com": "info@c.com",
                                       "d.com": "hello@d.com"})
    assert chosen["a.com"].email_status == "Found on website"
    assert chosen["b.com"].email == "hello@b.com" and chosen["b.com"].email_status == SITE_INBOX
    assert chosen["c.com"].full_name == "" and chosen["c.com"].email_status == SITE_INBOX
    assert chosen["d.com"].email == "kim@d.com"  # a found personal address is never replaced
