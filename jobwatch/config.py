from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Secrets / deployment settings from .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    mail_from: str = ""
    prim_api_key: str = ""
    gemini_api_key: str = ""
    # Optional Ile-de-France PRIM journey planner. Check your account's docs for the exact URL.
    prim_base_url: str = "https://prim.iledefrance-mobilites.fr/marketplace/v2/navitia"
    prim_auth_style: str = "apikey-header"  # or "authorization"
    web_password: str = ""
    public_url: str = ""  # e.g. https://jobs.example.com ; enables "See all in JobWatch" in emails
    web_user: str = "jobwatch"
    data_dir: Path = Path("data")
    config_path: Path = Path("config.yaml")


class Search(BaseModel):
    """One query against one source. `params` is passed to the adapter as-is."""

    name: str
    source: str = "example_fixture"
    params: dict[str, Any] = Field(default_factory=dict)
    contract_types: list[str] = Field(default_factory=list)


class Filters(BaseModel):
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    preferred_keywords: list[str] = Field(default_factory=list)  # score bonus only, never hides
    keyword_bonus: float = 0.1
    max_commute_minutes: float = 60
    max_weekly_hours: float = 20
    min_availability_score: float = 0.0


class ScheduleCfg(BaseModel):
    runs: list[str] = Field(default_factory=lambda: ["08:30", "18:30"])
    max_pages: int = 3
    delay_seconds: float = 3.0


class NotifyCfg(BaseModel):
    email_to: str = ""
    only_if_new: bool = True
    language: Literal["en", "fr"] = "en"  # email interface language (job titles stay as written)


class Weights(BaseModel):
    availability: float = 0.5
    commute: float = 0.5


class LlmCfg(BaseModel):
    """Optional AI read of each job description against your profile (Gemini)."""

    enabled: bool = False
    model: str = "gemini-3.5-flash-lite"
    profile_path: Path = Path("profile.yaml")
    max_per_run: int = 40  # cap per run; the rest is picked up next run
    min_interval_seconds: float = 4.0  # pacing between calls (stay under rate limits)
    language: Literal["en", "fr"] = "en"  # language of the summaries


class HomeCfg(BaseModel):
    """Where commutes are measured from. If lat/lon are set, no geocoding request is made."""

    address: str = ""
    lat: float | None = None
    lon: float | None = None


class AppConfig(BaseModel):
    home: HomeCfg = Field(default_factory=HomeCfg)
    # Goes in the User-Agent of every request to a site, so owners can reach you. Required for
    # any source that uses the network (the fixture demo does not).
    contact_email: str = ""
    sources_dir: Path = Path("sources_local")  # private adapters (git-ignored)
    source_options: dict[str, dict[str, Any]] = Field(default_factory=dict)  # per-adapter options
    searches: list[Search] = Field(default_factory=list)
    filters: Filters = Field(default_factory=Filters)
    availability: dict[str, list[str]] = Field(default_factory=dict)
    schedule: ScheduleCfg = Field(default_factory=ScheduleCfg)
    notify: NotifyCfg = Field(default_factory=NotifyCfg)
    llm: LlmCfg = Field(default_factory=LlmCfg)
    weights: Weights = Field(default_factory=Weights)
    timezone: str = "UTC"
    # Optional yearly limit on hours worked (e.g. a student work-permit cap): offers then show their
    # total hours as a share of it. Leave empty to hide that.
    yearly_hours_cap: int | None = None

    @property
    def home_address(self) -> str:
        return self.home.address


def catchup_hours(runs: list[str]) -> float:
    """After this many hours without a successful run, a login/startup catch-up is due:
    the longest gap between two scheduled runs (wrapping past midnight) plus one hour."""
    mins = sorted(int(t.split(":")[0]) * 60 + int(t.split(":")[1]) for t in runs)
    if not mins:
        return 12.0
    gaps = [(mins[(i + 1) % len(mins)] - m) % 1440 or 1440 for i, m in enumerate(mins)]
    return max(gaps) / 60 + 1


def load_config(path: Path) -> AppConfig:
    """Re-read on every call so edits apply without a restart."""
    return AppConfig.model_validate(yaml.safe_load(path.read_text()) or {})
