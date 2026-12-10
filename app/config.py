"""Settings, read from the environment (and a local .env file). Provider keys come from the user."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines, # comments. Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Keys:
    """The two credentials a run needs. Users bring their own.

    The web app builds this from each request and never stores it. The CLI reads it from the env.
    """

    llm: str = ""   # OpenRouter key
    treg: str = ""  # Treg token: every data source (Prospeo, Exa, Hunter, job boards, email finders)

    @classmethod
    def from_env(cls) -> "Keys":
        return cls(llm=os.getenv("LLM_API_KEY", ""), treg=os.getenv("TREG_TOKEN", ""))

    def __repr__(self) -> str:  # never print keys in logs or tracebacks
        return f"Keys(llm={'set' if self.llm else 'missing'}, treg={'set' if self.treg else 'missing'})"


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = "https://openrouter.ai/api/v1"
    model_fast: str = "deepseek/deepseek-v4.1-flash"
    model_writer: str = "anthropic/claude-sonnet-5.5"
    # Keep model thinking short via OpenRouter's reasoning field: off for the fast model, low effort for the
    # writer. Turn off only if a gateway rejects the field.
    llm_light_reasoning: bool = True
    treg_base_url: str = "https://treg.to"
    treg_concurrency: int = 20  # Treg calls in flight at once per run (~35 email chains start together)
    limit_per_run_usd: float = 2.0
    limit_per_day_usd: float = 0.0  # 0 = off. Users pay with their own keys, so only the run cap applies.
    lead_count: int = 25
    data_dir: Path = field(default=ROOT / "data")

    # Stage deadlines in seconds. The whole run targets ~60s.
    t_icp: float = 12
    t_sourcing: float = 22
    t_rank: float = 10
    t_contacts: float = 24  # the stage that decides email yield gets the spare seconds (run ~55s)
    t_copy: float = 18

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            llm_base_url=os.getenv("LLM_BASE_URL", cls.llm_base_url).rstrip("/"),
            model_fast=os.getenv("MODEL_FAST", cls.model_fast),
            model_writer=os.getenv("MODEL_WRITER", cls.model_writer),
            llm_light_reasoning=os.getenv("LLM_LIGHT_REASONING", "true").strip().lower() not in ("0", "false", "no"),
            treg_base_url=os.getenv("TREG_BASE_URL", cls.treg_base_url).rstrip("/"),
            treg_concurrency=int(_f("TREG_CONCURRENCY", 20)),
            limit_per_run_usd=_f("LIMIT_PER_RUN_USD", 2.0),
            limit_per_day_usd=_f("LIMIT_PER_DAY_USD", 0.0),
            lead_count=int(_f("LEAD_COUNT", 25)),
            data_dir=Path(os.getenv("DATA_DIR", str(ROOT / "data"))),
        )
