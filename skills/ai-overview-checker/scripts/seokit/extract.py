"""Pull the SEO-relevant parts out of an HTML page with the standard-library parser."""
from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser

SKIP_TEXT = {"script", "style", "noscript", "template", "svg", "head", "pre", "select"}
BOILERPLATE = {"nav", "header", "footer", "aside", "form"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {"p", "li", "td", "th", "blockquote", "dd", "dt", "figcaption"} | HEADINGS
CONTAINERS = {"div", "section", "article", "main", "span", "details", "summary", "figure"}
BOILER_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "menu", "menubar"}
BOILER_TOKENS = {"nav", "navbar", "menu", "main-menu", "mega-menu", "site-header", "site-footer", "footer",
                 "header", "sidebar", "breadcrumb", "breadcrumbs", "comments", "comment-list", "commentlist",
                 "comment-respond", "widget", "cookie", "cookie-banner", "share", "social-share", "related-posts"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
        "param", "keygen", "basefont", "frame"}
CLOSES_P = {"p", "div", "ul", "ol", "dl", "table", "section", "article", "aside", "header", "footer", "nav",
            "main", "blockquote", "pre", "form", "figure", "details", "hr"} | {"h1", "h2", "h3", "h4", "h5", "h6"}
BODY_START = BLOCKS | CONTAINERS | {"body", "a", "nav", "header", "footer", "ul", "ol", "table", "img", "form"}
ANCHOR_CLASSES = {"headerlink", "anchor", "anchorjs-link", "heading-anchor", "header-anchor", "permalink"}
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


def _is_boiler(tag: str, a: dict, inside_article: bool = False) -> bool:
    """Explicit roles/classes always count; the tag-name rule for header/footer is applied by the
    caller, which exempts headers inside an article, section or main."""
    if tag in ("html", "body", "main", "article"):
        return False
    if a.get("role", "").lower() in BOILER_ROLES:
        return True
    toks = set(a.get("class", "").lower().split()) | {a.get("id", "").lower()}
    return bool(toks & BOILER_TOKENS)


def _is_hidden(a: dict) -> bool:
    return ("hidden" in a or a.get("aria-hidden", "").lower() == "true"
            or bool(HIDDEN_STYLE.search(a.get("style", ""))))


@dataclass
class Link:
    href: str           # absolute URL, fragment removed
    anchor: str         # visible text, or img alt when the link wraps an image
    rel: str = ""
    in_boilerplate: bool = False   # inside nav/header/footer/aside
    in_paragraph: bool = False     # inside a <p>, i.e. part of running text, not a card or list


@dataclass
class Page:
    url: str
    title: str = ""
    meta_description: str = ""
    meta_robots: str = ""
    meta_googlebot: str = ""
    status: int = 0
    headers: dict = field(default_factory=dict)          # response headers (lowercase keys), when fetched
    canonical: str = ""
    lang: str = ""
    headings: list = field(default_factory=list)     # [(level, text)] in main content (H1s kept even in a header)
    boilerplate_headings: list = field(default_factory=list)  # [(level, text)] inside nav/header/footer/aside/menus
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
    def x_robots_tag(self) -> str:
        return self.headers.get("x-robots-tag", "").lower()

    @property
    def noindex(self) -> bool:
        return any("noindex" in v or "none" in v.split(",") for v in (self.meta_robots, self.meta_googlebot, self.x_robots_tag))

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
        self.stack: list = []          # [(tag, flags)] flags: s=skip, b=boilerplate
        self.skip = 0
        self.boiler = 0
        self.loose: list = []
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
        try:
            u = urllib.parse.urljoin(self.base, href)
            return urllib.parse.urldefrag(u)[0]
        except ValueError:
            return ""

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in VOID:
            if tag == "hr":
                self._implied_ends(tag)
            self._void(tag, a)
            return
        self._implied_ends(tag)
        flags = ""
        classes = set(a.get("class", "").lower().split())
        if tag in SKIP_TEXT or _is_hidden(a) or (tag == "a" and classes & ANCHOR_CLASSES):
            flags += "s"
            self.skip += 1
        in_article = any(t in ("article", "main", "section") for t, _ in self.stack)
        if (tag in BOILERPLATE and not (in_article and tag in ("header", "footer"))) or _is_boiler(tag, a, in_article):
            flags += "b"
            self.boiler += 1
        self.stack.append((tag, flags))
        if tag == "html" and a.get("lang"):
            self.page.lang = a["lang"]
        if tag == "title" and not self.page.title:
            self.in_title = True
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self.jsonld_buf = []
        if tag in HEADINGS and not self.skip:
            self.heading = (int(tag[1]), [])
            if self.block is not None:      # <li><h3>..</h3>..</li>: the heading is its own block
                self._flush_block()
        if (tag in BLOCKS or tag in CONTAINERS) and self.loose:
            self._flush_loose()
        if tag in BLOCKS and self.block is None and not self.skip:
            self.block, self.block_depth = [], len(self.stack)
        if tag == "a":
            self.link = {"href": self._abs(a.get("href", "")), "rel": a.get("rel", ""), "text": [], "alt": [],
                         "in_p": any(t == "p" for t, _ in self.stack)}

    def _void(self, tag, a):
        if tag == "base" and a.get("href"):
            try:
                self.base = urllib.parse.urljoin(self.base, a["href"])
            except ValueError:
                pass
        if tag == "meta":
            name = (a.get("name") or a.get("property") or "").lower()
            content = a.get("content", "")
            if name == "description" and not self.page.meta_description:
                self.page.meta_description = _clean(content)
            elif name == "robots":
                self.page.meta_robots = ", ".join(x for x in (self.page.meta_robots, _clean(content).lower()) if x)
            elif name == "googlebot":
                self.page.meta_googlebot = ", ".join(x for x in (self.page.meta_googlebot, _clean(content).lower()) if x)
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

    def _close_to(self, tag):
        while self.stack:
            t, flags = self.stack.pop()
            self._close(t, flags)
            if t == tag:
                break

    def _implied_ends(self, tag):
        open_tags = [t for t, _ in self.stack]
        if "head" in open_tags and tag in BODY_START and "template" not in open_tags:   # <head> never closed
            self._close_to("head")
            open_tags = [t for t, _ in self.stack]
        if tag in CLOSES_P and "p" in open_tags:
            self._close_to("p")
        elif tag == "li":
            for t in reversed(open_tags):
                if t in ("ul", "ol"):
                    break
                if t == "li":
                    self._close_to("li")
                    break
        elif tag in ("dt", "dd"):
            for t in reversed(open_tags):
                if t == "dl":
                    break
                if t in ("dt", "dd"):
                    self._close_to(t)
                    break
        elif tag in ("tr", "td", "th"):
            stop = ("table",) if tag == "tr" else ("table", "tr")
            targets = ("tr",) if tag == "tr" else ("td", "th")
            for t in reversed(open_tags):
                if t in targets:
                    self._close_to(t)
                    break
                if t in stop:
                    break
        if tag in HEADINGS:
            for t in reversed([t for t, _ in self.stack]):
                if t in HEADINGS:
                    self._close_to(t)
                    break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if tag not in [t for t, _ in self.stack]:
            return
        while self.stack:
            t, flags = self.stack.pop()
            self._close(t, flags)
            if t == tag:
                break

    def _flush_block(self):
        text = _clean("".join(self.block or []))
        if text and not self.boiler:
            self.page.paragraphs.append(text)
        self.block = None

    def _flush_loose(self):
        text = _clean("".join(self.loose))
        if text and len(text.split()) >= 3:
            self.page.paragraphs.append(text)
        self.loose = []

    def _close(self, tag, flags=""):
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
        if tag in HEADINGS and self.heading:
            text = _clean("".join(self.heading[1])).rstrip("¶🔗 ").strip()
            if text:
                if self.boiler and self.heading[0] != 1:
                    self.page.boilerplate_headings.append((self.heading[0], text))
                else:
                    self.page.headings.append((self.heading[0], text))
            self.heading = None
        if self.block is not None and len(self.stack) < self.block_depth:
            self._flush_block()
        if tag in CONTAINERS and self.loose:
            self._flush_loose()
        if "s" in flags:
            self.skip = max(0, self.skip - 1)
        if "b" in flags:
            self.boiler = max(0, self.boiler - 1)
        if tag == "a" and self.link is not None:
            if self.link["href"]:
                anchor = _clean("".join(self.link["text"])) or _clean(" ".join(self.link["alt"]))
                self.page.links.append(Link(self.link["href"], anchor, self.link["rel"], self.boiler > 0,
                                            self.link["in_p"]))
            self.link = None

    def _text(self, data):
        if self.heading is not None:
            self.heading[1].append(data)
        if self.block is not None:
            self.block.append(data)
        elif self.heading is None and not self.boiler:
            self.loose.append(data)     # text sitting directly in a <div>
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
            self._close(*self.stack.pop())
        if self.loose:
            self._flush_loose()


def parse_html(html: str, url: str) -> Page:
    p = _Parser(url)
    try:
        p.feed(html)
        p.close()
    except Exception:  # malformed markup: keep whatever was parsed
        pass
    return p.page
