"""The OpenRouter key and model, shared by both fronts.

They are read once from Front C/.env (or from variables already set in the terminal, which
win) and checked before any work starts, so a run never stops halfway for a missing key.
Front A and Front B read the same two variables, OPENROUTER_API_KEY and OPENROUTER_MODEL.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from .paths import FRONT_C

ENV_FILE = FRONT_C / ".env"


class SettingsError(RuntimeError):
    pass


def load_env(path: Path = ENV_FILE) -> None:
    """Read KEY=value lines into the environment. Variables already set (non-empty) win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        value = value.strip("\"'")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


@dataclass
class Settings:
    api_key: str
    model: str

    def check(self) -> None:
        """Stop now, with a message saying what to fix, if the AI cannot be used."""
        if not self.api_key:
            raise SettingsError(
                f"OPENROUTER_API_KEY not found. Copy Front C/.env.example to {ENV_FILE} and paste "
                "your key from https://openrouter.ai/keys after the = sign (or run with --no-ai).")
        if not self.api_key.startswith("sk-or-"):
            raise SettingsError("OPENROUTER_API_KEY looks incomplete: it should start with 'sk-or-v1-'. "
                                "Copy the whole key into Front C/.env.")
        if not self.model or any(c.isspace() for c in self.model):
            raise SettingsError("No model chosen. Set OPENROUTER_MODEL in Front C/.env or pass "
                                "--model <ID> (IDs at https://openrouter.ai/models).")


def load(model: str | None = None, env_file: Path = ENV_FILE) -> Settings:
    """Settings from the terminal and Front C/.env. `model` (--model) overrides the file."""
    load_env(env_file)
    if model:
        os.environ["OPENROUTER_MODEL"] = model      # so both fronts see the same model
    return Settings(os.environ.get("OPENROUTER_API_KEY", "").strip(),
                    os.environ.get("OPENROUTER_MODEL", "").strip())
