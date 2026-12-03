"""Pull the SEO-relevant parts out of an HTML page with the standard-library parser."""
from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser

SKIP_TEXT = {"script", "style", "noscript", "template", "svg", "head"}
BOILERPLATE = {"nav", "header", "footer", "aside", "form"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {"p", "li", "td", "th", "blockquote", "dd", "dt", "figcaption", "pre"} | HEADINGS


@dataclass
class Link:
    href: str           # absolute URL, fragment removed
    anchor: str         # visible text, or img alt when the link wraps an image
    rel: str = ""
    in_boilerplate: bool = False   # inside nav/header/footer/aside


@dataclass
class Page:
    url: str
    title: str = ""
    meta_description: str = ""
    meta_robots: str = ""
    canonical: str = ""
    lang: str = ""
    headings: list = field(default_factory=list)     # [(level, text)]
    links: list = field(default_factory=list)        # [Link]
    images: list = field(default_factory=list)       # [{"src","alt"}]
    paragraphs: list = field(default_factory=list)   # main-content text blocks
    jsonld: list = field(default_factory=list)       # parsed JSON-LD objects
    jsonld_errors: int = 0
    og: dict = field(default_factory=dict)
    hreflang: list = field(default_factory=list)

    @property
    def h1s(self) -> list:
        return [t for lvl, t in self.headings if lvl == 1]

    @property
    def text(self) -> str:
        return "\n".join(self.paragraphs)

    @property
    def word_count(self) -> int:
        return len(re.findall(r"\b[\w'’-]+\b", self.text))

    def internal_links(self) -> list:
        host = urllib.parse.urlsplit(self.url).netloc.lower().removeprefix("www.")
        return [l for l in self.links if urllib.parse.urlsplit(l.href).netloc.lower().removeprefix("www.") == host]

    def external_links(self) -> list:
        host = urllib.parse.urlsplit(self.url).netloc.lower().removeprefix("www.")
        return [l for l in self.links
                if urllib.parse.urlsplit(l.href).scheme in ("http", "https")
                and urllib.parse.urlsplit(l.href).netloc.lower().removeprefix("www.") != host]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["h1s"] = self.h1s
        d["word_count"] = self.word_count
        return d


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


class _Parser(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.page = Page(url=base)
        self.stack: list[str] = []
        self.skip = 0
        self.boiler = 0
        self.in_title = False
        self.title_buf: list[str] = []
        self.heading: tuple | None = None
        self.block: list[str] | None = None
        self.block_depth = 0
        self.link: dict | None = None
        self.jsonld_buf: list[str] | None = None

    # helpers
    def _abs(self, href: str) -> str:
        href = (href or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            return ""
        u = urllib.parse.urljoin(self.base, href)
        return urllib.parse.urldefrag(u)[0]

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("br", "img", "meta", "link", "input", "hr", "source"):
            self._void(tag, a)
            return
        self.stack.append(tag)
        if tag == "html" and a.get("lang"):
            self.page.lang = a["lang"]
        if tag == "base" and a.get("href"):
            self.base = urllib.parse.urljoin(self.base, a["href"])
        if tag == "title" and not self.page.title:
            self.in_title = True
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self.jsonld_buf = []
        if tag in SKIP_TEXT:
            self.skip += 1
        if tag in BOILERPLATE:
            self.boiler += 1
        if tag in HEADINGS and not self.skip:
            self.heading = (int(tag[1]), [])
        if tag in BLOCKS and self.block is None and not self.skip:
            self.block, self.block_depth = [], len(self.stack)
        if tag == "a":
            self.link = {"href": self._abs(a.get("href", "")), "rel": a.get("rel", ""), "text": [], "alt": []}

    def _void(self, tag, a):
        if tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            content = a.get("content", "")
            if name == "description" and not self.page.meta_description:
                self.page.meta_description = _clean(content)
            elif name == "robots":
                self.page.meta_robots = _clean(content).lower()
            elif name.startswith("og:"):
                self.page.og[name] = content
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel and not self.page.canonical:
                self.page.canonical = self._abs(a.get("href", ""))
            if "alternate" in rel and a.get("hreflang"):
                self.page.hreflang.append({"hreflang": a["hreflang"], "href": self._abs(a.get("href", ""))})
        elif tag == "img":
            src = self._abs(a.get("src", "") or a.get("data-src", ""))
            self.page.images.append({"src": src, "alt": a.get("alt"), "in_boilerplate": self.boiler > 0})
            if self.link is not None and a.get("alt"):
                self.link["alt"].append(a["alt"])
        elif tag == "br":
            self._text(" ")

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        while self.stack:
            t = self.stack.pop()
            self._close(t)
            if t == tag:
                break

    def _close(self, tag):
        if tag == "title" and self.in_title:
            self.page.title = _clean("".join(self.title_buf))
            self.in_title = False
        if tag == "script" and self.jsonld_buf is not None:
            raw = "".join(self.jsonld_buf).strip()
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    self.page.jsonld.extend(data)
                else:
                    self.page.jsonld.append(data)
            except ValueError:
                self.page.jsonld_errors += 1
            self.jsonld_buf = None
        if tag in SKIP_TEXT:
            self.skip = max(0, self.skip - 1)
        if tag in BOILERPLATE:
            self.boiler = max(0, self.boiler - 1)
        if tag in HEADINGS and self.heading:
            text = _clean("".join(self.heading[1]))
            if text:
                self.page.headings.append((self.heading[0], text))
            self.heading = None
        if self.block is not None and len(self.stack) < self.block_depth:
            text = _clean("".join(self.block))
            if text and not self.boiler:
                self.page.paragraphs.append(text)
            self.block = None
        if tag == "a" and self.link is not None:
            if self.link["href"]:
                anchor = _clean("".join(self.link["text"])) or _clean(" ".join(self.link["alt"]))
                self.page.links.append(Link(self.link["href"], anchor, self.link["rel"], self.boiler > 0))
            self.link = None

    def _text(self, data):
        if self.heading is not None:
            self.heading[1].append(data)
        if self.block is not None:
            self.block.append(data)
        if self.link is not None:
            self.link["text"].append(data)

    def handle_data(self, data):
        if self.in_title:
            self.title_buf.append(data)
        if self.jsonld_buf is not None:
            self.jsonld_buf.append(data)
            return
        if self.skip:
            return
        self._text(data)

    def close(self):
        super().close()
        while self.stack:
            self._close(self.stack.pop())


def parse_html(html: str, url: str) -> Page:
    p = _Parser(url)
    try:
        p.feed(html)
        p.close()
    except Exception:  # malformed markup: keep whatever was parsed
        pass
    return p.page
