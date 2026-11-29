"""Read public calendar HTML when Tavily's representation omits visible dates."""

import asyncio
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from .fleet_calendar import CALENDARS, DELTA_CAMPUS, HACK_LISTING

_MAX_BYTES = 2 * 1024 * 1024
_VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
_BLOCK = {
    "article",
    "section",
    "div",
    "p",
    "li",
    "ul",
    "ol",
    "dl",
    "dt",
    "dd",
    "table",
    "tr",
    "td",
    "th",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "br",
    "hr",
    "time",
}
_CHROME = {
    "head",
    "script",
    "style",
    "nav",
    "footer",
    "template",
    "noscript",
    "svg",
    "canvas",
    "iframe",
    "dialog",
}


class _VisiblePage(HTMLParser):
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.stack = []
        self.main_found = False
        self.lines = []
        self.anchor = None

    def _add(self, text):
        if self.anchor is None:
            self.lines.append(text)
        else:
            self.anchor[1].append(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = self.stack[-1][1] if self.stack else False
        in_main = self.stack[-1][2] if self.stack else False
        role = (attrs.get("role") or "").lower()
        styles = (attrs.get("style") or "").replace(" ", "").lower()
        hidden |= (
            tag in _CHROME
            or role in {"navigation", "banner", "contentinfo"}
            or tag == "header"
            and not in_main
            or "hidden" in attrs
            or (attrs.get("aria-hidden") or "").lower() == "true"
            or "display:none" in styles
            or "visibility:hidden" in styles
        )
        if not hidden and (tag == "main" or role == "main") and not self.main_found:
            self.main_found = True
            self.lines.clear()
            self.anchor = None
        in_main |= tag == "main" or role == "main"
        if tag not in _VOID:
            self.stack.append((tag, hidden, in_main))
        if hidden or self.main_found and not in_main:
            return
        if tag == "a" and self.anchor is None:
            self.lines.append("\n")
            self.anchor = [urljoin(self.url, attrs.get("href") or ""), []]
        elif tag in _BLOCK or "block" in (attrs.get("class") or "").split():
            self._add("\n")
            if re.fullmatch("h[1-6]", tag) and self.anchor is None:
                self._add("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag in _VOID or not any(entry[0] == tag for entry in self.stack):
            return
        while self.stack:
            current, hidden, in_main = self.stack.pop()
            if not hidden and (not self.main_found or in_main):
                if current == "a" and self.anchor is not None:
                    url, parts = self.anchor
                    self.anchor = None
                    label = " ".join(" ".join(parts).split())
                    if label:
                        self.lines.append(f"[{label}]({url})\n")
                elif current in _BLOCK:
                    self._add("\n")
            if current == tag:
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if (
            self.stack
            and not self.stack[-1][1]
            and (not self.main_found or self.stack[-1][2])
        ):
            self._add(" " + " ".join(data.split()) + " ")


def official_text(html: str, url: str) -> str:
    """Semantic headings, visible text and complete anchor labels on a publisher page."""
    page = _VisiblePage(url)
    page.feed(html)
    page.close()
    return "\n".join(
        " ".join(line.split())
        for line in "".join(page.lines).splitlines()
        if line.strip()
    )[:160_000]


def _allowed(url, domains):
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if (
        parts.scheme != "https"
        or parts.query
        or parts.fragment
        or (
            domains
            and not any(
                parts.netloc == d or parts.netloc == "www." + d for d in domains
            )
        )
    ):
        return False
    if parts.netloc == "thedelta.io":
        return url in (CALENDARS[DELTA_CAMPUS][1], HACK_LISTING)
    if parts.netloc in {"futurium.de", "www.futurium.de"}:
        return parts.path == "/en/events" or bool(
            re.fullmatch(r"/en/(?:[a-z0-9-]+/){1,5}[a-z0-9-]+/?", parts.path)
        )
    return False


async def _read_page(client, url):
    try:
        async with asyncio.timeout(6), client.stream("GET", url) as response:
            mime = (
                response.headers.get("content-type", "").split(";")[0].strip().lower()
            )
            if response.status_code != 200 or mime not in {
                "text/html",
                "application/xhtml+xml",
            }:
                return ""
            # Count decoded bytes too, including when the publisher uses compression.
            body = bytearray()
            async for chunk in response.aiter_bytes(32768):
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    return ""
        return official_text(body.decode("utf-8", errors="replace"), url)
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return ""


async def read_official_pages(urls: list[str], allowed_domains) -> dict[str, str]:
    """Up to two known HTTPS publisher pages, with no credentials, redirects or proxies."""
    safe = list(dict.fromkeys(url for url in urls if _allowed(url, allowed_domains)))[
        :2
    ]
    if not safe:
        return {}
    headers = {
        "Accept": "text/html, application/xhtml+xml",
        "Accept-Encoding": "identity",
        "Accept-Language": "en",
        "User-Agent": "MedBotVenueResearch/1.0 (+https://github.com/iwosmu/medbot)",
    }
    async with httpx.AsyncClient(
        timeout=5, follow_redirects=False, trust_env=False, headers=headers
    ) as client:
        pages = await asyncio.gather(*(_read_page(client, url) for url in safe))
    return {url: text for url, text in zip(safe, pages, strict=True) if text}
