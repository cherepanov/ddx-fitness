#!/usr/bin/env python3
"""Tiny .env read/write next to this package."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"


def load(path: Path = ENV_PATH) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def save(values: dict[str, str], path: Path = ENV_PATH) -> None:
    existing = load(path)
    existing.update({k: v for k, v in values.items() if v is not None and v != ""})
    lines = [f"{k}={existing[k]}" for k in sorted(existing)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass


def get(key: str, default: str | None = None, path: Path = ENV_PATH) -> str | None:
    return load(path).get(key, default)
