"""Terminal run: `uv run python -m app.cli run --website https://example.com`.

Prints each stage, its time, the credits spent and where the CSV is.
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from .config import Keys, Settings, load_dotenv
from .models import RunInput
from .pipeline import Run, new_run_id, run_pipeline


async def _main(args: argparse.Namespace) -> int:
    load_dotenv()
    settings = Settings.from_env()
    inp = RunInput(website=args.website, offer_text=args.offer,
                   target_titles=[t.strip() for t in (args.titles or "").split(",") if t.strip()],
                   geo=args.geo, exclude=[x.strip() for x in (args.exclude or "").split(",") if x.strip()])
    keys = Keys.from_env()
    if not keys.llm or not keys.treg:
        print("Set LLM_API_KEY (OpenRouter) and TREG_TOKEN in .env or the environment.")
        return 2
    run = Run(id=new_run_id(), input=inp)
    q = run.subscribe()
    task = asyncio.create_task(run_pipeline(run, settings, keys))
    while True:
        ev = await q.get()
        kind = ev["type"]
        if kind == "stage":
            print(f"→ {ev['label']}…", flush=True)
        elif kind == "stage_done":
            print(f"  done in {ev['seconds']}s (elapsed {ev['elapsed']}s)")
        elif kind == "icp":
            i = ev["icp"]
            print(f"  offer: {i['offer_summary']}\n  titles: {', '.join(i['target_titles'][:5])}")
        elif kind == "sourced":
            print(f"  found: news {ev['news']}, jobs {ev['jobs']}, fit {ev['fit']}, hunter {ev['hunter']}")
        elif kind == "ranked":
            print(f"  candidates {ev['candidates']}, shortlist {ev['shortlist']} ({ev['signal']} with signals)")
        elif kind == "contacts":
            print(f"  contacts {ev['with_contact']}, emails {ev['with_email']}")
        elif kind == "done":
            break
    await task
    rows = run.leads
    print(f"\nStatus: {run.status}{' — ' + run.error if run.error else ''}")
    print(f"Rows: {len(rows)}  (signal {sum(1 for l in rows if l.company.signal)}, "
          f"with email {sum(1 for l in rows if l.contact and l.contact.email)})")
    print(f"Time: {run.timings}")
    print(f"Spend: {run.spend}")
    for n in run.notes:
        print(f"Note: {n}")
    if rows:
        print(f"CSV: {settings.data_dir / 'runs' / (run.id + '.csv')}")
    return 0 if run.status == "done" else 1


def main() -> None:
    # Windows consoles and pipes default to cp1252, which can't print → or …
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="leads-in-60")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--website")
    r.add_argument("--offer", help="What you sell and to whom (optional if --website is given)")
    r.add_argument("--titles", help="Comma-separated target titles")
    r.add_argument("--geo")
    r.add_argument("--exclude", help="Comma-separated domains or company names to skip")
    raise SystemExit(asyncio.run(_main(p.parse_args())))


if __name__ == "__main__":
    main()
