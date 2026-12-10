"""FastAPI app: one page, a run endpoint, live progress (SSE) and the CSV download."""
from __future__ import annotations

import asyncio
import json
import os
import re

from fastapi import FastAPI, HTTPException
from pydantic import Field
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

from .config import ROOT, Keys, Settings, load_dotenv
from .models import RunInput
from .pipeline import Run, new_run_id, run_pipeline

load_dotenv()
settings = Settings.from_env()
app = FastAPI(title="leads-in-60")
RUNS: dict[str, Run] = {}
_TASKS: set[asyncio.Task] = set()
RUN_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


def _check_id(run_id: str) -> str:
    if not RUN_ID.match(run_id):
        raise HTTPException(404, "Unknown run")
    return run_id


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")


# Keys in this server's .env are used only when USE_SERVER_KEYS=true (your own machine). On a shared
# server leave it off: every visitor then pays with the keys they type in.
USE_SERVER_KEYS = os.getenv("USE_SERVER_KEYS", "").strip().lower() in ("1", "true", "yes")


class StartRun(RunInput):
    """The run form plus the visitor's own keys. Keys go to the run's clients only: never saved or logged."""

    openrouter_key: str = Field(default="", max_length=300, repr=False)
    treg_token: str = Field(default="", max_length=300, repr=False)


def _keys(req: StartRun) -> Keys:
    env = Keys.from_env() if USE_SERVER_KEYS else Keys()
    return Keys(llm=req.openrouter_key.strip() or env.llm, treg=req.treg_token.strip() or env.treg)


@app.get("/health")
async def health() -> dict:
    k = Keys.from_env() if USE_SERVER_KEYS else Keys()
    return {"ok": True, "server_keys": {"llm": bool(k.llm), "treg": bool(k.treg)},
            "models": {"fast": settings.model_fast, "writer": settings.model_writer}}


@app.post("/api/runs")
async def start_run(req: StartRun) -> dict:
    keys = _keys(req)
    missing = [n for n, v in (("OpenRouter key", keys.llm), ("Treg token", keys.treg)) if not v]
    if missing:
        raise HTTPException(400, f"Enter your {' and '.join(missing)}.")
    run = Run(id=new_run_id(), input=RunInput(**req.model_dump(exclude={"openrouter_key", "treg_token"})))
    RUNS[run.id] = run
    task = asyncio.create_task(run_pipeline(run, settings, keys))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return {"run_id": run.id}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str) -> StreamingResponse:
    run = RUNS.get(_check_id(run_id))
    if run is None:
        raise HTTPException(404, "Unknown run")

    async def stream():
        q = run.subscribe()
        try:
            for ev in list(run.events):
                yield f"data: {json.dumps(ev)}\n\n"
            if run.status != "running":
                return
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"data: {json.dumps(ev)}\n\n"
                if ev["type"] == "done":
                    return
        finally:
            run.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/runs/{run_id}.csv")
async def download(run_id: str) -> FileResponse:
    path = settings.data_dir / "runs" / f"{_check_id(run_id)}.csv"
    if not path.exists():
        raise HTTPException(404, "No CSV for this run yet")
    return FileResponse(path, media_type="text/csv", filename=f"leads-{run_id}.csv")


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str) -> JSONResponse:
    run = RUNS.get(_check_id(run_id))
    if run is not None:
        return JSONResponse(run.to_json())
    path = settings.data_dir / "runs" / f"{run_id}.json"
    if path.exists():
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")))
    raise HTTPException(404, "Unknown run")
