"""
Configuration loader for WTP Operator.
Loads from YAML with environment variable overrides.
Never logs secrets.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from functools import lru_cache

import yaml
from pydantic import BaseModel, Field, ConfigDict
from pydantic_settings import BaseSettings, SettingsConfigDict


class OBSConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    host: str = "localhost"
    port: int = 4455
    password: str = ""
    rehearsal_host: str | None = None
    rehearsal_port: int | None = None
    rehearsal_password: str = ""


class SceneMappingConfig(BaseModel):
    model_config = ConfigDict(extra="allow")
    mapping: dict[str, str] = Field(default_factory=dict)


class PlannerConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: str = "mock"  # mock, openai-compatible
    endpoint: str | None = None
    model: str | None = None
    api_key: str = ""
    context_window: int = 8192
    temperature: float = 0.1
    max_tokens: int = 512
    vision_enabled: bool = False
    vision_model: str = ""


class VoiceConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool = False
    push_to_talk: str = "ctrl+shift+space"
    whisper_model: str = "base.en"
    whisper_model_path: str = ""
    wake_phrases_enabled: bool = False
    wake_hank: str = "hey hank"
    wake_marcus: str = "hey marcus"
    tts_enabled: bool = True
    tts_voice: str = ""
    tts_rate: int = 0


class BrowserConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    profile_dir: str = ""
    headless: bool = False
    slow_mo: int = 100
    fixture_url: str = ""


class UIAConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    backend: str = "uia"
    fixture_app: str = "notepad.exe"
    fixture_window_title: str = "Untitled - Notepad"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    dry_run: bool = True
    demo_mode: bool = True
    log_level: str = "INFO"
    audit_log_dir: str = ""
    max_audit_logs: int = 30
    run_id_prefix: str = "wtp"


class SecurityConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    allowed_processes: list[str] = Field(default_factory=list)
    allowed_origins: list[str] = Field(default_factory=list)
    project_root: str = ""
    redact_secrets: bool = True


class BenchmarksConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")
    iterations: int = 3
    results_dir: str = ""
    scenarios: list[str] = Field(default_factory=list)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="WTP_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    obs: OBSConfig = Field(default_factory=OBSConfig)
    scene_mapping: SceneMappingConfig = Field(default_factory=SceneMappingConfig)
    planner: PlannerConfig = Field(default_factory=PlannerConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    uia: UIAConfig = Field(default_factory=UIAConfig)
    app: AppConfig = Field(default_factory=AppConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    benchmarks: BenchmarksConfig = Field(default_factory=BenchmarksConfig)


def expand_path(path: str) -> str:
    """Expand environment variables and user home in path."""
    if not path:
        return path
    path = os.path.expandvars(path)
    path = os.path.expanduser(path)
    return path


def load_config(config_path: Path | str | None = None) -> Settings:
    """Load configuration from YAML file with env overrides."""
    data = {}

    if config_path:
        config_path = Path(config_path)
        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            mapping = data.get("scene_mapping", {})
            if "mapping" not in mapping:
                data["scene_mapping"] = {"mapping": mapping}

    for section, overrides in Settings().model_dump(exclude_unset=True).items():
        data.setdefault(section, {}).update(overrides)

    settings = Settings(**data)
    settings.obs.password = settings.obs.password or os.environ.get("WTP_OBS_PASSWORD", "")
    settings.obs.rehearsal_password = settings.obs.rehearsal_password or os.environ.get("WTP_OBS_REHEARSAL_PASSWORD", "")
    settings.planner.api_key = settings.planner.api_key or os.environ.get("WTP_PLANNER_API_KEY", "")

    # Expand paths in config
    if settings.app.audit_log_dir:
        settings.app.audit_log_dir = expand_path(settings.app.audit_log_dir)
    if settings.browser.profile_dir:
        settings.browser.profile_dir = expand_path(settings.browser.profile_dir)
    if settings.security.project_root:
        settings.security.project_root = expand_path(settings.security.project_root)
    if settings.benchmarks.results_dir:
        settings.benchmarks.results_dir = expand_path(settings.benchmarks.results_dir)

    # Ensure directories exist
    for dir_path in [
        settings.app.audit_log_dir,
        settings.browser.profile_dir,
        settings.security.project_root,
        settings.benchmarks.results_dir,
    ]:
        if dir_path:
            Path(dir_path).mkdir(parents=True, exist_ok=True)

    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance."""
    config_path = os.environ.get("WTP_CONFIG_PATH")
    return load_config(config_path)


def get_config_dict() -> dict[str, Any]:
    """Get configuration as dict (secrets redacted)."""
    settings = get_settings()
    data = settings.model_dump()
    # Redact secrets
    if "planner" in data and "api_key" in data["planner"]:
        data["planner"]["api_key"] = "***" if data["planner"]["api_key"] else ""
    if "obs" in data and "password" in data["obs"]:
        data["obs"]["password"] = "***" if data["obs"]["password"] else ""
    if "obs" in data and "rehearsal_password" in data["obs"]:
        data["obs"]["rehearsal_password"] = "***" if data["obs"]["rehearsal_password"] else ""
    return data
