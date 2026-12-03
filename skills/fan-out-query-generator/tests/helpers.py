"""Shared test plumbing: paths, a temp folder, and a CLI runner for one-line error checks."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
SCRIPTS = os.path.join(SKILL, "scripts")
FIX = os.path.join(HERE, "fixtures")
for p in (SCRIPTS, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)


def fx(name: str) -> str:
    return os.path.join(FIX, name)


def tmpdir() -> str:
    return tempfile.mkdtemp(prefix="fanout-test-")


def write(d: str, name: str, text: str) -> str:
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)
    return p


def load(p: str):
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def cli(script: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args],
                          capture_output=True, text=True, timeout=60)
