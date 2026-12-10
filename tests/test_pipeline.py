"""End-to-end run with every outside call mocked (LLM, Treg and the sources behind it, websites)."""
import csv
import json
from dataclasses import replace

import httpx
import respx

from app.config import Keys, Settings
from app.models import RunInput
from app.pipeline import Run, run_pipeline

ICP_REPLY = {
    "offer_summary": "Outbound email systems for B2B SaaS", "pain_solved": "Not enough pipeline",
    "buyer_description": "B2B SaaS companies with 10-200 staff", "buyer_industries": ["Software Development"],
    "headcount_min": 10, "headcount_max": 200, "geos": ["United States"],
    "target_titles": ["Head of Growth", "VP Sales"], "fallback_titles": ["Founder"],
    "trigger_types": ["funding", "hiring SDRs"], "exa_queries": ["SaaS startup raises seed", "SaaS hires first SDR"],
    "job_keywords": ["SDR"], "company_keywords": ["saas", "b2b software"], "competitors": [], "own_domain": None,
}
N_FIT = 50


def fit_company(i: int) -> dict:
    return {"company": {"name": f"Fit{i}", "domain": f"fit{i}.com", "industry": "Software", "employee_range": "51-100",
                        "location": {"city": "Austin", "country": "United States"}}}


def llm_reply(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    system = body["messages"][0]["content"]
    user = body["messages"][1]["content"]
    if "go-to-market strategist" in system:
        out = ICP_REPLY
    elif "news search results" in system:
        out = {"companies": [
            {"i": 0, "company_name": "SignalCo", "domain": "signalco.com", "event_kind": "funding",
             "event_summary": "Raised $4M seed", "date": "2026-12-05"},
            {"i": 1, "company_name": "NoDomain Labs", "domain": None, "event_kind": "hiring",
             "event_summary": "Hiring first SDR", "date": "2026-12-06"}]}
    elif "qualify companies" in system:
        ids = [int(l.split(".")[0]) for l in user.split("Companies:\n")[1].splitlines() if l and l[0].isdigit()]
        out = {"verdicts": [{"id": i, "fit_score": 4, "fit_reason": "B2B SaaS in range", "signal_relevant": True}
                            for i in ids]}
    elif "cold outreach" in system:
        ids = [int(l[1:l.index("]")]) for l in user.splitlines() if l.startswith("[")]
        out = {"leads": [{"id": i, "first_line": f"Saw the news {i}", "email_subject": "quick question",
                          "email_body": "Hi", "linkedin_dm": "Hey", "follow_up": "Bump"} for i in ids]}
    else:
        raise AssertionError("unexpected prompt")
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(out)}}],
                                     "usage": {"total_tokens": 100, "cost": 0.001}})


def prospeo_company(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    f = body["filters"]
    if "company" in f and "names" in f["company"]:
        return httpx.Response(200, json={"error": False, "results": [
            {"company": {"name": "NoDomain Labs", "domain": "nodomain.io"}}], "pagination": {"total_page": 1}})
    page = body["page"]
    rows = [fit_company(i) for i in range((page - 1) * 25, page * 25)]
    return httpx.Response(200, json={"error": False, "results": rows, "pagination": {"total_page": 2}})


def prospeo_person(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    if body["page"] > 1:
        return httpx.Response(400, json={"error": True, "error_code": "NO_RESULTS"})
    doms = body["filters"]["company"]["websites"]["include"]
    rows = [{"person": {"person_id": f"p-{d}", "full_name": f"Pat {d}", "current_job_title": "Head of Growth",
                        "linkedin_url": f"https://linkedin.com/in/{d}"}, "company": {"domain": d}} for d in doms]
    return httpx.Response(200, json={"error": False, "results": rows, "pagination": {"total_page": 1}})


def treg_reply(body, cost_micro: int = 1000, status: int = 200, served_by: str = "x") -> httpx.Response:
    return httpx.Response(status, json=body, headers={"X-Treg-Cost-Micro": str(cost_micro), "X-Treg-Served-By": served_by})


NEWS = {"results": [{"title": "SignalCo raises $4M", "url": "https://news.site/a", "publishedDate": "2026-12-05",
                     "highlights": ["SignalCo raised a $4M seed"]},
                    {"title": "NoDomain Labs hiring", "url": "https://news.site/b", "publishedDate": "2026-12-06",
                     "highlights": ["NoDomain Labs is hiring its first SDR"]}]}


def treg(request: httpx.Request) -> httpx.Response:
    """One mock for every Treg endpoint the app calls, keyed by endpoint id."""
    assert request.headers["X-Treg-Token"] == "t" and request.headers["X-Treg-Route-Max-Cost"]
    endpoint = request.url.path.rsplit("/", 1)[-1]
    body = json.loads(request.content)
    if endpoint == "exa.web.search.news":
        assert body["category"] == "news"
        return treg_reply(NEWS, 7000)
    if endpoint == "treg.companies.jobs.search":
        return treg_reply({"output": {"jobs": []}, "_treg": {}}, 0)
    if endpoint == "hunter.x.discover-companies":
        return treg_reply({"data": [{"domain": "fit0.com", "organization": "Fit0"},
                                    {"domain": "hunterco.com", "organization": "HunterCo"}]}, 0)
    if endpoint == "prospeo.companies.search":
        r = prospeo_company(request)
        return treg_reply(r.json(), 24500 if r.status_code == 200 else 0, r.status_code)
    if endpoint == "prospeo.people.search":
        r = prospeo_person(request)
        return treg_reply(r.json(), 24500 if r.status_code == 200 else 0, r.status_code)
    if endpoint == "treg.people.search":
        return treg_reply({"output": {"people": []}, "_treg": {}}, 0)
    if endpoint == "treg.people.email.find":
        assert request.headers["X-Treg-Route-Verify"] == "true"
        email = f"pat@{body['domain']}"
        return treg_reply({"output": {"email": email}, "_treg": {"domain_match": True,
                           "verification": {"verdict": "valid", "checked": True}}}, 1750)
    raise AssertionError(f"unexpected Treg endpoint {endpoint}")


SETTINGS = dict(llm_base_url="https://llm.test/v1", treg_base_url="https://treg.test")


@respx.mock
async def test_full_run(tmp_path):
    respx.get("https://seller.com").mock(return_value=httpx.Response(
        200, html="<title>Seller</title><p>We build outbound email systems.</p>"))
    respx.post("https://llm.test/v1/chat/completions").mock(side_effect=llm_reply)
    route = respx.post(url__regex=r"https://treg\.test/call/.+").mock(side_effect=treg)

    settings = replace(Settings(), data_dir=tmp_path, **SETTINGS)
    run = Run(id="20261210-120000-abcdef", input=RunInput(website="https://seller.com"))
    await run_pipeline(run, settings, Keys(llm="k", treg="t"))

    assert run.status == "done", run.error
    assert len(run.leads) == 25
    assert [l.company.domain for l in run.leads[:2]] == ["nodomain.io", "signalco.com"]  # signal first, newest first
    assert all(l.contact and l.contact.email == f"pat@{l.company.domain}" for l in run.leads)
    assert all(l.contact.email_status == "Verified" for l in run.leads)
    assert all(l.copy_ and l.copy_.first_line for l in run.leads)
    rows = list(csv.DictReader(open(tmp_path / "runs" / f"{run.id}.csv", encoding="utf-8-sig")))
    assert len(rows) == 25 and rows[0]["Lead type"] == "Signal" and rows[0]["Proof URL"] == "https://news.site/b"
    finds = [c for c in route.calls if c.request.url.path.endswith("treg.people.email.find")]
    assert len(finds) == len({json.loads(c.request.content)["domain"] for c in finds})  # never the same find twice
    assert run.spend["usd_total"] > 0
    assert (tmp_path / "runs" / f"{run.id}.json").exists()
    assert "openrouter" not in (tmp_path / "runs" / f"{run.id}.json").read_text()  # keys are not in the record


@respx.mock
async def test_rejected_treg_token_stops_with_a_clear_message(tmp_path):
    respx.post("https://llm.test/v1/chat/completions").mock(side_effect=llm_reply)
    respx.post(url__regex=r"https://treg\.test/call/.+").mock(
        return_value=httpx.Response(401, json={"error": "unauthorized"}))
    settings = replace(Settings(), data_dir=tmp_path, **SETTINGS)
    run = Run(id="20261210-120002-abcdef", input=RunInput(offer_text="We sell outbound systems to SaaS"))
    await run_pipeline(run, settings, Keys(llm="k", treg="t"))
    assert run.status == "error" and "Treg token" in run.error


@respx.mock
async def test_run_with_dead_llm_reports_error(tmp_path):
    respx.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(500, text="boom"))
    settings = replace(Settings(), data_dir=tmp_path, **SETTINGS)
    run = Run(id="20261210-120001-abcdef", input=RunInput(offer_text="We sell X to Y"))
    await run_pipeline(run, settings, Keys(llm="k"))
    assert run.status == "error" and "500" in run.error
    assert run.events[-1]["type"] == "done"


async def test_web_run_needs_both_keys():
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app") as c:
        r = await c.post("/api/runs", json={"offer_text": "We sell X", "openrouter_key": "k"})
        assert r.status_code == 400 and r.json()["detail"] == "Enter your Treg token."
        h = (await c.get("/health")).json()
        assert set(h["server_keys"]) == {"llm", "treg"}
