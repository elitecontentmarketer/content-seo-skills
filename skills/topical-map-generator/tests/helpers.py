"""Test helpers: paths, a stub Fetcher that serves fixture pages with no network, and runners."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
FIX = Path(__file__).resolve().parent / "fixtures"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from seokit.fetch import Fetcher, Response  # noqa: E402


def site_files():
    out = {}
    for f in (FIX / "site_small").glob("*.html"):
        path = "/" if f.stem == "index" else f"/{f.stem}/"
        out[path] = f.read_bytes()
    return out


class StubFetcher(Fetcher):
    """Serves fixture pages for https://example.com; no network."""

    def __init__(self, files=None, robots="User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap.xml\n",
                 status=None, content_type="text/html; charset=utf-8"):
        super().__init__(delay=0)
        self.files = site_files() if files is None else files
        self.robots = robots
        self.status = status or {}
        self.ct = content_type

    def _raw(self, url, method="GET"):
        path = urllib.parse.urlsplit(url).path or "/"
        if path == "/robots.txt":
            return Response(url, url, 200, {"content-type": "text/plain"}, self.robots.encode())
        if path == "/sitemap.xml":
            locs = "".join(f"<url><loc>https://example.com{p}</loc></url>" for p in sorted(self.files))
            body = f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>'
            return Response(url, url, 200, {"content-type": "application/xml"}, body.encode())
        if path in self.status:
            return Response(url, url, self.status[path], {"content-type": "text/html"}, b"<html>no</html>")
        if path in self.files:
            return Response(url, url, 200, {"content-type": self.ct}, self.files[path])
        return Response(url, url, 404, {"content-type": "text/html"}, b"<html>not found</html>")


def run_main(module, argv, **kw):
    """Run a script's main() in-process; return (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main(argv, **kw) or 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, out.getvalue(), err.getvalue()


def run_cli(script, *args):
    r = subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                       timeout=120)
    return r.returncode, r.stdout, r.stderr


def tmpdir():
    return tempfile.mkdtemp(prefix="tmg_test_")


def load(path):
    return json.loads(Path(path).read_text())


def write(path, text):
    Path(path).write_text(text)
    return str(path)
