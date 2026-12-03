#!/usr/bin/env python3
"""Check every skill against the Agent Skills spec and this pack's conventions, and run its tests.

    python3 tools/validate.py            # all skills
    python3 tools/validate.py slug ...   # some skills
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SAFETY = (ROOT / "docs" / "safety_block.md").read_text().strip()
try:
    STDLIB = set(sys.stdlib_module_names)
except AttributeError:  # Python 3.9
    import pkgutil
    STDLIB = {m.name for m in pkgutil.iter_modules()
              if "site-packages" not in str(getattr(m.module_finder, "path", ""))} | set(sys.builtin_module_names)
SECRET_RE = re.compile(r"(AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{30,}|xox[bp]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY)")
PRIVATE_RE = re.compile(r"(elitecontentmarketer\.com/wp-|origin\.elitecontentmarketer|/Users/[a-z]+/)", re.I)


def frontmatter(text: str):
    if not text.startswith("---\n"):
        return None, "SKILL.md must start with a --- line"
    end = text.find("\n---", 4)
    if end < 0:
        return None, "frontmatter never closes"
    fm = {}
    key = None
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            val = m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            fm[key] = val
        elif key and line.startswith((" ", "\t")):
            fm[key] = (fm[key] + " " + line.strip()).strip()
    return fm, text[end + 4:]


def check_skill(d: Path) -> list:
    errs = []
    sk = d / "SKILL.md"
    if not sk.exists():
        return [f"{d.name}: no SKILL.md"]
    text = sk.read_text()
    fm, body = frontmatter(text)
    if fm is None:
        return [f"{d.name}: {body}"]
    name = fm.get("name", "")
    desc = fm.get("description", "")
    if desc in (">", "|", ">-", "|-"):
        errs.append(f"{d.name}: write description on one line (block scalars are not checked)")
    if name != d.name:
        errs.append(f"{d.name}: name '{name}' must equal folder name")
    if not NAME_RE.match(name) or len(name) > 64:
        errs.append(f"{d.name}: name must be lowercase letters, digits and single hyphens, max 64")
    if re.search(r"claude|anthropic", name):
        errs.append(f"{d.name}: name must not contain 'claude' or 'anthropic'")
    if not desc:
        errs.append(f"{d.name}: description missing")
    elif len(desc) > 1024:
        errs.append(f"{d.name}: description is {len(desc)} chars (max 1024)")
    if re.search(r"<[a-z/]", desc):
        errs.append(f"{d.name}: no XML/HTML tags in description")
    if fm.get("license") != "MIT":
        errs.append(f"{d.name}: add 'license: MIT'")
    lines = body.count("\n")
    if lines > 500:
        errs.append(f"{d.name}: body is {lines} lines (max 500)")
    if SAFETY not in text:
        errs.append(f"{d.name}: Safety block from docs/safety_block.md missing or edited")
    for h in ("## Modes", "## Steps", "## Report format"):
        if h not in body:
            errs.append(f"{d.name}: missing section '{h}'")
    if not (d / "references" / "rules.md").exists():
        errs.append(f"{d.name}: references/rules.md missing")
    for ref in re.findall(r"\]\(([^)#:]+)\)", body):
        if not (d / ref).exists() and not (ROOT / ref).exists():
            errs.append(f"{d.name}: link to missing file {ref}")
    for p in d.rglob("*"):
        if p.is_file() and p.suffix in (".py", ".md", ".json", ".csv", ".txt", ".html", ".yml", ".yaml"):
            t = p.read_text(errors="ignore")
            if SECRET_RE.search(t):
                errs.append(f"{d.name}: possible secret in {p.relative_to(d)}")
            m = PRIVATE_RE.search(t)
            if m:
                errs.append(f"{d.name}: private detail '{m.group(0)}' in {p.relative_to(d)}")
    scripts = d / "scripts"
    if scripts.is_dir():
        for py in scripts.glob("*.py"):
            src = py.read_text()
            imports = set(re.findall(r"^\s*(?:from|import)\s+([a-zA-Z_][\w]*)", src, re.M))
            third = imports - STDLIB - {"seokit", "__future__"} - {p.stem for p in scripts.glob("*.py")}
            if third:
                errs.append(f"{d.name}: {py.name} imports non-standard modules {sorted(third)}")
            r = subprocess.run([sys.executable, str(py), "--help"], capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                errs.append(f"{d.name}: {py.name} --help failed: {r.stderr.strip()[-200:]}")
    tests = d / "tests"
    if not tests.is_dir() or not list(tests.glob("test_*.py")):
        errs.append(f"{d.name}: no tests/test_*.py")
    else:
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(tests), "-t", str(d)],
                           capture_output=True, text=True, timeout=300, cwd=d)
        if r.returncode != 0:
            errs.append(f"{d.name}: tests failed\n{r.stderr[-1500:]}")
    return errs


def main() -> int:
    want = sys.argv[1:]
    errs = []
    for f in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
        try:
            json.loads((ROOT / f).read_text())
        except Exception as e:
            errs.append(f"{f}: {e}")
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "sync_shared.py"), "--check", *want], capture_output=True, text=True)
    if r.returncode:
        errs.append(r.stderr.strip())
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "shared/tests", "-t", "."],
                       capture_output=True, text=True, cwd=ROOT, timeout=120)
    if r.returncode:
        errs.append("shared tests failed\n" + r.stderr[-1500:])
    for d in sorted((ROOT / "skills").iterdir()):
        if d.is_dir() and (not want or d.name in want):
            errs += check_skill(d)
    for e in errs:
        print("FAIL", e)
    print("OK" if not errs else f"{len(errs)} problem(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
