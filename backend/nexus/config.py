"""Settings, all from environment variables (see .env.example)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .llm import Model

_PROVIDERS = {
    "GROQ_API_KEY": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    "GEMINI_API_KEY": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
}


@dataclass
class Config:
    data: Path = Path("data")
    databases: dict[str, str] = field(default_factory=dict)
    model: Model | None = None
    password: str = ""
    allow_uploads: bool = True
    frontend: Path = Path("../frontend/dist")


def model_from(env: dict[str, str]) -> Model | None:
    extra = json.loads(env.get("LLM_EXTRA") or "{}")
    if env.get("LLM_BASE_URL"):
        return Model(env["LLM_BASE_URL"], env.get("LLM_MODEL", "default"), env.get("LLM_API_KEY", ""), timeout=300, extra=extra)
    for key, (url, name) in _PROVIDERS.items():
        if env.get(key):
            return Model(url, env.get("LLM_MODEL") or name, env[key], extra=extra)
    return None


def load(env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    databases = {}
    for line in env.get("NEXUS_DATABASES", "").replace(";", "\n").splitlines():
        name, eq, url = line.strip().partition("=")
        if eq:
            databases[name.strip()] = url.strip()
    return Config(
        data=Path(env.get("NEXUS_DATA", "data")),
        databases=databases,
        model=model_from(env),
        password=env.get("NEXUS_PASSWORD", ""),
        allow_uploads=env.get("NEXUS_UPLOADS", "on").lower() not in ("off", "false", "0"),
        frontend=Path(env.get("NEXUS_FRONTEND", "../frontend/dist")),
    )
