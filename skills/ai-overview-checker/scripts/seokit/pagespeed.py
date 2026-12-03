"""PageSpeed Insights v5. Needs a key in practice: calls without one share one daily quota with every
other keyless caller, which is usually used up. Put PAGESPEED_API_KEY in a local, git-ignored .env."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .env import load_env

ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"


class PageSpeedError(Exception):
    pass


def run(url: str, strategy: str = "mobile", categories=("performance", "seo"), key: str | None = None,
        timeout: float = 90.0, retries: int = 2) -> dict:
    if key is None:
        load_env()
        key = os.environ.get("PAGESPEED_API_KEY", "")
    params = [("url", url), ("strategy", strategy)] + [("category", c) for c in categories]
    if key:
        params.append(("key", key))
    full = ENDPOINT + "?" + urllib.parse.urlencode(params)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(full, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                time.sleep(10 * (attempt + 1))
                continue
            if e.code == 429:
                if key:
                    raise PageSpeedError("Your PageSpeed key has reached its quota. Try again later.") from None
                raise PageSpeedError("PageSpeed's shared quota for calls without a key is used up for today. "
                                     "Put your own PAGESPEED_API_KEY in your local .env.") from None
            raise PageSpeedError(f"PageSpeed returned HTTP {e.code} for {url}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < retries:
                time.sleep(3)
                continue
            raise PageSpeedError(f"Could not reach PageSpeed: {e}") from None
    raise PageSpeedError("PageSpeed failed")


def summary(result: dict) -> dict:
    """Field data (real users, when Google has it) and lab scores in one flat dict."""
    lh = result.get("lighthouseResult", {})
    cats = lh.get("categories", {})
    audits = lh.get("audits", {})
    field = result.get("loadingExperience", {}).get("metrics", {})
    def fv(k):
        m = field.get(k, {})
        return {"p75": m.get("percentile"), "rating": m.get("category")} if m else None
    return {
        "url": result.get("id"),
        "performance_score": round(cats.get("performance", {}).get("score", 0) * 100) if "performance" in cats else None,
        "seo_score": round(cats.get("seo", {}).get("score", 0) * 100) if "seo" in cats else None,
        "field_lcp_ms": fv("LARGEST_CONTENTFUL_PAINT_MS"),
        "field_inp_ms": fv("INTERACTION_TO_NEXT_PAINT"),
        "field_cls": fv("CUMULATIVE_LAYOUT_SHIFT_SCORE"),
        "lab_lcp": audits.get("largest-contentful-paint", {}).get("displayValue"),
        "lab_cls": audits.get("cumulative-layout-shift", {}).get("displayValue"),
        "lab_tbt": audits.get("total-blocking-time", {}).get("displayValue"),
    }
