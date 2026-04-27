from __future__ import annotations

import os
import re
from pathlib import Path

_ENV_LOADED = False
_ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _parse_env_line(line: str):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[7:].lstrip()
    if "=" not in stripped:
        return None

    key, raw_value = stripped.split("=", 1)
    key = key.strip()
    if not key or not _ENV_KEY_PATTERN.fullmatch(key):
        return None

    value = raw_value.strip()
    if value and value[0] == value[-1] and value[0] in {"'", '"'}:
        quote = value[0]
        value = value[1:-1]
        if quote == '"':
            value = (
                value.replace("\\n", "\n")
                .replace("\\r", "\r")
                .replace("\\t", "\t")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
            )
        return key, value

    value = re.sub(r"\s+#.*$", "", value).rstrip()
    return key, value


def load_project_env() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return

    root = Path(__file__).resolve().parent.parent
    env_paths = (
        root / ".env",
        root / ".env.local",
        root / "backend" / ".env",
        root / "backend" / ".env.local",
    )

    loaded_keys: set[str] = set()
    for env_path in env_paths:
        if not env_path.exists() or not env_path.is_file():
            continue

        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            parsed = _parse_env_line(raw_line)
            if not parsed:
                continue

            key, value = parsed
            if key in os.environ and key not in loaded_keys:
                continue

            os.environ[key] = value
            loaded_keys.add(key)

    _ENV_LOADED = True
