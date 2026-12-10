from pathlib import Path

import pytest

from app.contacts import clean_name, email_status, pick_best
from app.export import COLUMNS, write_csv
from app.llm import LLMError, parse_json
from app.meter import LimitReached, Meter
from app.models import ICP, Company, Contact, Lead, RunInput, Signal
from app.rank import merge_candidates, norm_name, order
from app.sources.hunter import headcount_buckets
from app.sources.jobs import items_to_companies
from app.webtext import best_site_email, emails_on_domain, html_to_text, normalize_domain

ICP_ = ICP(offer_summary="x", target_titles=["Head of Growth", "VP Marketing"], fallback_titles=["Marketing Manager"],
           own_domain="me.com", competitors=["rival.com"])


def test_parse_json_variants():
    assert parse_json('{"a": 1}') == {"a": 1}
    assert parse_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert parse_json('Sure! {"a": 3} hope that helps') == {"a": 3}
    with pytest.raises(LLMError):
        parse_json("no json here")


def test_runinput_needs_something():
    with pytest.raises(ValueError):
        RunInput()
    assert RunInput(offer_text="we sell x").offer_text == "we sell x"


def test_normalize_domain():
    assert normalize_domain("https://www.Acme.com/about") == "acme.com"
    assert normalize_domain("acme.io") == "acme.io"
    assert normalize_domain("") == ""


def test_html_to_text_skips_scripts():
    title, desc, text, links = html_to_text(
        '<html><head><title>Acme</title><meta name="description" content="We do X">'
        '<script>var a=1</script></head><body><h1>Hello</h1><p>World</p><a href="/pricing">P</a></body></html>')
    assert title == "Acme" and desc == "We do X"
    assert "Hello" in text and "var a" not in text
    assert links == ["/pricing"]


def test_site_emails_prefer_people():
    found = emails_on_domain("mail info@acme.com or jane.doe@acme.com, not bob@gmail.com", "acme.com")
    assert found == ["info@acme.com", "jane.doe@acme.com"]
    assert best_site_email(found) == "jane.doe@acme.com"
    assert best_site_email(["support@acme.com"]) == ""


def test_merge_dedupes_and_excludes():
    sig = Company(name="Beta Inc.", source="exa", signal=Signal(kind="funding", summary="Raised $5M", date="2026-12-01"))
    fit = [Company(name="Beta", domain="beta.com", industry="SaaS", headcount="51-100"),
           Company(name="Me", domain="me.com"), Company(name="Rival", domain="rival.com"),
           Company(name="Gamma", domain="www.gamma.com"), Company(name="Skip Co", domain="skip.com")]
    name_map = {"beta": Company(name="Beta", domain="beta.com", industry="SaaS")}
    out = merge_candidates([sig], fit, name_map, ICP_, ["Skip Co"])
    doms = {c.domain: c for c in out}
    assert set(doms) == {"beta.com", "gamma.com"}
    assert doms["beta.com"].signal is not None and doms["beta.com"].headcount == "51-100"


def test_norm_name():
    assert norm_name("Acme Technologies, Inc.") == norm_name("acme")


def test_order_signal_first_newest_first():
    a = Company(name="A", domain="a.com", fit_score=4)
    b = Company(name="B", domain="b.com", fit_score=4, signal=Signal(kind="x", summary="s", date="2026-12-01"))
    c = Company(name="C", domain="c.com", fit_score=4, signal=Signal(kind="x", summary="s", date="2026-12-08"))
    d = Company(name="D", domain="d.com", fit_score=2)
    assert [x.name for x in order([a, b, c, d], keep=10)] == ["C", "B", "A"]


def test_pick_best_tiers():
    comps = [Company(name="A", domain="a.com", headcount="501-1000"), Company(name="B", domain="b.com", headcount="11-20")]
    pairs = [
        ("a.com", Contact(full_name="Ceo A", title="CEO", person_id="1")),
        ("a.com", Contact(full_name="Mgr A", title="Marketing Manager", person_id="2")),
        ("a.com", Contact(full_name="VP A", title="VP Marketing", person_id="3")),
        ("b.com", Contact(full_name="Founder B", title="Co-Founder & CEO", person_id="4")),
        ("b.com", Contact(full_name="Eng B", title="Software Engineer", person_id="5")),
        ("z.com", Contact(full_name="Other", title="Head of Growth", person_id="6")),
    ]
    best = pick_best(pairs, comps, ICP_)
    assert best["a.com"].full_name == "VP A" and best["a.com"].tier == 1
    assert best["b.com"].full_name == "Founder B" and best["b.com"].tier == 3
    assert "z.com" not in best


def test_pick_best_skips_assistants_and_prefers_ceo_over_cto():
    icp = ICP_.model_copy(update={"target_titles": ["Creative Director", "VP Marketing"]})
    comps = [Company(name="C", domain="c.com", headcount="11-50"), Company(name="D", domain="d.com", headcount="11-50")]
    pairs = [
        ("c.com", Contact(full_name="Ea C", title="Executive Assistant to the Creative Director", person_id="1")),
        ("c.com", Contact(full_name="Pm C", title="Project Manager, Office of the President", person_id="2")),
        ("c.com", Contact(full_name="Ea2 C", title="EA to CEO BurdaInternational / Executive Office", person_id="5")),
        ("c.com", Contact(full_name="Evp C", title="CIO & Executive Vice President Of Operations", person_id="6")),
        ("c.com", Contact(full_name="Fo C", title="Founder\u2019s Office- D2C Growth", person_id="7")),
        ("d.com", Contact(full_name="Cto D", title="Co-Founder & CTO", person_id="3")),
        ("d.com", Contact(full_name="Ceo D", title="Founder & CEO", person_id="4")),
    ]
    best = pick_best(pairs, comps, icp)
    assert "c.com" not in best
    assert best["d.com"].full_name == "Ceo D"


def test_job_rows_from_different_providers():
    cos = items_to_companies([
        {"companyName": "Acme", "title": "Growth Marketer", "postedAt": "2026-12-05T10:00", "url": "https://li/job/1"},
        {"companyName": "Acme", "title": "dup"},
        {"company": {"name": "Beta", "domain": "beta.io"}, "job_title": "SDR", "date_posted": "2026-12-07"},
    ], "growth")
    assert [c.name for c in cos] == ["Acme", "Beta"]
    assert cos[0].signal.summary == "Hiring: Growth Marketer" and cos[0].signal.date == "2026-12-05"
    assert cos[1].domain == "beta.io" and cos[1].source == "jobs" and cos[1].signal.date == "2026-12-07"


def test_email_status_labels():
    assert email_status("valid", None, False) == "Verified"
    assert email_status("catch_all", None, False) == "Catch-all, unconfirmed"
    assert email_status("invalid", True, True) is None  # a dead address is dropped
    assert email_status("", True, False) == "Verified"
    assert email_status("", None, False) == "Found, not checked"


def test_clean_name_and_headcount_buckets():
    assert clean_name("Katie Berg \U0001F50E") == "Katie Berg"
    assert headcount_buckets(10, 200) == ["1-10", "11-50", "51-200"]
    assert headcount_buckets(None, None) == []


def test_csv_columns_and_formula_guard(tmp_path: Path):
    lead = Lead(company=Company(name="=cmd()", domain="a.com"), contact=Contact(full_name="Jo", email="jo@a.com"))
    p = write_csv(tmp_path / "x.csv", [lead])
    text = p.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].split(",") == COLUMNS
    assert "'=cmd()" in text


async def test_meter_daily_limit_zero_is_off(tmp_path: Path):
    m = Meter("r2", per_run=1, per_day=0, ledger_path=tmp_path / "ledger.jsonl")
    async with m.charge("treg", "x", 0.5) as c:
        c.actual = 0.5
    assert m.summary()["usd_total"] == pytest.approx(0.5)


async def test_meter_limits(tmp_path: Path):
    m = Meter("r1", per_run=0.05, per_day=10, ledger_path=tmp_path / "ledger.jsonl")
    async with m.charge("exa", "search", 0.03) as c:
        c.actual = 0.01
    async with m.charge("exa", "search", 0.03):
        pass  # unknown cost -> hold is recorded (estimated)
    assert m.summary()["usd_total"] == pytest.approx(0.04)
    with pytest.raises(LimitReached):
        async with m.charge("exa", "search", 0.03):
            pass
    assert (tmp_path / "ledger.jsonl").read_text().count("\n") == 2


def test_company_domain_drops_subdomains_and_platforms():
    from app.webtext import company_domain
    assert company_domain("https://blog.acme.com/x") == "acme.com"
    assert company_domain("shop.acme.co.uk") == "acme.co.uk"
    assert company_domain("apps.apple.com") == ""
    assert company_domain("acme.vercel.app") == ""
    assert company_domain("") == ""


async def test_llm_retries_with_reasoning_when_the_model_requires_it(tmp_path: Path):
    import httpx
    import respx
    from app.config import Settings
    from app.llm import LLM

    settings = Settings(llm_base_url="https://llm.test/v1", data_dir=tmp_path)
    meter = Meter("r", 2.0, 0.0, tmp_path / "ledger.jsonl")
    bodies: list[dict] = []

    def reply(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.content)
        bodies.append(body)
        if "reasoning" in body:
            return httpx.Response(400, json={"error": {"message": "Reasoning is mandatory for this endpoint"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}],
                                         "usage": {"cost": 0.001, "total_tokens": 10}})

    with respx.mock:
        respx.post("https://llm.test/v1/chat/completions").mock(side_effect=reply)
        async with httpx.AsyncClient() as client:
            text = await LLM(settings, "k", client, meter)._chat("m", [], 10, 5, 0.05, reasoning={"enabled": False})
    assert text == '{"ok": true}'
    assert [("reasoning" in b) for b in bodies] == [True, False]
    assert meter.summary()["usd_total"] == pytest.approx(0.001)  # the refused call cost nothing
