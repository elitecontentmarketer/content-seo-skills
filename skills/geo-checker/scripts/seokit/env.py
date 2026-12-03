"""Load KEY=value lines from a local .env into os.environ, without overwriting what is already set.

Looks in the current folder and then its parents. Values are never printed."""
from __future__ import annotations

import os
from pathlib import Path


def load_env(start: str | None = None) -> str | None:
    d = Path(start or os.getcwd()).resolve()
    for folder in [d, *d.parents]:
        f = folder / ".env"
        if f.is_file():
            for line in f.read_text(errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[7:].strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
            return str(f)
    return None
