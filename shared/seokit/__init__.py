"""seokit: shared helpers for content-seo-skills. Standard library only.

Source of truth is shared/seokit/ at the root of the pack; tools/sync_shared.py copies it into each
skill's scripts/seokit/ so every skill installs on its own. Edit the shared copy, then re-sync.
"""
from .fetch import Fetcher, FetchError, Response, normalize_url, url_key, USER_AGENT  # noqa: F401
from .robots import Robots  # noqa: F401
from .env import load_env  # noqa: F401
from .extract import Page, Link, parse_html  # noqa: F401
from .crawl import crawl, fetch_page, sitemap_urls, CrawlResult, DEFAULT_MAX_PAGES  # noqa: F401
from .gsc import read_rows, write_rows, GscError  # noqa: F401
from . import text, pagespeed  # noqa: F401

__version__ = "0.1.0"
