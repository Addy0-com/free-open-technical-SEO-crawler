#!/usr/bin/env python3
"""Generic SEO crawler template.

Three source modes:
  list    - crawl a fixed URL list from a file
  spider  - BFS graph crawl from one or more seed URLs, capturing
            inlinks/outlinks/depth, external outlinks, redirect chains,
            canonical aggregation, isolation (async; respects rel=nofollow)
  sitemap - fetch an XML sitemap (or sitemap-index), expand it to a URL list,
            then crawl like list mode

Two auth strategies:
  none    - plain HTTP with a configurable User-Agent (default)
  shopify - RFC 9421 HTTP Message Signatures from Shopify admin
            (bypasses the Crawler Access bot rate limiter)

Writes an .xlsx. Main sheet `internal_all` uses conventional SEO-crawler
column naming plus graph-derived columns. In spider mode, three extra sheets are added:
  - inlinks           — internal link edge list
  - outlinks_external — external links with optional HEAD-check status
  - redirects         — redirect chains encountered

See README.md for usage.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import (
    urlparse, urlunparse, urljoin, parse_qsl, urlencode, quote,
)

import httpx
import tldextract
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openpyxl import Workbook


# ---------- column schema (order matters) ----------

COLUMNS = [
    # Response & indexability
    "Address", "Status Code", "Status", "Content Type", "Final URL",
    "Redirect Hop Count", "Indexability", "Indexability Status",
    "Canonical Link Element 1", "Canonical Self-Match", "Canonical Status",
    "Meta Robots 1",
    "X-Robots-Tag 1", "Response Time (ms)",
    # On-page
    "Title 1", "Title 1 Length", "Title 1 Pixel Width",
    "Meta Description 1", "Meta Description 1 Length", "Meta Description 1 Pixel Width",
    "H1-1", "H1-2", "H1 Count", "H2-1", "H2 Count",
    "Hreflang Tags", "Body Content Hash",
    # Product-specific
    "Product JSON-LD Present", "Schema Name", "Schema Price",
    "Schema SKU", "Schema Availability", "og:title", "og:image",
    # Structured data (all JSON-LD @types)
    "Structured Data Types", "Structured Data Formats",
    "Has BreadcrumbList", "Has LocalBusiness",
    # Tags & verification (on-page signals only)
    "GA4 Present", "GTM Present", "Google Tag IDs",
    "GSC Verification", "Bing Verification",
    # Performance hints (head)
    "Has Preconnect", "Has Font Preload", "Legacy Polyfill",
    # Security headers
    "X-Frame-Options", "Content-Security-Policy", "Referrer-Policy",
    # Graph (populated in spider mode; blank in list mode)
    "Crawl Depth", "URL Source", "First Parent URL",
    "No. Incoming Internal Links", "No. Outgoing Internal Links",
    "No. Outgoing External Links", "No. Broken Outgoing Links",
    "No. Incoming Canonicals",
    "Is Paginated", "Is Isolated", "Isolation Reason",
    "Missing Viewport", "No. Query String Keys",
    # Duplicate detection (populated post-crawl for both modes)
    "Is Duplicate Title", "Duplicate Title Group Size",
    "Is Duplicate Meta Description", "Duplicate Meta Description Group Size",
    "Is Duplicate H1", "Duplicate H1 Group Size",
    "Is Duplicate Title+MD", "Duplicate Title+MD Group Size",
    "Is Duplicate Path+Query", "Duplicate Path+Query Group Size",
    "Is Duplicate Body", "Duplicate Body Group Size",
]

INLINKS_COLUMNS = [
    "From URL", "To URL", "Anchor Text", "Alt Text", "Link Position",
    "Rel Attribute", "Follow", "Image", "CSS Path",
]

EXTERNAL_COLUMNS = [
    "From URL", "To URL", "Anchor Text", "Status Code", "Rel Attribute",
    "Link Position", "Follow", "Image", "CSS Path",
]

REDIRECT_COLUMNS = [
    "From URL", "HTTP Status Code", "Redirect Chain", "Hop Count",
    "Final URL", "Final Status Code",
]

HOST_CANON_COLUMNS = [
    "Requested URL", "Variant", "First Status Code", "Redirect Hops",
    "Location Header (verbatim)", "Final URL", "Final Status Code", "Verdict",
]

# Regex patterns tested against `path[?query]`. If any --exclude flag is passed
# on the CLI, the relevant default list is replaced entirely.
GENERIC_EXCLUDE_PATTERNS = [
    r"[?&]page=\d+",
]

# Applied when --auth shopify (on top of generic) — Shopify storefronts expose
# cart/account/search/apps paths and variant query params that aren't worth
# crawling for SEO.
SHOPIFY_EXCLUDE_PATTERNS = [
    r"^/cart(/|$|\?)",
    r"^/account(/|$|\?)",
    r"^/apps/",
    r"^/search(/|$|\?)",
    r"[?&]variant=",
    r"[?&]page=\d+",
]


def default_exclude_patterns(auth_name: str) -> list[str]:
    if auth_name == "shopify":
        return list(SHOPIFY_EXCLUDE_PATTERNS)
    return list(GENERIC_EXCLUDE_PATTERNS)

# Class tokens that trigger landmark classification when no semantic ancestor
# is found. Matched as whole class-list tokens, not substring.
_NAV_CLASS_TOKENS = {"nav", "navbar", "navigation", "menu", "header"}
_FOOTER_CLASS_TOKENS = {"footer"}
_SIDEBAR_CLASS_TOKENS = {"sidebar"}


# ---------- pixel width approximation ----------

# Per-char widths modelled on Arial at 100px em (ratios from published Arial metrics).
_ARIAL_BASE_100 = {
    " ": 28, "!": 28, "\"": 35, "#": 56, "$": 56, "%": 89, "&": 67,
    "'": 19, "(": 33, ")": 33, "*": 39, "+": 58, ",": 28, "-": 33,
    ".": 28, "/": 28, "0": 56, "1": 56, "2": 56, "3": 56, "4": 56,
    "5": 56, "6": 56, "7": 56, "8": 56, "9": 56, ":": 28, ";": 28,
    "<": 58, "=": 58, ">": 58, "?": 56, "@": 102,
    "A": 67, "B": 67, "C": 72, "D": 72, "E": 67, "F": 61, "G": 78,
    "H": 72, "I": 28, "J": 50, "K": 67, "L": 56, "M": 83, "N": 72,
    "O": 78, "P": 67, "Q": 78, "R": 72, "S": 67, "T": 61, "U": 72,
    "V": 67, "W": 94, "X": 67, "Y": 67, "Z": 61,
    "[": 28, "\\": 28, "]": 28, "^": 47, "_": 56, "`": 33,
    "a": 56, "b": 56, "c": 50, "d": 56, "e": 56, "f": 28, "g": 56,
    "h": 56, "i": 22, "j": 22, "k": 50, "l": 22, "m": 83, "n": 56,
    "o": 56, "p": 56, "q": 56, "r": 33, "s": 50, "t": 28, "u": 56,
    "v": 50, "w": 72, "x": 50, "y": 50, "z": 50,
    "{": 33, "|": 26, "}": 33, "~": 58,
}
_DEFAULT_WIDTH_100 = 56


def pixel_width(text: str, font_size: int, bold: bool = False) -> int:
    if not text:
        return 0
    scale = font_size / 100.0
    bold_factor = 1.06 if bold else 1.0
    total = sum(_ARIAL_BASE_100.get(ch, _DEFAULT_WIDTH_100) for ch in text)
    return int(round(total * scale * bold_factor))


# ---------- auth strategies ----------

class AuthExpired(RuntimeError):
    """Raised mid-crawl when an auth credential has passed its expiry."""


class AuthStrategy:
    """Base auth strategy. Default: no auth headers, never expires."""

    name: str = "none"

    def request_headers(self) -> dict[str, str]:
        return {}

    def expires_at(self) -> Optional[datetime]:
        return None

    def expired(self, now: Optional[datetime] = None) -> bool:
        exp = self.expires_at()
        if not exp:
            return False
        return (now or datetime.now(tz=timezone.utc)) >= exp

    def reload_instructions(self) -> str:
        """Human-readable description of how to refresh this auth."""
        return "update .env"


class NoAuth(AuthStrategy):
    name = "none"


_EXPIRES_RE = re.compile(r"expires=(\d+)")


@dataclass
class ShopifyAuth(AuthStrategy):
    """RFC 9421 HTTP Message Signatures from Shopify admin → Crawler Access."""

    signature: str
    signature_input: str
    signature_agent: str
    _expires: Optional[datetime] = None
    name: str = "shopify"

    def request_headers(self) -> dict[str, str]:
        return {
            "Signature": self.signature,
            "Signature-Input": self.signature_input,
            "Signature-Agent": self.signature_agent,
        }

    def expires_at(self) -> Optional[datetime]:
        return self._expires

    def reload_instructions(self) -> str:
        return "regenerate in Shopify admin → Crawler Access and update .env"

    @classmethod
    def from_env(cls) -> "ShopifyAuth":
        sig = os.getenv("SHOPIFY_SIGNATURE")
        sig_input = os.getenv("SHOPIFY_SIGNATURE_INPUT")
        sig_agent = os.getenv("SHOPIFY_SIGNATURE_AGENT")

        missing = [n for n, v in [
            ("SHOPIFY_SIGNATURE", sig),
            ("SHOPIFY_SIGNATURE_INPUT", sig_input),
            ("SHOPIFY_SIGNATURE_AGENT", sig_agent),
        ] if not v]
        if missing:
            raise SystemExit(
                f"Missing Shopify signature env vars: {', '.join(missing)}. "
                f"Copy .env.example to .env and paste the three headers from "
                f"Shopify admin → Crawler Access."
            )

        sig_agent = sig_agent.strip()
        if not (sig_agent.startswith('"') and sig_agent.endswith('"')):
            sig_agent = f'"{sig_agent}"'

        expires_at: Optional[datetime] = None
        m = _EXPIRES_RE.search(sig_input)
        if m:
            expires_at = datetime.fromtimestamp(int(m.group(1)), tz=timezone.utc)
            now = datetime.now(tz=timezone.utc)
            if expires_at <= now:
                raise SystemExit(
                    f"Shopify signature expired at {expires_at.isoformat()} "
                    f"(now: {now.isoformat()}). Regenerate in Shopify admin → "
                    f"Crawler Access and update .env."
                )

        return cls(
            signature=sig, signature_input=sig_input, signature_agent=sig_agent,
            _expires=expires_at,
        )


def load_auth(name: str) -> AuthStrategy:
    load_dotenv()
    name = (name or "none").lower()
    if name == "none":
        return NoAuth()
    if name == "shopify":
        return ShopifyAuth.from_env()
    raise SystemExit(f"Unknown --auth value: {name!r}. Expected: none, shopify.")


# ---------- storefront password (pre-launch / staging stores) ----------

def storefront_base_url(args) -> Optional[str]:
    """Origin to authenticate against, from whichever source flag the mode uses."""
    if getattr(args, "seed", None):
        return args.seed[0]
    if getattr(args, "sitemap", None):
        return args.sitemap
    if getattr(args, "input", None):
        try:
            for line in Path(args.input).read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
        except OSError:
            return None
    return None


async def _storefront_is_gated(origin: str, headers: dict[str, str],
                               timeout: float) -> bool:
    """True if the storefront redirects to its /password gate."""
    probe = {k: v for k, v in headers.items() if k.lower() != "cookie"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        try:
            resp = await client.get(f"{origin}/", headers=probe)
        except httpx.HTTPError:
            return False
    loc = resp.headers.get("location", "")
    return resp.status_code in (301, 302, 303, 307, 308) and "/password" in loc


async def _storefront_login_async(origin: str, password: str,
                                  headers: dict[str, str], timeout: float) -> str:
    """POST the password form and return a Cookie header granting access.

    Do not look for a cookie by name. Shopify used to hand out
    `storefront_digest`; current stores carry the session in
    `_shopify_essential`, and the name will change again. Success is decided by
    behaviour instead: log in, ask for the homepage, and see whether the gate
    still redirects us. That test survives any future rename.
    """
    form = {"form_type": "storefront_password", "utf8": "\u2713", "password": password}
    post_headers = {k: v for k, v in headers.items() if k.lower() != "cookie"}
    post_headers["Referer"] = f"{origin}/password"
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        resp = await client.post(f"{origin}/password", data=form, headers=post_headers)
        check = await client.get(f"{origin}/", headers=post_headers)
        gated = (check.status_code in (301, 302, 303, 307, 308)
                 and "/password" in check.headers.get("location", ""))
        cookies = "; ".join(f"{c.name}={c.value}" for c in client.cookies.jar)
    if gated or not cookies:
        raise SystemExit(
            f"Storefront password rejected by {origin} "
            f"(login returned HTTP {resp.status_code}, homepage still gated). "
            f"Check the password under Online Store > Preferences > Store access (Private mode). "
            f"Note this is the storefront password, not the Shopify admin login."
        )
    return cookies


def storefront_login(origin: str, password: str, headers: dict[str, str],
                     timeout: float = 30.0) -> Optional[str]:
    """Sign in to a password-protected storefront and return its session cookies.

    Shopify gates a pre-launch store behind a form at /password. The RFC 9421
    Crawler Access signature does not open it -- that bypasses the bot rate
    limiter, not the password. Posting the form yields a session cookie
    (whatever Shopify currently names it) which every later request carries.
    Shopify's admin calls this setting Private mode, under Online Store >
    Preferences > Store access; older docs and the mobile app say Password
    protection.

    Returns None when the store has no password gate, so the setting can be
    left in .env without breaking crawls of unprotected stores.
    """
    p = urlparse(origin)
    if not p.netloc:
        raise SystemExit(f"Cannot derive a store origin from {origin!r} for --storefront-password.")
    origin = f"{p.scheme or 'https'}://{p.netloc}"

    async def _run() -> Optional[str]:
        if not await _storefront_is_gated(origin, headers, timeout):
            return None
        return await _storefront_login_async(origin, password, headers, timeout)

    return asyncio.run(_run())


# ---------- URL + scope helpers ----------

_TLD_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def registrable_host(host: str) -> str:
    """Return the registrable domain (e.g. 'example.co.uk') for a host."""
    if not host:
        return ""
    ext = _TLD_EXTRACT(host.lower())
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}"
    return host.lower()


def same_site(host_a: str, host_b: str) -> bool:
    return registrable_host(host_a) == registrable_host(host_b)


def normalise_url(u: str) -> str:
    """Legacy normalization used for canonical self-match comparison."""
    if not u:
        return ""
    p = urlparse(u)
    path = p.path.rstrip("/") or "/"
    return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", p.query, "")).rstrip("/")


def normalise_frontier_url(u: str) -> str:
    """Aggressive normalization for frontier dedup:
    - lowercase scheme + host
    - strip default ports (:80 / :443)
    - strip fragment
    - preserve the path exactly as authored (see below)
    - sort query params alphabetically

    Trailing slashes are preserved. They are load-bearing: WordPress (and any
    server with a trailing-slash canonical policy) 301s /page -> /page/, so
    stripping the slash here made the crawler request a URL the site never
    links to. Every page then came back as a 1-hop redirect, which marked it
    Non-Indexable/"Redirected" and made it fail the render eligibility check
    in orchestrator._is_eligible (Final URL != Address) — so only the root
    path, exempt from stripping, was ever rendered.

    /page and /page/ therefore dedup as distinct frontier entries. That costs
    at most one extra request when a site links to both forms: the redirect
    resolves them to the same final URL and rows are keyed on that, so they
    still collapse into a single row.
    """
    if not u:
        return ""
    p = urlparse(u)
    scheme = p.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    host = (p.hostname or "").lower()
    port = p.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = p.path or "/"
    if p.query:
        params = parse_qsl(p.query, keep_blank_values=True)
        params.sort(key=lambda kv: (kv[0], kv[1]))
        query = urlencode(params, quote_via=quote)
    else:
        query = ""
    return urlunparse((scheme, netloc, path, "", query, ""))


def in_scope(url: str, allowed_registrable: str,
             exclude_res: list[re.Pattern]) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        return False
    if registrable_host(p.hostname or "") != allowed_registrable:
        return False
    path_query = p.path + (f"?{p.query}" if p.query else "")
    return not any(r.search(path_query) for r in exclude_res)


def query_key_count(url: str) -> int:
    q = urlparse(url).query
    if not q:
        return 0
    return len({k for k, _ in parse_qsl(q, keep_blank_values=True)})


def _path_query_key(url: str) -> str:
    """Path + sorted query, for duplicate Path+Query grouping. Empty string if
    URL has no parseable path."""
    if not url:
        return ""
    p = urlparse(url)
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    if p.query:
        params = sorted(parse_qsl(p.query, keep_blank_values=True))
        return f"{path}?{urlencode(params, quote_via=quote)}"
    return path


def _canonical_status(canonical: str, final_url: str) -> str:
    if not canonical:
        return "absent"
    if normalise_url(canonical) == normalise_url(final_url):
        return "self"
    return "canonicalised-to-other"


# ---------- links ----------

@dataclass
class Link:
    target: str        # absolute URL, frontier-normalised for internal; raw for external
    anchor: str
    alt: str
    position: str      # 'nav' | 'main-content' | 'footer' | 'sidebar'
    rel: str           # comma-joined rel tokens
    nofollow: bool
    is_internal: bool
    is_image: bool = False   # the anchor wraps an <img> rather than text
    css_path: str = ""       # selector locating the anchor, for the dev fixing it


def _link_position(a_tag) -> str:
    for anc in a_tag.parents:
        name = (getattr(anc, "name", "") or "").lower()
        if not name or name in ("[document]", "html"):
            break
        role = ""
        cls_tokens: set[str] = set()
        if hasattr(anc, "get"):
            role = (anc.get("role") or "").strip().lower()
            cls = anc.get("class") or []
            cls_tokens = {c.lower() for c in cls}
        if name == "nav" or role == "navigation" or (cls_tokens & _NAV_CLASS_TOKENS):
            return "nav"
        if name == "footer" or role == "contentinfo" or (cls_tokens & _FOOTER_CLASS_TOKENS):
            return "footer"
        if name == "aside" or role == "complementary" or (cls_tokens & _SIDEBAR_CLASS_TOKENS):
            return "sidebar"
        if name in ("main", "article") or role == "main":
            return "main-content"
    return "main-content"


def _css_path(tag, max_depth: int = 6) -> str:
    """A short CSS selector locating this element, e.g. div#main>ul.menu>a.

    Enough for whoever fixes the link to find it in the template. Prefers an
    id (unique and stable), then the first class, and stops at max_depth so the
    selector stays readable rather than tracing the whole document.
    """
    parts: list[str] = []
    node = tag
    while node is not None and getattr(node, "name", None) and len(parts) < max_depth:
        name = node.name.lower()
        if name in ("[document]", "html"):
            break
        node_id = node.get("id")
        if node_id:
            parts.append(f"{name}#{node_id}")
            break  # an id is unique, so no need to climb further
        classes = node.get("class") or []
        if classes:
            parts.append(f"{name}.{classes[0]}")
        else:
            parts.append(name)
        node = node.parent
    return ">".join(reversed(parts))


def extract_links(soup: BeautifulSoup, base_url: str,
                  allowed_registrable: str) -> list[Link]:
    """Extract all <a href> links on the page. Internal links are normalised
    via normalise_frontier_url; external links are returned with scheme+host
    lowercased + fragment stripped but query preserved verbatim."""
    out: list[Link] = []
    seen: set[tuple[str, str, bool]] = set()
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#", "data:")):
            continue
        try:
            abs_url = urljoin(base_url, href)
        except Exception:
            continue
        p = urlparse(abs_url)
        if p.scheme not in ("http", "https"):
            continue
        is_internal = registrable_host(p.hostname or "") == allowed_registrable
        if is_internal:
            target = normalise_frontier_url(abs_url)
            if not target:
                continue
        else:
            # Keep external URL close to original — scheme/host lowercased,
            # fragment stripped, query preserved as-is.
            target = urlunparse((
                p.scheme.lower(), (p.netloc or "").lower(),
                p.path or "/", "", p.query, "",
            ))
        rel = a.get("rel") or []
        rel_list = rel.split() if isinstance(rel, str) else list(rel)
        nofollow = any(r.lower() == "nofollow" for r in rel_list)
        rel_joined = ",".join(rel_list)
        anchor = a.get_text(" ", strip=True)[:200]
        img = a.find("img")
        alt = (img.get("alt") or "").strip()[:200] if img else ""
        position = _link_position(a)
        key = (target, anchor, is_internal)
        if key in seen:
            continue
        seen.add(key)
        out.append(Link(
            target=target, anchor=anchor, alt=alt, position=position,
            rel=rel_joined, nofollow=nofollow, is_internal=is_internal,
            is_image=img is not None, css_path=_css_path(a),
        ))
    return out


# ---------- HTML parsing helpers ----------

def extract_body_hash(soup: BeautifulSoup) -> str:
    root = soup.find("main") or soup.body
    if not root:
        return ""
    clone = BeautifulSoup(str(root), "lxml")
    for tag in clone(["nav", "header", "footer", "script", "style", "noscript"]):
        tag.decompose()
    text = " ".join(clone.get_text(" ", strip=True).split()).lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""


def _first(val):
    if isinstance(val, list):
        return val[0] if val else None
    return val


def jsonld_nodes(soup: BeautifulSoup) -> list[dict]:
    """Every JSON-LD entity node on the page, in document order.

    Emitters disagree on shape and all of these are valid:

        {...}                          single entity
        [{...}, {...}]                 list of entities          (SASWP, Shopify)
        {"@graph": [{...}]}            graph in a dict           (Rank Math, Yoast)
        [{"@graph": [{...}]}, {...}]   graph inside a list       (SASWP)

    So lists and @graph are both expanded wherever they occur, at any depth.
    An earlier version only expanded @graph when the top-level JSON was a dict,
    which silently dropped every node in the fourth shape above.

    Recursion deliberately follows @graph only, not arbitrary property values —
    otherwise nested `logo`/`contactPoint` objects would surface as ImageObject
    and ContactPoint "entities" the page does not really declare.
    """
    nodes: list[dict] = []

    def walk(node) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            nodes.append(node)
            if "@graph" in node:
                walk(node["@graph"])

    for s in soup.find_all("script", type="application/ld+json"):
        raw = (s.string or s.get_text() or "").strip()
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except (json.JSONDecodeError, ValueError):
            continue
    return nodes


def node_types(node: dict) -> list[str]:
    """@type of a single node, normalised to a list (it may be a string)."""
    tv = node.get("@type", "")
    return [str(t).strip() for t in (tv if isinstance(tv, list) else [tv])
            if str(t).strip()]


def find_product_jsonld(soup: BeautifulSoup) -> Optional[dict]:
    for node in jsonld_nodes(soup):
        if any(t.lower() == "product" for t in node_types(node)):
            return node
    return None


def extract_schema_fields(product: Optional[dict]) -> dict:
    if not product:
        return {"present": False, "name": "", "price": "", "sku": "", "availability": ""}
    name = product.get("name", "")
    sku = product.get("sku", "")
    offers = _first(product.get("offers"))
    price = ""
    availability = ""
    if isinstance(offers, dict):
        price = offers.get("price") or offers.get("lowPrice") or ""
        avail = offers.get("availability", "")
        if isinstance(avail, str):
            availability = avail.rsplit("/", 1)[-1]
    return {
        "present": True,
        "name": str(name) if name is not None else "",
        "price": str(price) if price is not None else "",
        "sku": str(sku) if sku is not None else "",
        "availability": str(availability) if availability is not None else "",
    }


# ---------- structured data (all JSON-LD types) ----------

def collect_jsonld_types(soup: BeautifulSoup) -> list[str]:
    """Every distinct JSON-LD @type on the page, in first-seen order."""
    seen: list[str] = []
    for node in jsonld_nodes(soup):
        for t in node_types(node):
            if t not in seen:
                seen.append(t)
    return seen


def _schema_name(raw: str) -> str:
    """'https://schema.org/Product' / 'schema:Product' -> 'Product'."""
    raw = raw.strip().rstrip("/")
    for sep in ("/", "#", ":"):
        if sep in raw:
            raw = raw.rsplit(sep, 1)[-1]
    return raw.strip()


def collect_microdata_types(soup: BeautifulSoup) -> list[str]:
    """Distinct Microdata itemtype names (itemscope/itemtype attributes).

    Still emitted by plenty of stacks — older WooCommerce and many Shopify
    themes mark products up this way rather than in JSON-LD — so a JSON-LD-only
    audit reports 'no structured data' on sites that have plenty.
    """
    seen: list[str] = []
    for el in soup.select("[itemtype]"):
        for raw in (el.get("itemtype") or "").split():
            name = _schema_name(raw)
            if name and name not in seen:
                seen.append(name)
    return seen


def collect_rdfa_types(soup: BeautifulSoup) -> list[str]:
    """Distinct RDFa type names (typeof attributes)."""
    seen: list[str] = []
    for el in soup.select("[typeof]"):
        for raw in (el.get("typeof") or "").split():
            name = _schema_name(raw)
            if name and name not in seen:
                seen.append(name)
    return seen


def collect_structured_data(soup: BeautifulSoup) -> tuple[list[str], list[str]]:
    """(all distinct type names across syntaxes, syntaxes present).

    Returns the union so downstream checks — BreadcrumbList, LocalBusiness,
    Product — hit regardless of which syntax the site chose, plus the list of
    syntaxes so the report can say where the markup actually lives.
    """
    jsonld = collect_jsonld_types(soup)
    micro = collect_microdata_types(soup)
    rdfa = collect_rdfa_types(soup)
    types: list[str] = []
    for t in jsonld + micro + rdfa:
        if t not in types:
            types.append(t)
    formats = [name for name, found in
               (("JSON-LD", jsonld), ("Microdata", micro), ("RDFa", rdfa))
               if found]
    return types, formats


def _has_schema_type(types: list[str], needle: str) -> bool:
    # Substring match catches LocalBusiness subtypes spelled with the base
    # name; exact subtypes (Restaurant, Store, …) won't match by design.
    n = needle.lower()
    return any(n in t.lower() for t in types)


# ---------- analytics / verification tags (on-page signals only) ----------

# A GA4 property is identified by a G- measurement ID, and nothing else is.
# Do not match the bare loader URL: googletagmanager.com/gtag serves Google Ads
# (AW-), the Google tag (GT-) and Floodlight (DC-) from the same path, so an
# Ads-only store reads as GA4 if you match the host. Cost a real migration a
# false positive — a store with no GA4 at all reported it on one page.
_GA4_RE = re.compile(r"gtag/js\?id=G-|\bG-[A-Z0-9]{8,}\b")
_GTM_RE = re.compile(r"googletagmanager\.com/gtm\.js|\bGTM-[A-Z0-9]{4,}\b")

# Every Google tag ID on the page, whatever the product. Reported verbatim so
# the booleans above can be checked, and so a domain migration can prove the
# same property carried across rather than a new one being created.
_TAG_ID_RE = re.compile(r"\b(?:G-[A-Z0-9]{8,}|GT-[A-Z0-9]{6,}|GTM-[A-Z0-9]{4,}"
                        r"|AW-\d{6,}|DC-\d{6,})\b")


def detect_trackers(soup: BeautifulSoup) -> dict:
    """Presence of common analytics + search-engine verification signals that
    live in the page HTML. Detects the tag/meta only — not whether the account
    is verified or the tag actually reports data.

    Raw HTML only, so anything loaded inside a sandboxed container is invisible
    here: Shopify Customer Events / web pixels and server-side tagging both
    report to Analytics without leaving an ID in the document. Absence is
    evidence about the markup, not proof that a site has no analytics.
    """
    blob = " ".join(
        (s.get("src") or "") + " " + (s.string or "")
        for s in soup.find_all("script")
    )
    return {
        "ga4": bool(_GA4_RE.search(blob)),
        "gtm": bool(_GTM_RE.search(blob)),
        "tag_ids": sorted(set(_TAG_ID_RE.findall(blob))),
        "gsc": soup.find("meta", attrs={"name": "google-site-verification"}) is not None,
        "bing": soup.find("meta", attrs={"name": "msvalidate.01"}) is not None,
    }


# ---------- head performance hints ----------

_POLYFILL_RE = re.compile(r"polyfill\.io|/core-js|polyfill(\.min)?\.js", re.I)


def _rel_tokens(tag) -> list[str]:
    rel = tag.get("rel")
    if rel is None:
        return []
    if isinstance(rel, list):
        return [r.lower() for r in rel]
    return [r.lower() for r in str(rel).split()]


def detect_head_hints(soup: BeautifulSoup) -> dict:
    """Cheap render-performance signals: preconnect, font preloading, and
    legacy polyfill bundles modern browsers don't need."""
    preconnect = False
    font_preload = False
    for link in soup.find_all("link"):
        tokens = _rel_tokens(link)
        if "preconnect" in tokens:
            preconnect = True
        if "preload" in tokens and (link.get("as") or "").lower() == "font":
            font_preload = True
    script_srcs = " ".join((s.get("src") or "") for s in soup.find_all("script"))
    return {
        "preconnect": preconnect,
        "font_preload": font_preload,
        "polyfill": bool(_POLYFILL_RE.search(script_srcs)),
    }


def parse_hreflang(soup: BeautifulSoup) -> str:
    parts = []
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_list = rel if isinstance(rel, list) else [rel]
        if "alternate" not in rel_list:
            continue
        lang = link.get("hreflang")
        href = link.get("href")
        if lang and href:
            parts.append(f"{lang}|{href}")
    return ";".join(parts)


def find_canonical(soup: BeautifulSoup) -> str:
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_list = rel if isinstance(rel, list) else [rel]
        if "canonical" in rel_list:
            return (link.get("href") or "").strip()
    return ""


def _is_paginated(soup: BeautifulSoup) -> bool:
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_list = rel if isinstance(rel, list) else [rel]
        if any(r.lower() in ("next", "prev") for r in rel_list):
            return True
    return False


def _missing_viewport(soup: BeautifulSoup) -> bool:
    mv = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if not mv:
        return True
    return not (mv.get("content") or "").strip()


def compute_indexability(
    status_code: int, hop_count: int, canonical: str, final_url: str,
    meta_robots: str, x_robots: str,
) -> tuple[str, str]:
    if status_code == 0:
        return "Non-Indexable", "Request Failed"
    if status_code == 429:
        return "Non-Indexable", "Rate Limited"
    if 400 <= status_code < 500:
        return "Non-Indexable", "4xx Error"
    if 500 <= status_code < 600:
        return "Non-Indexable", "5xx Error"
    if hop_count > 0:
        return "Non-Indexable", "Redirected"
    robots_lc = f"{meta_robots} {x_robots}".lower()
    if "noindex" in robots_lc:
        return "Non-Indexable", "Noindex"
    if canonical and normalise_url(canonical) != normalise_url(final_url):
        return "Non-Indexable", "Canonicalised"
    return "Indexable", ""


def _parse_soup_fields(soup: Optional[BeautifulSoup]) -> dict:
    if soup is None:
        return {
            "title": "", "meta_desc": "", "canonical": "", "meta_robots": "",
            "og_title": "", "og_image": "", "h1s": [], "h2s": [],
            "hreflang": "", "body_hash": "",
            "product_fields": {"present": False, "name": "", "price": "", "sku": "", "availability": ""},
            "schema_types": [], "schema_formats": [],
            "has_breadcrumb": False, "has_localbusiness": False,
            "ga4": False, "gtm": False, "tag_ids": [],
            "gsc": False, "bing": False,
            "preconnect": False, "font_preload": False, "polyfill": False,
            "is_paginated": False, "missing_viewport": True,
        }
    t = soup.find("title")
    title = (t.get_text(strip=True) if t else "") or ""
    md = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    meta_desc = ((md.get("content") or "").strip() if md else "")
    canonical = find_canonical(soup)
    mr = soup.find("meta", attrs={"name": re.compile(r"^robots$", re.I)})
    meta_robots = ((mr.get("content") or "").strip() if mr else "")
    ogt = soup.find("meta", attrs={"property": "og:title"})
    og_title = ((ogt.get("content") or "").strip() if ogt else "")
    ogi = soup.find("meta", attrs={"property": "og:image"})
    og_image = ((ogi.get("content") or "").strip() if ogi else "")
    h1s = [h.get_text(" ", strip=True) for h in soup.find_all("h1")]
    h2s = [h.get_text(" ", strip=True) for h in soup.find_all("h2")]
    hreflang = parse_hreflang(soup)
    body_hash = extract_body_hash(soup)
    product_fields = extract_schema_fields(find_product_jsonld(soup))
    schema_types, schema_formats = collect_structured_data(soup)
    trackers = detect_trackers(soup)
    head_hints = detect_head_hints(soup)
    return {
        "title": title, "meta_desc": meta_desc, "canonical": canonical,
        "meta_robots": meta_robots, "og_title": og_title, "og_image": og_image,
        "h1s": h1s, "h2s": h2s, "hreflang": hreflang, "body_hash": body_hash,
        "product_fields": product_fields,
        "schema_types": schema_types,
        "schema_formats": schema_formats,
        "has_breadcrumb": _has_schema_type(schema_types, "BreadcrumbList"),
        "has_localbusiness": _has_schema_type(schema_types, "LocalBusiness"),
        "ga4": trackers["ga4"], "gtm": trackers["gtm"],
        "tag_ids": trackers["tag_ids"],
        "gsc": trackers["gsc"], "bing": trackers["bing"],
        "preconnect": head_hints["preconnect"],
        "font_preload": head_hints["font_preload"],
        "polyfill": head_hints["polyfill"],
        "is_paginated": _is_paginated(soup),
        "missing_viewport": _missing_viewport(soup),
    }


def _maybe_soup(final_resp: httpx.Response) -> Optional[BeautifulSoup]:
    content_type = final_resp.headers.get("content-type", "")
    if "text/html" not in content_type.lower():
        return None
    if not (200 <= final_resp.status_code < 300):
        return None
    try:
        return BeautifulSoup(final_resp.text, "lxml")
    except Exception:
        return None


# ---------- row construction ----------

def empty_row(url: str) -> dict:
    row = {c: "" for c in COLUMNS}
    row["Address"] = url
    row["Redirect Hop Count"] = 0
    row["H1 Count"] = 0
    row["H2 Count"] = 0
    row["Product JSON-LD Present"] = False
    row["Canonical Self-Match"] = False
    return row


def _build_row(url: str, final_resp: httpx.Response, hop_count: int,
               redirect_loop: bool, elapsed_ms: int,
               soup: Optional[BeautifulSoup]) -> dict:
    status_code = final_resp.status_code
    status_text = final_resp.reason_phrase or ""
    content_type = final_resp.headers.get("content-type", "")
    final_url = str(final_resp.url)
    x_robots = final_resp.headers.get("x-robots-tag", "")
    xfo = final_resp.headers.get("x-frame-options", "")
    csp = final_resp.headers.get("content-security-policy", "")
    rp = final_resp.headers.get("referrer-policy", "")

    f = _parse_soup_fields(soup)

    if redirect_loop:
        indexability, idx_status = "Non-Indexable", "Redirect loop"
    else:
        indexability, idx_status = compute_indexability(
            status_code, hop_count, f["canonical"], final_url,
            f["meta_robots"], x_robots,
        )
    canon_self = bool(
        f["canonical"] and normalise_url(f["canonical"]) == normalise_url(final_url)
    )

    row = empty_row(url)
    row["Status Code"] = status_code
    row["Status"] = status_text
    row["Content Type"] = content_type
    row["Final URL"] = final_url
    row["Redirect Hop Count"] = hop_count
    row["Indexability"] = indexability
    row["Indexability Status"] = idx_status
    row["Canonical Link Element 1"] = f["canonical"]
    row["Canonical Self-Match"] = canon_self
    row["Canonical Status"] = _canonical_status(f["canonical"], final_url)
    row["Meta Robots 1"] = f["meta_robots"]
    row["X-Robots-Tag 1"] = x_robots
    row["Response Time (ms)"] = elapsed_ms
    row["Title 1"] = f["title"]
    row["Title 1 Length"] = len(f["title"])
    row["Title 1 Pixel Width"] = pixel_width(f["title"], 16, bold=True)
    row["Meta Description 1"] = f["meta_desc"]
    row["Meta Description 1 Length"] = len(f["meta_desc"])
    row["Meta Description 1 Pixel Width"] = pixel_width(f["meta_desc"], 13, bold=False)
    row["H1-1"] = f["h1s"][0] if len(f["h1s"]) > 0 else ""
    row["H1-2"] = f["h1s"][1] if len(f["h1s"]) > 1 else ""
    # H1-1/H1-2 only surface the first two, so a page with 3+ H1s was
    # indistinguishable from one with 2. Both CLAUDE.md and docs/playbooks.md
    # already tell you to read this column.
    row["H1 Count"] = len(f["h1s"])
    row["H2-1"] = f["h2s"][0] if len(f["h2s"]) > 0 else ""
    row["H2 Count"] = len(f["h2s"])
    row["Hreflang Tags"] = f["hreflang"]
    row["Body Content Hash"] = f["body_hash"]
    pf = f["product_fields"]
    row["Product JSON-LD Present"] = pf["present"]
    row["Schema Name"] = pf["name"]
    row["Schema Price"] = pf["price"]
    row["Schema SKU"] = pf["sku"]
    row["Schema Availability"] = pf["availability"]
    row["og:title"] = f["og_title"]
    row["og:image"] = f["og_image"]
    row["Structured Data Types"] = ", ".join(f["schema_types"])
    row["Structured Data Formats"] = ", ".join(f["schema_formats"])
    row["Has BreadcrumbList"] = "Y" if f["has_breadcrumb"] else "N"
    row["Has LocalBusiness"] = "Y" if f["has_localbusiness"] else "N"
    row["GA4 Present"] = "Y" if f["ga4"] else "N"
    row["GTM Present"] = "Y" if f["gtm"] else "N"
    row["Google Tag IDs"] = ", ".join(f["tag_ids"])
    row["GSC Verification"] = "Y" if f["gsc"] else "N"
    row["Bing Verification"] = "Y" if f["bing"] else "N"
    row["Has Preconnect"] = "Y" if f["preconnect"] else "N"
    row["Has Font Preload"] = "Y" if f["font_preload"] else "N"
    row["Legacy Polyfill"] = "Y" if f["polyfill"] else "N"
    row["X-Frame-Options"] = xfo
    row["Content-Security-Policy"] = csp
    row["Referrer-Policy"] = rp
    row["Is Paginated"] = "Y" if f["is_paginated"] else "N"
    row["Missing Viewport"] = "Y" if f["missing_viewport"] else "N"
    row["No. Query String Keys"] = query_key_count(url)
    return row


def _error_row(url: str, current: str, hop_count: int, elapsed_ms: int,
               exc: Exception) -> dict:
    row = empty_row(url)
    row["Status Code"] = 0
    row["Status"] = f"Error: {type(exc).__name__}: {exc}"
    row["Final URL"] = current
    row["Redirect Hop Count"] = hop_count
    row["Response Time (ms)"] = elapsed_ms
    row["Indexability"] = "Non-Indexable"
    row["Indexability Status"] = "Request Failed"
    row["No. Query String Keys"] = query_key_count(url)
    return row


# ---------- fetch: sync (list mode) ----------

def crawl_one(client: httpx.Client, url: str, headers: dict[str, str],
              max_hops: int = 5) -> tuple[dict, int]:
    start = time.monotonic()
    current = url
    hop_count = 0
    final_resp: Optional[httpx.Response] = None
    redirect_loop = False

    try:
        while True:
            r = client.get(current, headers=headers)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                hop_count += 1
                if hop_count > max_hops:
                    redirect_loop = True
                    final_resp = r
                    break
                current = str(httpx.URL(current).join(r.headers["location"]))
                continue
            final_resp = r
            break
    except httpx.HTTPError as e:
        elapsed_ms = int((time.monotonic() - start) * 1000)
        return _error_row(url, current, hop_count, elapsed_ms, e), 0

    elapsed_ms = int((time.monotonic() - start) * 1000)
    assert final_resp is not None
    soup = _maybe_soup(final_resp)
    row = _build_row(url, final_resp, hop_count, redirect_loop, elapsed_ms, soup)
    return row, final_resp.status_code


# ---------- fetch: async (spider mode) ----------

@dataclass
class FetchResult:
    row: dict                       # built row for the *original* URL
    internal_links: list[Link]
    external_links: list[Link]
    chain: list[str]                # ordered URLs traversed (first = original, last = final)
    final_status: int
    first_status: int = 0           # what the requested URL itself returned


async def async_fetch_one(client: httpx.AsyncClient, url: str,
                          headers: dict[str, str], allowed_registrable: str,
                          max_hops: int = 5) -> FetchResult:
    start = time.monotonic()
    current = url
    hop_count = 0
    chain: list[str] = [url]
    final_resp: Optional[httpx.Response] = None
    redirect_loop = False

    # Everything from the fetch through parsing is guarded. A URL is marked
    # `enqueued` before it gets here, so anything that escapes this function is
    # never retried and — unless it comes back as an error row — leaves no
    # trace at all in the output. Silent under-reporting is worse than a row
    # saying the fetch failed, so decode/parse errors are caught too, not just
    # httpx.HTTPError.
    first_status = 0
    try:
        while True:
            r = await client.get(current, headers=headers)
            if first_status == 0:
                first_status = r.status_code
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                hop_count += 1
                if hop_count > max_hops:
                    redirect_loop = True
                    final_resp = r
                    break
                current = str(httpx.URL(current).join(r.headers["location"]))
                chain.append(current)
                continue
            final_resp = r
            break

        elapsed_ms = int((time.monotonic() - start) * 1000)
        assert final_resp is not None
        soup = _maybe_soup(final_resp)
        row = _build_row(url, final_resp, hop_count, redirect_loop, elapsed_ms, soup)
        internal_links: list[Link] = []
        external_links: list[Link] = []
        if soup:
            all_links = extract_links(soup, str(final_resp.url), allowed_registrable)
            for l in all_links:
                (internal_links if l.is_internal else external_links).append(l)
        return FetchResult(
            row=row, internal_links=internal_links, external_links=external_links,
            chain=chain, final_status=final_resp.status_code,
            first_status=first_status,
        )
    except Exception as e:
        elapsed_ms = int((time.monotonic() - start) * 1000)
        row = _error_row(url, current, hop_count, elapsed_ms, e)
        return FetchResult(row=row, internal_links=[], external_links=[],
                           chain=chain, final_status=0,
                           first_status=first_status)


# ---------- host canonicalisation ----------

# One host should serve the site; every other scheme/host variant should 301 to
# it in a single hop. Two variants both answering 200 is duplicated content with
# no signal about which to rank, and it is invisible to a normal crawl because
# the crawler only ever requests the canonical form.

def _host_variants(canonical_host: str, path: str) -> list[tuple[str, str]]:
    """(url, variant label) for the four scheme x www combinations."""
    bare = canonical_host[4:] if canonical_host.startswith("www.") else canonical_host
    return [
        (f"http://{bare}{path}", "http, non-www"),
        (f"http://www.{bare}{path}", "http, www"),
        (f"https://{bare}{path}", "https, non-www"),
        (f"https://www.{bare}{path}", "https, www"),
    ]


def _host_canon_verdict(*, requested: str, expected: str, first_status: int,
                        hops: int, locations: list[str], final_url: str,
                        final_status: int) -> str:
    if first_status == 0:
        return "request failed"
    problems: list[str] = []
    is_canonical = normalise_url(requested) == normalise_url(expected)

    if final_status >= 400:
        problems.append(f"final URL returns {final_status}")
    if not is_canonical and hops == 0 and 200 <= first_status < 300:
        # The case the client template calls out: both variants answer 200.
        problems.append("returns 200 without redirecting "
                        "(duplicate content across host variants)")
    if first_status in (302, 303, 307):
        problems.append(f"temporary {first_status} (should be 301)")
    if any(":443" in loc or ":80/" in loc for loc in locations):
        problems.append("explicit :443 port in Location header")
    if hops > 1:
        problems.append(f"{hops}-hop chain (should be 1)")
    if (final_status < 400 and final_url
            and normalise_url(final_url) != normalise_url(expected)):
        problems.append(f"resolves to {final_url}, not the canonical host")
    return "; ".join(problems) if problems else "OK"


async def check_host_canonicalisation(
    seed: str, sample_paths: list[str], headers: dict[str, str], *,
    timeout: float = 15.0, max_hops: int = 5,
    log: Optional[logging.Logger] = None,
) -> list[dict]:
    """Probe every scheme/host variant of a few paths and judge the result.

    Deliberately does not use follow_redirects: the Location header is recorded
    verbatim so a malformed one (an explicit :443, a downgrade to http) is
    visible rather than silently resolved by the client.
    """
    p = urlparse(seed)
    canonical_host = p.hostname or ""
    if not canonical_host:
        return []
    scheme = p.scheme or "https"
    out: list[dict] = []

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for path in sample_paths:
            expected = f"{scheme}://{canonical_host}{path}"
            for url, variant in _host_variants(canonical_host, path):
                current, hops, locations = url, 0, []
                first_status = 0
                final_status = 0
                try:
                    while True:
                        r = await client.get(current, headers=headers)
                        if hops == 0:
                            first_status = r.status_code
                        loc = r.headers.get("location")
                        if r.status_code in (301, 302, 303, 307, 308) and loc:
                            hops += 1
                            if hops > max_hops:
                                final_status = r.status_code
                                break
                            locations.append(loc)
                            current = str(httpx.URL(current).join(loc))
                            continue
                        final_status = r.status_code
                        break
                except httpx.HTTPError as e:
                    if log:
                        log.debug("host-canon %s: %s", url, e)
                    out.append({
                        "requested": url, "variant": variant, "first_status": 0,
                        "hops": 0, "locations": f"(error: {type(e).__name__})",
                        "final_url": "", "final_status": 0,
                        "verdict": "request failed",
                    })
                    continue

                out.append({
                    "requested": url, "variant": variant,
                    "first_status": first_status, "hops": hops,
                    "locations": " > ".join(locations) if locations else "(none)",
                    "final_url": current, "final_status": final_status,
                    "verdict": _host_canon_verdict(
                        requested=url, expected=expected,
                        first_status=first_status, hops=hops,
                        locations=locations, final_url=current,
                        final_status=final_status),
                })

    if log:
        bad = sum(1 for r in out if r["verdict"] != "OK")
        log.info("Host canonicalisation: %d variant(s) checked, %d with issues",
                 len(out), bad)
    return out


# ---------- external HEAD check ----------

async def head_check_externals(
    external_targets: list[str], concurrency: int = 8, timeout: float = 10.0,
    log: Optional[logging.Logger] = None,
) -> dict[str, int]:
    if not external_targets:
        return {}
    sem = asyncio.Semaphore(concurrency)
    results: dict[str, int] = {}

    async def one(client: httpx.AsyncClient, u: str) -> None:
        async with sem:
            try:
                r = await client.head(u, timeout=timeout, follow_redirects=True)
                if r.status_code == 405:
                    r = await client.get(u, timeout=timeout, follow_redirects=True)
                results[u] = r.status_code
            except httpx.HTTPError:
                results[u] = 0

    async with httpx.AsyncClient() as client:
        await asyncio.gather(*(one(client, u) for u in external_targets))

    if log:
        broken = sum(1 for s in results.values() if s == 0 or s >= 400)
        log.info("External HEAD: %d checked, %d broken", len(results), broken)
    return results


# ---------- workbook output ----------

def write_workbook(rows: list[dict], output: Path, *,
                   internal_edges: Optional[list[dict]] = None,
                   external_edges: Optional[list[dict]] = None,
                   redirects: Optional[list[dict]] = None,
                   host_canonicalisation: Optional[list[dict]] = None) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "internal_all"
    ws.append(COLUMNS)
    for row in rows:
        ws.append([row.get(c, "") for c in COLUMNS])

    if internal_edges is not None:
        ws2 = wb.create_sheet("inlinks")
        ws2.append(INLINKS_COLUMNS)
        for e in internal_edges:
            ws2.append([
                e.get("source", ""),
                e.get("target", ""),
                e.get("anchor", ""),
                e.get("alt", ""),
                e.get("position", ""),
                e.get("rel", ""),
                "N" if e.get("nofollow") else "Y",
                "Yes" if e.get("is_image") else "No",
                e.get("css_path", ""),
            ])

    if external_edges is not None:
        ws3 = wb.create_sheet("outlinks_external")
        ws3.append(EXTERNAL_COLUMNS)
        for e in external_edges:
            ws3.append([
                e.get("source", ""),
                e.get("target", ""),
                e.get("anchor", ""),
                e.get("status_code", ""),
                e.get("rel", ""),
                e.get("position", ""),
                "N" if e.get("nofollow") else "Y",
                "Yes" if e.get("is_image") else "No",
                e.get("css_path", ""),
            ])

    if redirects is not None:
        ws4 = wb.create_sheet("redirects")
        ws4.append(REDIRECT_COLUMNS)
        for r in redirects:
            ws4.append([
                r.get("from_url", ""),
                r.get("first_status", ""),
                r.get("chain", ""),
                r.get("hop_count", 0),
                r.get("final_url", ""),
                r.get("final_status", ""),
            ])

    if host_canonicalisation:
        ws5 = wb.create_sheet("host_canonicalisation")
        ws5.append(HOST_CANON_COLUMNS)
        for r in host_canonicalisation:
            ws5.append([
                r.get("requested", ""),
                r.get("variant", ""),
                r.get("first_status", ""),
                r.get("hops", 0),
                r.get("locations", ""),
                r.get("final_url", ""),
                r.get("final_status", ""),
                r.get("verdict", ""),
            ])

    wb.save(output)


# ---------- checkpoint ----------

def load_checkpoint(path: Path) -> dict[str, dict]:
    done: dict[str, dict] = {}
    if not path.exists():
        return done
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            addr = obj.get("Address")
            if addr:
                done[addr] = obj
    return done


def append_checkpoint(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def append_jsonl(path: Path, obj: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


# ---------- sitemap ----------

def fetch_sitemap_urls(
    sitemap_url: str, client: httpx.Client, headers: dict[str, str],
    *, max_index_depth: int = 5, log: Optional[logging.Logger] = None,
) -> list[str]:
    """Fetch an XML sitemap (or sitemap-index) and return the expanded URL list.

    Follows nested <sitemapindex> entries up to max_index_depth. Preserves
    document order, de-duplicates across sibling sitemaps. Silently skips
    entries that fail to fetch or parse — a partial list is better than none."""
    seen: set[str] = set()
    ordered: list[str] = []
    visited_sitemaps: set[str] = set()

    def _fetch(url: str, depth: int) -> None:
        if url in visited_sitemaps or depth > max_index_depth:
            return
        visited_sitemaps.add(url)
        try:
            r = client.get(url, headers=headers, follow_redirects=True)
            r.raise_for_status()
        except httpx.HTTPError as e:
            if log:
                log.warning("Sitemap fetch failed for %s: %s", url, e)
            return

        try:
            soup = BeautifulSoup(r.content, "xml")
        except Exception as e:
            if log:
                log.warning("Sitemap parse failed for %s: %s", url, e)
            return

        if soup.find("sitemapindex"):
            for sm in soup.find_all("sitemap"):
                loc = sm.find("loc")
                if loc and loc.get_text(strip=True):
                    _fetch(loc.get_text(strip=True), depth + 1)
            return

        for u in soup.find_all("url"):
            loc = u.find("loc")
            if not loc:
                continue
            target = loc.get_text(strip=True)
            if not target or target in seen:
                continue
            seen.add(target)
            ordered.append(target)

    _fetch(sitemap_url, 0)
    if log:
        log.info("Sitemap: loaded %d URLs from %s (sitemaps visited: %d)",
                 len(ordered), sitemap_url, len(visited_sitemaps))
    return ordered


# ---------- spider ----------

def annotate_duplicates(rows: list[dict]) -> None:
    """Mark each row with Is Duplicate <X> (Y/N) and Duplicate <X> Group Size
    for Title, Meta Description, H1, Title+MD, Path+Query, Body. Empty values
    are not grouped (group size = 0, Is Duplicate = N)."""
    def _title(r: dict) -> str:
        return (r.get("Title 1") or "").strip()
    def _md(r: dict) -> str:
        return (r.get("Meta Description 1") or "").strip()
    def _h1(r: dict) -> str:
        return (r.get("H1-1") or "").strip()
    def _title_md(r: dict) -> str:
        t, m = _title(r), _md(r)
        return f"{t}||{m}" if t and m else ""
    def _pq(r: dict) -> str:
        return _path_query_key(r.get("Address") or "")
    def _body(r: dict) -> str:
        return (r.get("Body Content Hash") or "").strip()

    fields = [
        ("Title", _title),
        ("Meta Description", _md),
        ("H1", _h1),
        ("Title+MD", _title_md),
        ("Path+Query", _pq),
        ("Body", _body),
    ]
    for label, extract in fields:
        counts: dict[str, int] = {}
        keys: list[str] = []
        for row in rows:
            k = extract(row)
            keys.append(k)
            if k:
                counts[k] = counts.get(k, 0) + 1
        for row, k in zip(rows, keys):
            size = counts.get(k, 0) if k else 0
            row[f"Is Duplicate {label}"] = "Y" if size > 1 else "N"
            row[f"Duplicate {label} Group Size"] = size if size > 1 else 0


def annotate_graph(rows: dict[str, dict], internal_edges: list[dict],
                   external_edges: list[dict], redirect_map: dict[str, str],
                   incoming_canonicals: dict[str, set[str]],
                   redirect_targets: set[str]) -> None:
    """Compute all graph-derived columns on each row. Idempotent — overwrites."""
    status_by_url = {u: r.get("Status Code", 0) for u, r in rows.items()}

    def resolve(u: str) -> str:
        return redirect_map.get(u, u)

    distinct_inlinks: dict[str, set[str]] = {}
    distinct_outlinks: dict[str, set[str]] = {}
    for e in internal_edges:
        src = e["source"]
        tgt = resolve(e["target"])
        if src != tgt:
            distinct_inlinks.setdefault(tgt, set()).add(src)
            distinct_outlinks.setdefault(src, set()).add(tgt)

    distinct_externals: dict[str, set[str]] = {}
    ext_status_by_source: dict[str, list[Optional[int]]] = {}
    for e in external_edges:
        src = e["source"]
        tgt = e["target"]
        distinct_externals.setdefault(src, set()).add(tgt)
        s = e.get("status_code")
        ext_status_by_source.setdefault(src, []).append(s if isinstance(s, int) else None)

    for url, row in rows.items():
        in_set = distinct_inlinks.get(url, set())
        out_set = distinct_outlinks.get(url, set())
        ext_set = distinct_externals.get(url, set())
        row["No. Incoming Internal Links"] = len(in_set)
        row["No. Outgoing Internal Links"] = len(out_set)
        row["No. Outgoing External Links"] = len(ext_set)

        broken = 0
        for t in out_set:
            s = status_by_url.get(t)
            try:
                s_int = int(s) if s is not None else None
            except (TypeError, ValueError):
                s_int = None
            if s_int is None:
                continue
            if s_int == 0 or s_int >= 400:
                broken += 1
        for s in ext_status_by_source.get(url, []):
            if isinstance(s, int) and (s == 0 or s >= 400):
                broken += 1
        row["No. Broken Outgoing Links"] = broken

        row["No. Incoming Canonicals"] = len(incoming_canonicals.get(url, set()))

        source_val = row.get("URL Source", "")
        has_inlinks = bool(in_set)
        if source_val == "seed" or has_inlinks:
            row["Is Isolated"] = "N"
            row["Isolation Reason"] = ""
        elif url in redirect_targets:
            row["Is Isolated"] = "Y"
            row["Isolation Reason"] = "redirect-target-only"
        elif incoming_canonicals.get(url):
            row["Is Isolated"] = "Y"
            row["Isolation Reason"] = "canonical-target-only"
        else:
            row["Is Isolated"] = "Y"
            row["Isolation Reason"] = "orphan"


class RatePacer:
    """Paces requests across the whole spider worker pool.

    Workers claim a slot under the lock, then sleep outside it, so the crawl
    settles at `rate` req/s in aggregate regardless of --concurrency.
    """

    def __init__(self, rate: float) -> None:
        self._delay = 1.0 / rate if rate > 0 else 0.0
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def wait(self) -> None:
        if self._delay <= 0:
            return
        loop = asyncio.get_running_loop()
        async with self._lock:
            now = loop.time()
            slot = max(now, self._next_at)
            self._next_at = slot + self._delay
        if slot > now:
            await asyncio.sleep(slot - now)


async def spider_crawl(
    *, seeds: list[str], auth: AuthStrategy, headers: dict[str, str],
    timeout: float, max_hops: int, max_depth: int, max_pages: int,
    concurrency: int, rate: float, exclude_patterns: list[str], check_external: bool,
    external_concurrency: int, external_timeout: float,
    rows_jsonl: Path, edges_jsonl: Path, external_jsonl: Path,
    redirects_jsonl: Path, log: logging.Logger,
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    # Derive scope from first seed
    seed_host = urlparse(seeds[0]).hostname or ""
    allowed_registrable = registrable_host(seed_host)
    if not allowed_registrable:
        raise SystemExit(f"Cannot derive registrable domain from seed: {seeds[0]!r}")
    log.info("Scope: registrable domain = %s", allowed_registrable)
    exclude_res = [re.compile(p) for p in exclude_patterns]

    # Load checkpoints
    done_rows = load_checkpoint(rows_jsonl)
    done_edges = load_jsonl(edges_jsonl)
    done_externals = load_jsonl(external_jsonl)
    done_redirects = load_jsonl(redirects_jsonl)
    done_edges_by_source: dict[str, list[dict]] = {}
    done_externals_by_source: dict[str, list[dict]] = {}
    for e in done_edges:
        done_edges_by_source.setdefault(e["source"], []).append(e)
    for e in done_externals:
        done_externals_by_source.setdefault(e["source"], []).append(e)
    if done_rows or done_edges:
        log.info("Resuming: %d rows, %d internal edges, %d external edges, %d redirects",
                 len(done_rows), len(done_edges), len(done_externals), len(done_redirects))

    rows: dict[str, dict] = dict(done_rows)
    internal_edges: list[dict] = list(done_edges)
    external_edges: list[dict] = list(done_externals)
    redirect_records: list[dict] = list(done_redirects)

    redirect_map: dict[str, str] = {}
    redirect_targets: set[str] = set()
    for r in done_redirects:
        fu = r.get("from_url"); final = r.get("final_url_norm") or r.get("final_url")
        if fu and final and fu != final:
            redirect_map[fu] = final
            redirect_targets.add(final)

    incoming_canonicals: dict[str, set[str]] = {}
    # Rebuild incoming canonicals from rows on resume
    for u, row in done_rows.items():
        canon = row.get("Canonical Link Element 1") or ""
        if canon:
            canon_norm = normalise_frontier_url(canon)
            if canon_norm and canon_norm != u:
                incoming_canonicals.setdefault(canon_norm, set()).add(u)

    enqueued: set[str] = set(done_rows.keys())
    # Per-URL discovery metadata (source + parent + depth)
    discovery: dict[str, dict] = {}
    for u, row in done_rows.items():
        discovery[u] = {
            "source": row.get("URL Source", ""),
            "parent": row.get("First Parent URL", ""),
            "depth": row.get("Crawl Depth", 0),
        }

    frontier: asyncio.Queue[tuple[str, int]] = asyncio.Queue()

    seed_norms: list[str] = []
    for s in seeds:
        s_norm = normalise_frontier_url(s)
        if not s_norm:
            raise SystemExit(f"Invalid seed URL: {s!r}")
        if not same_site(urlparse(s).hostname or "", seed_host):
            raise SystemExit(f"Seed {s!r} is not on same site as first seed")
        seed_norms.append(s_norm)
        if s_norm not in enqueued:
            enqueued.add(s_norm)
            discovery[s_norm] = {"source": "seed", "parent": "", "depth": 0}
        await frontier.put((s_norm, 0))

    file_lock = asyncio.Lock()
    fetched_this_run = 0

    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, http2=False,
    ) as client:
        sem = asyncio.Semaphore(concurrency)
        pacer = RatePacer(rate)

        async def process(url: str, depth: int) -> None:
            nonlocal fetched_this_run
            if auth.expired():
                raise AuthExpired(
                    f"Auth ({auth.name}) expired mid-crawl at "
                    f"{auth.expires_at()} — {auth.reload_instructions()} "
                    f"and resume."
                )

            cache_hit = url in done_rows and url in done_edges_by_source
            if len(rows) >= max_pages and url not in rows and not cache_hit:
                return

            if cache_hit:
                if depth < max_depth:
                    for e in done_edges_by_source[url]:
                        if e.get("nofollow"):
                            continue
                        t = e["target"]
                        if t in enqueued:
                            continue
                        if not in_scope(t, allowed_registrable, exclude_res):
                            continue
                        enqueued.add(t)
                        discovery[t] = {
                            "source": e.get("position", "main-content"),
                            "parent": url, "depth": depth + 1,
                        }
                        await frontier.put((t, depth + 1))
                return

            await pacer.wait()
            async with sem:
                fr = await async_fetch_one(
                    client, url, headers, allowed_registrable,
                    max_hops=max_hops,
                )

            # Resolve final URL
            final_url_raw = fr.row.get("Final URL") or url
            final_norm = normalise_frontier_url(final_url_raw) or url

            # Redirect record
            if len(fr.chain) > 1 and final_norm != url:
                redirect_records.append({
                    "from_url": url,
                    "first_status": fr.first_status,
                    "chain": " > ".join(fr.chain),
                    "hop_count": len(fr.chain) - 1,
                    "final_url": final_url_raw,
                    "final_url_norm": final_norm,
                    "final_status": fr.row.get("Status Code", 0),
                })
                redirect_map[url] = final_norm
                redirect_targets.add(final_norm)

            # Key the row on final_norm; original goes only to redirects sheet
            if final_norm in rows:
                # Already discovered — don't overwrite, but still note redirect record
                async with file_lock:
                    if len(fr.chain) > 1 and final_norm != url:
                        append_jsonl(redirects_jsonl, redirect_records[-1])
                return

            row = fr.row
            row["Address"] = final_norm
            # Prefer the hyperlink-discovered source for final_norm if any,
            # otherwise fall back to the original URL's discovery source,
            # otherwise mark as 'redirect'.
            final_disc = discovery.get(final_norm) if final_norm != url else None
            if final_disc:
                disc = final_disc
                row["URL Source"] = disc.get("source", "main-content")
            elif url == final_norm:
                disc = discovery.get(url, {})
                row["URL Source"] = disc.get("source", "main-content")
            else:
                disc = discovery.get(url, {})
                row["URL Source"] = "redirect"
                if final_norm not in enqueued:
                    enqueued.add(final_norm)
                # This row IS the destination — its title, canonical and robots
                # all come from a 200 response at final_norm. The hops belong to
                # the URL that was requested, and that is already recorded in the
                # redirects sheet. Re-derive indexability with hop_count=0 so a
                # destination only ever linked via its redirecting form isn't
                # misreported as Non-Indexable/"Redirected".
                row["Redirect Hop Count"] = 0
                row["Indexability"], row["Indexability Status"] = compute_indexability(
                    row.get("Status Code", 0), 0,
                    row.get("Canonical Link Element 1", "") or "",
                    row.get("Final URL", final_norm) or final_norm,
                    row.get("Meta Robots 1", "") or "",
                    row.get("X-Robots-Tag 1", "") or "",
                )
            row["Crawl Depth"] = disc.get("depth", depth)
            row["First Parent URL"] = disc.get("parent", "")
            row["No. Query String Keys"] = query_key_count(final_norm)
            rows[final_norm] = row
            fetched_this_run += 1

            # Canonical aggregation
            canon = row.get("Canonical Link Element 1") or ""
            if canon:
                canon_norm = normalise_frontier_url(canon)
                if canon_norm and canon_norm != final_norm:
                    incoming_canonicals.setdefault(canon_norm, set()).add(final_norm)

            # Edges
            page_internal_edges = [
                {"source": final_norm, "target": l.target, "anchor": l.anchor,
                 "alt": l.alt, "position": l.position, "rel": l.rel,
                 "nofollow": l.nofollow, "is_image": l.is_image,
                 "css_path": l.css_path}
                for l in fr.internal_links
            ]
            page_external_edges = [
                {"source": final_norm, "target": l.target, "anchor": l.anchor,
                 "alt": l.alt, "position": l.position, "rel": l.rel,
                 "nofollow": l.nofollow, "is_image": l.is_image,
                 "css_path": l.css_path}
                for l in fr.external_links
            ]
            internal_edges.extend(page_internal_edges)
            external_edges.extend(page_external_edges)

            async with file_lock:
                append_checkpoint(rows_jsonl, row)
                for e in page_internal_edges:
                    append_jsonl(edges_jsonl, e)
                for e in page_external_edges:
                    append_jsonl(external_jsonl, e)
                if len(fr.chain) > 1 and final_norm != url:
                    append_jsonl(redirects_jsonl, redirect_records[-1])

            log.info(
                "[d=%d n=%d] %s %s  %sms  %s",
                row["Crawl Depth"], len(rows), row["Status Code"],
                row["Indexability"], row["Response Time (ms)"], final_norm,
            )

            if depth < max_depth and len(rows) < max_pages:
                for l in fr.internal_links:
                    if l.nofollow:
                        continue
                    if l.target in enqueued:
                        continue
                    if not in_scope(l.target, allowed_registrable, exclude_res):
                        continue
                    enqueued.add(l.target)
                    discovery[l.target] = {
                        "source": l.position, "parent": final_norm,
                        "depth": depth + 1,
                    }
                    await frontier.put((l.target, depth + 1))

        worker_exception: list[BaseException] = []

        async def record_failure(url: str, depth: int, exc: Exception) -> None:
            """Persist an error row for a URL whose processing raised.

            Backstop for anything async_fetch_one doesn't already convert into
            an error row. The URL is in `enqueued` by this point so it will
            never be retried; without a row it would vanish from the crawl with
            nothing in any output indicating a page was lost.
            """
            if url in rows:
                return
            disc = discovery.get(url, {})
            row = _error_row(url, url, 0, 0, exc)
            row["Crawl Depth"] = disc.get("depth", depth)
            row["URL Source"] = disc.get("source", "main-content")
            row["First Parent URL"] = disc.get("parent", "")
            rows[url] = row
            async with file_lock:
                append_checkpoint(rows_jsonl, row)

        async def worker() -> None:
            while True:
                url, depth = await frontier.get()
                try:
                    await process(url, depth)
                except AuthExpired as e:
                    if not worker_exception:
                        worker_exception.append(e)
                except Exception as e:
                    log.exception("worker error on %s", url)
                    try:
                        await record_failure(url, depth, e)
                    except Exception:
                        log.exception("could not record failure row for %s", url)
                finally:
                    frontier.task_done()

        workers = [asyncio.create_task(worker()) for _ in range(concurrency)]
        try:
            await frontier.join()
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

        if worker_exception:
            raise worker_exception[0]

    # Optional external HEAD check
    if check_external and external_edges:
        distinct_external = sorted({e["target"] for e in external_edges})
        log.info("HEAD-checking %d distinct external URLs (concurrency=%d, timeout=%.0fs)",
                 len(distinct_external), external_concurrency, external_timeout)
        ext_status = await head_check_externals(
            distinct_external, concurrency=external_concurrency,
            timeout=external_timeout, log=log,
        )
        for e in external_edges:
            e["status_code"] = ext_status.get(e["target"], "")

    annotate_graph(rows, internal_edges, external_edges, redirect_map,
                   incoming_canonicals, redirect_targets)
    log.info("Spider done: %d rows (%d fetched this run), %d internal edges, "
             "%d external edges, %d redirects",
             len(rows), fetched_this_run, len(internal_edges),
             len(external_edges), len(redirect_records))
    return list(rows.values()), internal_edges, external_edges, redirect_records


# ---------- mode runners ----------

def run_list_mode(args: argparse.Namespace, headers: dict[str, str],
                  log: logging.Logger) -> int:
    if not args.input or not args.input.exists():
        log.error("list mode requires --input pointing to a URL list file")
        return 2

    urls: list[str] = []
    for line in args.input.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)

    return _crawl_url_list(urls, args, headers, log, str(args.input))


def run_sitemap_mode(args: argparse.Namespace, headers: dict[str, str],
                     log: logging.Logger) -> int:
    if not args.sitemap:
        log.error("sitemap mode requires --sitemap URL")
        return 2

    with httpx.Client(timeout=args.timeout, follow_redirects=True, http2=False) as client:
        urls = fetch_sitemap_urls(args.sitemap, client, headers, log=log)

    if not urls:
        log.error("Sitemap %s yielded zero URLs — aborting", args.sitemap)
        return 2

    return _crawl_url_list(urls, args, headers, log, f"sitemap {args.sitemap}")


def _crawl_url_list(urls: list[str], args: argparse.Namespace,
                    headers: dict[str, str], log: logging.Logger,
                    source_label: str) -> int:
    checkpoint_path = args.checkpoint or Path(str(args.output) + ".jsonl")
    done = load_checkpoint(checkpoint_path)
    if done:
        log.info("Checkpoint found: %d URLs already crawled, will skip", len(done))

    # Dedupe while preserving order
    seen: set[str] = set()
    deduped: list[str] = []
    for u in urls:
        if u and u not in seen:
            deduped.append(u)
            seen.add(u)
    urls = deduped
    log.info("Loaded %d URLs from %s", len(urls), source_label)

    delay = 1.0 / args.rate if args.rate > 0 else 0.0
    last_request = 0.0

    client = httpx.Client(timeout=args.timeout, follow_redirects=False, http2=False)

    crawled = 0
    try:
        for i, url in enumerate(urls, 1):
            if url in done:
                continue

            wait = delay - (time.monotonic() - last_request)
            if wait > 0:
                time.sleep(wait)

            attempt = 0
            backoff = 2.0
            while True:
                last_request = time.monotonic()
                row, final_status = crawl_one(
                    client, url, headers, max_hops=args.max_hops,
                )
                if final_status == 429 and attempt < args.max_retries:
                    sleep_for = min(backoff, 60.0)
                    log.warning("[%d/%d] 429 retry in %.0fs  %s",
                                i, len(urls), sleep_for, url)
                    time.sleep(sleep_for)
                    backoff *= 2
                    attempt += 1
                    continue
                break

            append_checkpoint(checkpoint_path, row)
            done[url] = row
            crawled += 1
            log.info(
                "[%d/%d] %s %s  %sms  %s",
                i, len(urls), row["Status Code"], row["Indexability"],
                row["Response Time (ms)"], url,
            )
    except KeyboardInterrupt:
        log.warning("Interrupted - writing partial workbook from checkpoint")
    finally:
        client.close()

    ordered = [done[u] for u in urls if u in done]
    annotate_duplicates(ordered)
    write_workbook(ordered, args.output)
    log.info("Wrote %d rows to %s (crawled this run: %d, from cache: %d)",
             len(ordered), args.output, crawled, len(ordered) - crawled)
    return 0


def run_spider_mode(args: argparse.Namespace, auth: AuthStrategy,
                    headers: dict[str, str], log: logging.Logger) -> int:
    seeds = args.seed or []
    if not seeds:
        log.error("spider mode requires at least one --seed URL")
        return 2

    rows_jsonl = args.checkpoint or Path(str(args.output) + ".jsonl")
    edges_jsonl = args.edges_checkpoint or Path(str(args.output) + ".edges.jsonl")
    external_jsonl = Path(str(args.output) + ".external.jsonl")
    redirects_jsonl = Path(str(args.output) + ".redirects.jsonl")
    exclude = args.exclude if args.exclude else default_exclude_patterns(auth.name)

    log.info("Spider: seeds=%d max_depth=%d max_pages=%d concurrency=%d "
             "rate=%.2f/s check_external=%s",
             len(seeds), args.max_depth, args.max_pages, args.concurrency,
             args.rate, args.check_external)
    log.info("Exclude patterns: %s", exclude)

    try:
        rows_list, i_edges, e_edges, redirects = asyncio.run(spider_crawl(
            seeds=seeds, auth=auth, headers=headers, timeout=args.timeout,
            max_hops=args.max_hops, max_depth=args.max_depth,
            max_pages=args.max_pages, concurrency=args.concurrency,
            rate=args.rate,
            exclude_patterns=exclude, check_external=args.check_external,
            external_concurrency=args.external_concurrency,
            external_timeout=args.external_timeout,
            rows_jsonl=rows_jsonl, edges_jsonl=edges_jsonl,
            external_jsonl=external_jsonl, redirects_jsonl=redirects_jsonl,
            log=log,
        ))
    except AuthExpired as e:
        log.error("%s", e)
        log.error("Checkpoints preserved. Refresh auth and re-run to resume.")
        _rebuild_from_checkpoint(
            args.output, rows_jsonl, edges_jsonl, external_jsonl,
            redirects_jsonl, log,
        )
        return 3
    except KeyboardInterrupt:
        log.warning("Interrupted - rebuilding from checkpoint")
        _rebuild_from_checkpoint(
            args.output, rows_jsonl, edges_jsonl, external_jsonl,
            redirects_jsonl, log,
        )
        return 0

    annotate_duplicates(rows_list)

    host_canon: list[dict] = []
    if not args.no_host_check:
        # Root plus the two shallowest indexable HTML pages — enough to prove the
        # rule is applied site-wide rather than only on the homepage, which is a
        # common way for this to be half-configured.
        seed_path = urlparse(seeds[0]).path or "/"
        candidates = sorted(
            (r for r in rows_list
             if r.get("Indexability") == "Indexable"
             and "html" in str(r.get("Content Type", "")).lower()
             and (urlparse(r["Address"]).path or "/") != seed_path),
            key=lambda r: (r.get("Crawl Depth", 99), r["Address"]),
        )
        sample_paths = [seed_path] + [
            urlparse(r["Address"]).path or "/" for r in candidates[:2]
        ]
        log.info("Checking host canonicalisation on %d path(s): %s",
                 len(sample_paths), ", ".join(sample_paths))
        try:
            host_canon = asyncio.run(check_host_canonicalisation(
                seeds[0], sample_paths, headers,
                timeout=args.timeout, max_hops=args.max_hops, log=log,
            ))
        except Exception:
            log.exception("host canonicalisation check failed (crawl unaffected)")

    write_workbook(rows_list, args.output,
                   internal_edges=i_edges, external_edges=e_edges,
                   redirects=redirects, host_canonicalisation=host_canon)
    log.info("Wrote %d rows, %d internal edges, %d external edges, %d redirects to %s",
             len(rows_list), len(i_edges), len(e_edges), len(redirects), args.output)
    return 0


def _rebuild_from_checkpoint(
    output: Path, rows_jsonl: Path, edges_jsonl: Path,
    external_jsonl: Path, redirects_jsonl: Path, log: logging.Logger,
) -> None:
    done_rows = load_checkpoint(rows_jsonl)
    done_edges = load_jsonl(edges_jsonl)
    done_externals = load_jsonl(external_jsonl)
    done_redirects = load_jsonl(redirects_jsonl)
    redirect_map: dict[str, str] = {}
    redirect_targets: set[str] = set()
    for r in done_redirects:
        fu = r.get("from_url"); final = r.get("final_url_norm") or r.get("final_url")
        if fu and final and fu != final:
            redirect_map[fu] = final
            redirect_targets.add(final)
    incoming_canonicals: dict[str, set[str]] = {}
    for u, row in done_rows.items():
        canon = row.get("Canonical Link Element 1") or ""
        if canon:
            canon_norm = normalise_frontier_url(canon)
            if canon_norm and canon_norm != u:
                incoming_canonicals.setdefault(canon_norm, set()).add(u)
    annotate_graph(done_rows, done_edges, done_externals, redirect_map,
                   incoming_canonicals, redirect_targets)
    rows_list = list(done_rows.values())
    annotate_duplicates(rows_list)
    write_workbook(rows_list, output,
                   internal_edges=done_edges, external_edges=done_externals,
                   redirects=done_redirects)
    log.info("Rebuilt workbook from checkpoint: %d rows", len(done_rows))


# ---------- main ----------

DEFAULT_USER_AGENT = "SEO-Crawler-Template/1.0"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generic SEO crawler template (list / spider / sitemap)."
    )
    parser.add_argument("--mode", choices=["list", "spider", "sitemap"],
                        default="list",
                        help="list: crawl URL file. spider: BFS from --seed. "
                             "sitemap: fetch & expand --sitemap URL.")
    parser.add_argument("--auth", choices=["none", "shopify"], default="none",
                        help="Auth strategy. none: plain HTTP. "
                             "shopify: RFC 9421 signatures from Shopify admin "
                             "(reads SHOPIFY_SIGNATURE* env vars).")
    parser.add_argument("--storefront-password", default=None,
                        help="Password for a pre-launch/staging Shopify storefront "
                             "in Private mode (the /password gate). Signs in once and "
                             "carries the session cookie for the whole crawl. Composes "
                             "with --auth. Env: SHOPIFY_STOREFRONT_PASSWORD.")
    parser.add_argument("--input", type=Path,
                        help="URL list file (list mode)")
    parser.add_argument("--sitemap",
                        help="Sitemap URL (sitemap mode). Follows sitemap-index.")
    parser.add_argument("--seed", action="append", default=None,
                        help="Seed URL (spider mode; repeatable for multi-seed)")
    parser.add_argument("--output", required=True, type=Path,
                        help="Output .xlsx file")
    parser.add_argument("--user-agent", default=None,
                        help="User-Agent header. Overrides CRAWLER_USER_AGENT env.")
    parser.add_argument("--rate", type=float, default=1.0,
                        help="Requests per second, all modes (default 1.0). "
                             "In spider mode this caps the whole worker pool, "
                             "so it applies on top of --concurrency.")
    parser.add_argument("--checkpoint", type=Path, default=None,
                        help="Rows JSONL checkpoint (default: <output>.jsonl)")
    parser.add_argument("--edges-checkpoint", type=Path, default=None,
                        help="Edges JSONL (spider; default: <output>.edges.jsonl)")
    parser.add_argument("--timeout", type=float, default=30.0,
                        help="Request timeout seconds")
    parser.add_argument("--max-retries", type=int, default=3,
                        help="429 retry count (list/sitemap mode)")
    parser.add_argument("--max-hops", type=int, default=5,
                        help="Max redirect hops before marking Redirect loop")
    parser.add_argument("--max-depth", type=int, default=5,
                        help="Max BFS depth from seed (spider mode)")
    parser.add_argument("--max-pages", type=int, default=5000,
                        help="Max total pages to crawl (spider mode)")
    parser.add_argument("--concurrency", type=int, default=8,
                        help="Concurrent workers (spider mode)")
    parser.add_argument("--exclude", action="append", default=None,
                        help="Regex excluded from spider frontier (repeatable). "
                             "Any --exclude replaces the default exclude list "
                             "(which depends on --auth).")
    parser.add_argument("--no-host-check", action="store_true",
                        help="Skip the host-canonicalisation probe (spider mode). "
                             "The probe requests the http/https x www/non-www "
                             "variants of a few paths to check they all 301 to one "
                             "canonical host in a single hop.")
    parser.add_argument("--check-external", action="store_true",
                        help="HEAD-check external URLs after spider crawl")
    parser.add_argument("--external-concurrency", type=int, default=8,
                        help="Concurrent HEAD checks for externals")
    parser.add_argument("--external-timeout", type=float, default=10.0,
                        help="Per-URL timeout for external HEAD check")

    # ---- audit pipeline (Playwright render + 2026 JS-SEO checks) ----
    audit = parser.add_argument_group("audit (JS render + CWV + scoring)")
    audit.add_argument("--render", action="store_true",
                       help="Run a Playwright render pass after the crawl "
                            "to collect rendered DOM + Core Web Vitals + "
                            "run JS-SEO / a11y / best-practices checks.")
    audit.add_argument("--render-sample", type=int, default=20,
                       help="Max number of URLs to render (default 20). "
                            "Playwright is slow; keep this small.")
    audit.add_argument("--render-all", action="store_true",
                       help="Render every eligible URL (overrides --render-sample).")
    audit.add_argument("--render-concurrency", type=int, default=2,
                       help="Concurrent headless browser contexts (default 2).")
    audit.add_argument("--render-timeout", type=float, default=30.0,
                       help="Per-URL render timeout seconds (default 30).")
    audit.add_argument("--render-samples", type=int, default=None,
                       help="Render each URL N times and take median metrics + "
                            "majority-vote findings (Lighthouse-style variance "
                            "handling). Default 1; auto-bumps to 3 when --ci "
                            "is set unless explicitly overridden. "
                            "Cost is linear in N.")
    audit.add_argument("--render-desktop", action="store_true",
                       help="Use desktop preset instead of mobile (default: mobile "
                            "— Googlebot is mobile-first).")
    audit.add_argument("--report-html", type=Path, default=None,
                       help="Write a self-contained HTML audit report to this path.")
    audit.add_argument("--report-json", type=Path, default=None,
                       help="Write a JSON audit sidecar (for programmatic use).")
    audit.add_argument("--report-md", type=Path, default=None,
                       help="Write a Markdown audit summary (human-readable).")
    audit.add_argument("--report-csv", type=Path, default=None,
                       help="Write per-page metrics+scores as CSV (one row per URL).")
    audit.add_argument("--findings-csv", type=Path, default=None,
                       help="Write findings as CSV (one row per finding, long format).")
    audit.add_argument("--psi-key", default=None,
                       help="Google PageSpeed Insights API key. Enriches top "
                            "--psi-sample URLs with CrUX field data + the canonical "
                            "Lighthouse Performance score. See docs/google-apis.md "
                            "for quotas (25k/day free).")
    audit.add_argument("--psi-sample", type=int, default=10,
                       help="Number of URLs to enrich via PSI (default 10). "
                            "PSI is 10-30s/URL, keep sample small.")
    audit.add_argument("--crux-key", default=None,
                       help="Google CrUX API key. Bulk field data enrichment "
                            "(150/min free).")

    # ---- CI gate (exit 10 on failure; SiteOne convention) ----
    ci = parser.add_argument_group("ci gate")
    ci.add_argument("--ci", action="store_true",
                    help="Evaluate CI gate thresholds after the audit. "
                         "Exit code 10 on failure, 0 on pass, 1 on runtime error.")
    ci.add_argument("--ci-min-overall", type=int, default=0)
    ci.add_argument("--ci-min-performance", type=int, default=0)
    ci.add_argument("--ci-min-seo", type=int, default=0)
    ci.add_argument("--ci-min-security", type=int, default=0)
    ci.add_argument("--ci-min-accessibility", type=int, default=0)
    ci.add_argument("--ci-min-best-practices", type=int, default=0)
    ci.add_argument("--ci-max-critical", type=int, default=None)
    ci.add_argument("--ci-max-warnings", type=int, default=None)
    ci.add_argument("--ci-max-404s", type=int, default=None)
    ci.add_argument("--ci-max-5xxs", type=int, default=None)

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    log = logging.getLogger("crawler")

    auth = load_auth(args.auth)
    log.info("Auth: %s", auth.name)
    exp = auth.expires_at()
    if exp:
        remaining = (exp - datetime.now(tz=timezone.utc)).total_seconds()
        log.info("Credential valid until %s UTC (%.0f min remaining)",
                 exp.isoformat(), remaining / 60)

    headers = dict(auth.request_headers())
    user_agent = args.user_agent or os.getenv("CRAWLER_USER_AGENT") or DEFAULT_USER_AGENT
    headers.setdefault("User-Agent", user_agent)
    headers.setdefault(
        "Accept",
        "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    )
    headers.setdefault("Accept-Language",
                       os.getenv("CRAWLER_ACCEPT_LANGUAGE", "en-GB,en;q=0.9"))

    storefront_pw = args.storefront_password or os.getenv("SHOPIFY_STOREFRONT_PASSWORD")
    if storefront_pw:
        base = storefront_base_url(args)
        if not base:
            raise SystemExit("--storefront-password needs --seed, --sitemap or --input "
                             "to know which store to sign in to.")
        cookie = storefront_login(base, storefront_pw, headers, timeout=args.timeout)
        if cookie:
            headers["Cookie"] = (f"{headers['Cookie']}; {cookie}"
                                 if headers.get("Cookie") else cookie)
            log.info("Storefront password accepted for %s", urlparse(base).netloc)
        else:
            log.info("%s has no password gate; --storefront-password not needed",
                     urlparse(base).netloc)

    if args.mode == "list":
        exit_code = run_list_mode(args, headers, log)
    elif args.mode == "sitemap":
        exit_code = run_sitemap_mode(args, headers, log)
    else:
        exit_code = run_spider_mode(args, auth, headers, log)

    # Audit pipeline (Playwright render + scoring + reports + CI gate).
    # Runs only when the crawl succeeded and --render (or a report flag) is set.
    if exit_code == 0 and (args.render or args.report_html or args.report_json
                            or args.report_md or args.report_csv or args.findings_csv
                            or args.ci or args.psi_key):
        audit_exit = _run_audit_pipeline(args, headers, log)
        if audit_exit != 0:
            return audit_exit
    return exit_code


def _run_audit_pipeline(args: argparse.Namespace, headers: dict[str, str],
                        log: logging.Logger) -> int:
    """Post-crawl: re-render eligible URLs, score, write reports, CI-gate."""
    from seo_crawler import orchestrator, cigate as cg

    # Load rows from the checkpoint the crawl just wrote.
    checkpoint_path = args.checkpoint or Path(str(args.output) + ".jsonl")
    rows_by_url = load_checkpoint(checkpoint_path)
    rows = list(rows_by_url.values())
    if not rows:
        log.warning("Audit: no rows in checkpoint, skipping audit pipeline")
        return 0

    site = ""
    for r in rows:
        addr = r.get("Address") or ""
        if addr:
            p = urlparse(addr)
            if p.hostname:
                site = f"{p.scheme}://{p.hostname}"
                break

    thresholds = None
    if args.ci:
        thresholds = cg.GateThresholds(
            min_overall=args.ci_min_overall,
            min_performance=args.ci_min_performance,
            min_seo=args.ci_min_seo,
            min_security=args.ci_min_security,
            min_accessibility=args.ci_min_accessibility,
            min_best_practices=args.ci_min_best_practices,
            max_critical=args.ci_max_critical,
            max_warnings=args.ci_max_warnings,
            max_404s=args.ci_max_404s,
            max_5xxs=args.ci_max_5xxs,
        )

    # Multi-sample default: 3 when CI is on, 1 otherwise. User-supplied value
    # always wins (including explicitly setting --render-samples 1 with --ci).
    if args.render_samples is not None:
        render_samples = max(1, args.render_samples)
    elif args.ci:
        render_samples = 3
        log.info("Audit: --ci enabled, defaulting --render-samples=3 for "
                 "stable DOM-based findings (override with --render-samples 1)")
    else:
        render_samples = 1

    cfg = orchestrator.AuditConfig(
        site=site,
        render_sample=args.render_sample,
        render_all=args.render_all,
        render_concurrency=args.render_concurrency,
        render_timeout_ms=int(args.render_timeout * 1000),
        render_mobile=not args.render_desktop,
        render_samples=render_samples,
        extra_headers=dict(headers),
        psi_api_key=args.psi_key or "",
        psi_sample=args.psi_sample,
        crux_api_key=args.crux_key or "",
        report_html_path=args.report_html,
        report_json_path=args.report_json,
        report_md_path=args.report_md,
        report_csv_path=args.report_csv,
        findings_csv_path=args.findings_csv,
        ci_thresholds=thresholds,
    )

    log.info("Audit: rendering up to %d URLs × %d sample(s) (concurrency=%d, preset=%s)",
             len(rows) if args.render_all else args.render_sample,
             render_samples,
             args.render_concurrency,
             "desktop" if args.render_desktop else "mobile")

    try:
        site_audit, gate = orchestrator.run_audit(rows, cfg)
    except Exception:
        log.exception("Audit pipeline failed")
        return 1

    log.info("Audit: %d pages scored · overall=%d · perf=%d · seo=%d · "
             "sec=%d · a11y=%d · bp=%d",
             len(site_audit.pages),
             site_audit.overall_score(),
             site_audit.overall_scores().get("performance", 0),
             site_audit.overall_scores().get("seo", 0),
             site_audit.overall_scores().get("security", 0),
             site_audit.overall_scores().get("accessibility", 0),
             site_audit.overall_scores().get("best_practices", 0))

    if gate is not None:
        log.info(cg.format_result(gate))
        if not gate.passed:
            return gate.exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main())
