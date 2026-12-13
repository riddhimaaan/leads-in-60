# Leads in 60

## Use it as a Claude plugin (easiest)

Paste your website and Claude finds 25 companies that need what you sell right now, the right person at
each, a checked work email, and an email, LinkedIn DM and follow-up for every lead. No server to run,
no AI key: you only need Claude and a [Treg](https://treg.to) account (new accounts get $1 free credit;
a run costs about $0.40 to $0.80).

**Claude app (desktop or claude.ai):** Customize -> Plugins -> Add marketplace -> `riddhimaaan/leads-in-60`,
then install **leads-in-60**.

**Claude Code:** paste into your terminal:

```
claude plugin install leads-in-60 --marketplace riddhimaaan/leads-in-60
```

Then connect Treg once (Claude app: Settings -> Connectors -> treg -> Connect; Claude Code: `/mcp` ->
treg -> Authenticate) and ask: *"Find me 25 leads for https://yourcompany.com"*.
Details: [plugins/leads-in-60/README.md](plugins/leads-in-60/README.md).

## The web app (self-hosted)

Paste your website. About 60 seconds later you get 25 companies that need what you sell now. Each one comes with:

- the right person to contact and their verified email
- a first line written for them
- an email, a LinkedIn DM and a follow-up

The result is shown on the page and can be downloaded as a CSV.

Users bring their own keys, and only two: an **OpenRouter** key for the AI and a **Treg** token for every
data source (Prospeo, Exa, Hunter, job indexes, email finders). Each user pays their own providers; the
server keeps no keys.

## How a run works

| Stage | What happens | Source | Time limit |
|---|---|---|---|
| 1. Understand | Read the home page plus up to 2 key pages, then write the ICP: titles, triggers, search queries | Website + `MODEL_FAST` | 12s |
| 2. Find | Signal leads: news from the last 14 days (Exa) and job posts from the last 7 days (Treg's job search). Fit leads: a company search (Prospeo) plus Hunter Discover (free, name and domain only) | Treg: `exa.web.search.news`, `treg.companies.jobs.search`, `prospeo.companies.search`, `hunter.x.discover-companies` | 22s |
| 3. Rank | Remove duplicates, competitors and your own company. The model scores how well each fits. Signal leads come first, newest first | `MODEL_FAST` | 10s |
| 4. Contacts | Rank people per company by title tier (Prospeo by title and by seniority, both at once; Treg's people search for companies Prospeo had nobody at). Find the email with Treg's routed finder, checked in the same call, trying up to 3 people per company: a dead address usually means the person left, so the next one is tried. Catch-all domains are labelled "Catch-all, unconfirmed". A free scan of each company's website runs alongside; a site address counts as the contact's own only if it matches their name, otherwise it is labelled "Company inbox (website)" | Treg: `prospeo.people.search`, `treg.people.search`, `treg.people.email.find` | 24s |
| 5. Copy | First line, email, LinkedIn DM and follow-up, in batches of 3 that run in parallel | `MODEL_WRITER` (low reasoning effort) | 18s |
| 6. Deliver | Write `data/runs/<id>.csv` and `<id>.json` | – | – |

If a stage hits its time limit, the run keeps going with what it has (contacts found before the deadline are kept). You always get a file, and the Notes column says what is missing. A rejected Treg token or an empty Treg balance stops the run with a message saying so.

## Setup

```bash
cp .env.example .env      # keys are optional here: the page asks each user for theirs
uv sync
uv run pytest -q          # 19 tests, no network needed
```

- **Keys:** an OpenRouter key ([openrouter.ai/keys](https://openrouter.ai/keys)) and a Treg token with a funded balance ([treg.to](https://treg.to)). The page has fields for both and can remember them in the user's browser. For the terminal run, put them in `.env` as `LLM_API_KEY` and `TREG_TOKEN`. To let the page fall back to those on your own machine, set `USE_SERVER_KEYS=true`; never on a shared server.
- **AI engine:** OpenRouter at `LLM_BASE_URL=https://openrouter.ai/api/v1`.
- **Later, on the Hostinger VPS:** set `LLM_BASE_URL` to the project's own LiteLLM. Turn it on in `compose.yaml`.

## Run

```bash
uv run uvicorn app.main:app --port 8000          # web page at http://127.0.0.1:8000
uv run python -m app.cli run --website https://example.com   # the same run in the terminal, with timings and spend
```

## Spend control

Every paid call goes through `app/meter.py`. Before a call, the meter reserves the most the call can cost and checks `LIMIT_PER_RUN_USD` (and `LIMIT_PER_DAY_USD`, which counts every run on the server and is off at 0). Each Treg call also carries that amount as `X-Treg-Route-Max-Cost`, so Treg refuses anything dearer. After the call the meter records the real cost (Treg's `X-Treg-Cost-Micro` header, OpenRouter's `usage.cost`) in `data/ledger.jsonl`. Where a cost is not reported, the reserved amount is recorded instead.

## Files

- `app/pipeline.py`: the orchestrator.
- `app/icp.py`, `app/sources/{exa,jobs,prospeo,hunter}.py`, `app/rank.py`, `app/contacts.py`, `app/copywriter.py`: the stages.
- `app/llm.py`: the one AI client. `app/treg.py`: the one data client.
- `app/main.py`: the API.
- `static/index.html`: the page.

## API

- `POST /api/runs`: input `{website?, offer_text?, target_titles?, geo?, exclude?, openrouter_key, treg_token}`. Returns `{run_id}`, or 400 when a key is missing. The keys are used for that run only and are not saved.
- `GET /api/runs/{id}/events`: live progress as server-sent events.
- `GET /api/runs/{id}.csv`: the CSV file.
- `GET /api/runs/{id}`: the full result as JSON.
- `GET /health`: shows the models in use and whether server keys are on.
