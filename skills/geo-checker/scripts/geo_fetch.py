#!/usr/bin/env python3
"""seokit's Fetcher, with repeated response headers kept instead of collapsed to the last one.

A server may send the same header twice, for example `X-Robots-Tag: noindex` and then
`X-Robots-Tag: nosnippet`. The HTTP rules say repeated headers mean the same as one header with the
values joined by commas, so this fetcher joins them before seokit builds its header dict. Without
it, the noindex above is lost and an unindexable page is reported as indexable.

    python3 scripts/geo_fetch.py --url https://example.com/ --header x-robots-tag
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from seokit import Fetcher, FetchError  # noqa: E402
from seokit.fetch import USER_AGENT, _NoRedirect  # noqa: E402


def join_repeated(msg) -> None:
    """Rewrite an http.client message in place so each header name appears once, values joined."""
    if msg is None or not hasattr(msg, "get_all"):
        return
    for name in {k.lower() for k in msg.keys()}:
        values = msg.get_all(name) or []
        if len(values) > 1:
            del msg[name]
            msg[name] = ", ".join(v.strip() for v in values)


class _JoinRepeatedHeaders(urllib.request.BaseHandler):
    handler_order = 400  # runs before urllib turns 4xx/5xx into HTTPError (order 1000)

    def http_response(self, request, response):
        join_repeated(getattr(response, "headers", None))
        return response

    https_response = http_response


class GeoFetcher(Fetcher):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._opener = urllib.request.build_opener(
            _NoRedirect, urllib.request.HTTPSHandler(context=self._ctx), _JoinRepeatedHeaders)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Fetch one URL and print a response header, with repeated headers joined.")
    ap.add_argument("--url", required=True, help="address to fetch")
    ap.add_argument("--header", default="x-robots-tag", help="header name to print (default x-robots-tag)")
    a = ap.parse_args(argv)
    try:
        r = GeoFetcher(user_agent=USER_AGENT).get(a.url, check_robots=False)
    except FetchError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f"HTTP {r.status}; {a.header}: {r.headers.get(a.header.lower(), '(not sent)')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
