"""Pi's environment and what it can use: per-use API keys are kept from it unless the user named the provider."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from typing import Optional, Sequence

from .base import agent_env

_KEY_SUFFIXES = ("_API_KEY", "_AUTH_TOKEN", "_OAUTH_TOKEN")
_KEY_NAMES = {"HF_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE",
              "AWS_BEARER_TOKEN_BEDROCK", "GOOGLE_APPLICATION_CREDENTIALS"}
# providers whose variable is not <PROVIDER>_API_KEY
_PROVIDER_VARS = {"google": ("GEMINI_API_KEY",), "huggingface": ("HF_TOKEN",), "azure": ("AZURE_OPENAI_API_KEY", "AZURE_API_KEY"),
                  "amazon-bedrock": ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE",
                                     "AWS_BEARER_TOKEN_BEDROCK")}
_LISTED: dict[tuple, tuple[float, list[str]]] = {}


def pi_env(key_providers: Sequence[str] = (), base: Optional[dict[str, str]] = None) -> dict[str, str]:
    source = dict(os.environ if base is None else base)
    env = {k: v for k, v in agent_env(source).items() if not (k.endswith(_KEY_SUFFIXES) or k in _KEY_NAMES)}
    for provider in key_providers:
        for name in _PROVIDER_VARS.get(provider, (provider.upper().replace("-", "_") + "_API_KEY",)):
            if name in source:
                env[name] = source[name]
    return env


def list_models(binary: str = "pi", key_providers: Sequence[str] = (), max_age: float = 60.0) -> list[str]:
    """`provider/model` for everything Pi can use with that environment; empty when it has none or cannot be asked."""
    path = shutil.which(binary)
    if not path:
        return []
    env = pi_env(key_providers)
    key = (path, tuple(sorted(env.items())))
    found = _LISTED.get(key)
    if found and time.monotonic() - found[0] < max_age:
        return found[1]
    try:
        done = subprocess.run([path, "--list-models"], capture_output=True, text=True, timeout=30, env=env, cwd=os.path.expanduser("~"))
    except (OSError, subprocess.SubprocessError):
        return []
    lines = done.stdout.splitlines()
    models = []
    if done.returncode == 0 and lines and lines[0].split()[:2] == ["provider", "model"]:
        models = [f"{p[0]}/{p[1]}" for p in (line.split() for line in lines[1:]) if len(p) >= 2]
    _LISTED[key] = (time.monotonic(), models)
    return models
