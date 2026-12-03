#!/usr/bin/env python3
"""Copy shared/seokit into every skill that has a scripts/ folder, so each skill installs on its own.

    python3 tools/sync_shared.py          # copy
    python3 tools/sync_shared.py --check  # exit 1 if any copy has drifted
    python3 tools/sync_shared.py slug ... # only these skills
"""
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "shared" / "seokit"


def files(d: Path):
    return sorted(p.relative_to(d) for p in d.rglob("*.py"))


def main() -> int:
    check = "--check" in sys.argv
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    drift = []
    for skill in sorted((ROOT / "skills").iterdir()):
        if only and skill.name not in only:
            continue
        scripts = skill / "scripts"
        if not scripts.is_dir():
            continue
        dst = scripts / "seokit"
        if check:
            if not dst.is_dir() or files(dst) != files(SRC) or any(
                    not filecmp.cmp(SRC / f, dst / f, shallow=False) for f in files(SRC)):
                drift.append(skill.name)
            continue
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"synced {skill.name}")
    if drift:
        print("seokit copy out of date in: " + ", ".join(drift) + ". Run python3 tools/sync_shared.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
