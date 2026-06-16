"""Raw-vs-rendered diff and 2026 JS-SEO checks.

Takes the static-HTML fetch (pre-JS) and the Playwright-rendered DOM
(post-JS) and emits findings that map to the failure modes Google's docs
call out:

  soft-404              200 OK but rendered content signals "not found"
  link-delta            internal links only discoverable after JS
  canonical-mismatch    JS-injected canonical differs from raw
  robots-mismatch       JS-injected meta robots (noindex) after 200
  title-injected-late   title/meta-desc missing in raw, present rendered
  fragment-routes       <a href="#/..."> navigation, not History API
  render-pattern        classify SSR / SSG / CSR / Rehydration / Static
  hydration-markers     which framework: Next/Nuxt/Remix/Astro/etc.
  lazy-above-fold       loading="lazy" on viewport-visible images
  shadow-dom-content    attachShadow/custom-element content with no <slot>
  hydration-cost        JS bytes shipped (proxy for TBT exposure)
  blocked-critical      failed requests for JS/CSS critical to render

Every check is a pure function over (raw_soup, rendered_soup, metrics,
final_url). No network I/O, no state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse, urljoin

from bs4 import BeautifulSoup


# ---------- finding model ----------

SEVERITY_CRITICAL = "critical"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"


@dataclass
class Finding:
    code: str
    severity: str
    message: str
    detail: str = ""
    category: str = "seo"   # seo | perf | a11y | sec | bp


# ---------- helpers ----------

_SOFT_404_TITLE_PATTERNS = re.compile(
    r"\b(404|not found|page (not found|doesn'?t exist)|no longer available|"
    r"no such (page|product)|sorry.+can'?t find)\b",
    re.I,
)

_SOFT_404_BODY_PATTERNS = re.compile(
    r"\b(page you (?:were )?looking for|might have been removed|"
    r"404 error|this page (?:doesn'?t|does not) exist)\b",
    re.I,
)


def _title(soup: Optional[BeautifulSoup]) -> str:
    if not soup:
        return ""
    t = soup.find("title")
    return (t.get_text(strip=True) if t else "") or ""


def _meta(soup: Optional[BeautifulSoup], name: str) -> str:
    if not soup:
        return ""
    m = soup.find("meta", attrs={"name": re.compile(f"^{name}$", re.I)})
    return ((m.get("content") or "").strip() if m else "")


def _canonical(soup: Optional[BeautifulSoup]) -> str:
    if not soup:
        return ""
    for link in soup.find_all("link"):
        rel = link.get("rel") or []
        rel_list = rel.split() if isinstance(rel, str) else list(rel)
        if any(r.lower() == "canonical" for r in rel_list):
            return (link.get("href") or "").strip()
    return ""


def _visible_text_length(soup: Optional[BeautifulSoup]) -> int:
    if not soup:
        return 0
    body = soup.body or soup
    clone = BeautifulSoup(str(body), "lxml")
    for tag in clone(["script", "style", "noscript", "template"]):
        tag.decompose()
    return len(" ".join(clone.get_text(" ", strip=True).split()))


def _norm_url(u: str) -> str:
    if not u:
        return ""
    try:
        p = urlparse(u)
    except Exception:
        return u.strip()
    path = p.path or "/"
    if path.endswith("/") and path != "/":
        path = path[:-1]
    return f"{p.scheme.lower()}://{(p.netloc or '').lower()}{path}" + (f"?{p.query}" if p.query else "")


# ---------- framework / pattern detection ----------

# Ordered by specificity. First match wins for reporting; we also return all.
_HYDRATION_SIGNATURES: list[tuple[str, str]] = [
    ("Next.js",    r'<script\s+[^>]*id=["\']__NEXT_DATA__["\']'),
    ("Nuxt",       r'window\.__NUXT__|<div\s+[^>]*id=["\']__nuxt["\']'),
    ("SvelteKit",  r'<div\s+[^>]*id=["\']svelte["\']|__sveltekit_'),
    ("Gatsby",     r'<div\s+[^>]*id=["\']___gatsby["\']|window\.___gatsby'),
    ("Remix",      r'window\.__remixContext|__remixManifest'),
    ("Astro",      r'<astro-island\b|astro:'),
    ("Qwik",       r'q:container=|q:base='),
    ("Angular",    r'\sng-version=["\']'),
    ("Vue SSR",    r'data-server-rendered=["\']true["\']'),
    ("React",      r'data-reactroot|data-react-helmet'),
    ("Solid",      r'<template\s+[^>]*id=["\']solid["\']'),
]


def detect_hydration_frameworks(raw_html: str) -> list[str]:
    hits = []
    for name, pat in _HYDRATION_SIGNATURES:
        if re.search(pat, raw_html, re.I):
            hits.append(name)
    return hits


def classify_render_pattern(raw_html: str, rendered_html: str) -> str:
    """Return one of: SSR-Hydrate | SSR/SSG | CSR | Static.

    SSR-Hydrate and CSR require a hydration marker. The SSR vs SSG split
    can't be made from a single request (TTFB variance test needed), so they
    share a bucket. Static = no framework markers and low rendered delta.
    """
    raw_soup = BeautifulSoup(raw_html or "", "lxml")
    rendered_soup = BeautifulSoup(rendered_html or "", "lxml")
    raw_len = _visible_text_length(raw_soup)
    rendered_len = _visible_text_length(rendered_soup)
    frameworks = detect_hydration_frameworks(raw_html or "")

    has_framework = bool(frameworks)
    # "Substantial" content threshold: 400 visible chars. Empirically separates
    # a minimal SPA shell from a server-rendered page.
    raw_substantial = raw_len >= 400

    # Framework + empty raw body → CSR regardless of how much the render
    # added; Framework + substantial raw body → rehydration.
    if has_framework:
        return "SSR-Hydrate" if raw_substantial else "CSR"
    if raw_substantial and rendered_len <= raw_len * 1.2:
        return "Static"
    if not raw_substantial and rendered_len >= 400:
        return "CSR"
    return "SSR/SSG"


# ---------- individual checks ----------

def check_soft_404(rendered_soup: Optional[BeautifulSoup], status: int,
                   final_url: str) -> Optional[Finding]:
    if status != 200 or rendered_soup is None:
        return None
    title = _title(rendered_soup)
    h1 = rendered_soup.find("h1")
    h1_text = (h1.get_text(" ", strip=True) if h1 else "")
    body_text = (rendered_soup.body.get_text(" ", strip=True)[:2000]
                 if rendered_soup.body else "")
    hits = []
    if _SOFT_404_TITLE_PATTERNS.search(title):
        hits.append(f"title='{title[:80]}'")
    if _SOFT_404_TITLE_PATTERNS.search(h1_text):
        hits.append(f"h1='{h1_text[:80]}'")
    if _SOFT_404_BODY_PATTERNS.search(body_text):
        hits.append("body copy matches")
    if not hits:
        return None
    return Finding(
        code="soft-404",
        severity=SEVERITY_CRITICAL,
        message="200 OK but rendered content looks like a 404",
        detail="; ".join(hits),
        category="seo",
    )


def check_link_delta(raw_links: set[str], rendered_soup: Optional[BeautifulSoup],
                     base_url: str, allowed_registrable: Optional[str] = None
                     ) -> tuple[set[str], Optional[Finding]]:
    """Return (links_only_in_rendered, optional warning finding).

    Links discoverable only after JS aren't fatal — Googlebot's second-wave
    render will find them — but high counts indicate the page depends on JS
    for discovery and is slow to index.
    """
    rendered_links: set[str] = set()
    if rendered_soup is not None:
        for a in rendered_soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(
                    ("javascript:", "mailto:", "tel:", "#", "data:")):
                continue
            try:
                abs_url = urljoin(base_url, href)
            except Exception:
                continue
            p = urlparse(abs_url)
            if p.scheme not in ("http", "https"):
                continue
            if allowed_registrable is not None:
                host = p.hostname or ""
                # crude registrable check (avoid tldextract dep here)
                if not (host == allowed_registrable or
                        host.endswith("." + allowed_registrable)):
                    continue
            rendered_links.add(_norm_url(abs_url))
    raw_norm = {_norm_url(u) for u in raw_links}
    only_rendered = rendered_links - raw_norm
    finding: Optional[Finding] = None
    if len(only_rendered) >= 10:
        finding = Finding(
            code="link-delta",
            severity=SEVERITY_WARNING,
            message=f"{len(only_rendered)} internal links only appear after JS",
            detail=", ".join(sorted(only_rendered)[:5]) + (" …" if len(only_rendered) > 5 else ""),
            category="seo",
        )
    return only_rendered, finding


def check_canonical_mismatch(raw_soup: Optional[BeautifulSoup],
                             rendered_soup: Optional[BeautifulSoup]
                             ) -> Optional[Finding]:
    raw_c = _canonical(raw_soup)
    rendered_c = _canonical(rendered_soup)
    if raw_c and rendered_c and _norm_url(raw_c) != _norm_url(rendered_c):
        return Finding(
            code="canonical-mismatch",
            severity=SEVERITY_CRITICAL,
            message="Canonical URL changes after JS execution",
            detail=f"raw={raw_c} rendered={rendered_c}",
            category="seo",
        )
    if not raw_c and rendered_c:
        return Finding(
            code="canonical-injected-late",
            severity=SEVERITY_WARNING,
            message="Canonical URL only present after JS",
            detail=f"rendered={rendered_c}",
            category="seo",
        )
    return None


def check_robots_mismatch(raw_soup: Optional[BeautifulSoup],
                          rendered_soup: Optional[BeautifulSoup]
                          ) -> Optional[Finding]:
    raw_r = _meta(raw_soup, "robots").lower()
    rendered_r = _meta(rendered_soup, "robots").lower()
    raw_noindex = "noindex" in raw_r
    rendered_noindex = "noindex" in rendered_r
    if rendered_noindex and not raw_noindex:
        return Finding(
            code="robots-injected-noindex",
            severity=SEVERITY_CRITICAL,
            message="noindex injected by JavaScript after initial 200 response",
            detail=f"rendered meta robots='{rendered_r}'",
            category="seo",
        )
    if raw_noindex and not rendered_noindex:
        return Finding(
            code="robots-stripped",
            severity=SEVERITY_WARNING,
            message="Raw HTML had noindex but rendered DOM does not",
            detail=f"raw='{raw_r}' rendered='{rendered_r}'",
            category="seo",
        )
    return None


def check_title_meta_injection(raw_soup: Optional[BeautifulSoup],
                               rendered_soup: Optional[BeautifulSoup]
                               ) -> list[Finding]:
    out: list[Finding] = []
    if not rendered_soup:
        return out
    raw_t = _title(raw_soup)
    rendered_t = _title(rendered_soup)
    if not raw_t and rendered_t:
        out.append(Finding(
            code="title-injected-late",
            severity=SEVERITY_WARNING,
            message="Title only present after JS execution",
            detail=f"rendered title='{rendered_t[:120]}'",
            category="seo",
        ))
    raw_d = _meta(raw_soup, "description")
    rendered_d = _meta(rendered_soup, "description")
    if not raw_d and rendered_d:
        out.append(Finding(
            code="meta-desc-injected-late",
            severity=SEVERITY_WARNING,
            message="Meta description only present after JS execution",
            detail="",
            category="seo",
        ))
    return out


def check_fragment_routes(soup: Optional[BeautifulSoup]) -> Optional[Finding]:
    if not soup:
        return None
    hits = []
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if href.startswith("#/") or re.match(r"^#\w+/", href):
            hits.append(href[:80])
        if len(hits) >= 10:
            break
    if not hits:
        return None
    return Finding(
        code="fragment-routes",
        severity=SEVERITY_CRITICAL,
        message=f"{len(hits)}+ fragment-based route links (use History API instead)",
        detail=", ".join(hits[:5]),
        category="seo",
    )


def check_lazy_above_fold(soup: Optional[BeautifulSoup]) -> Optional[Finding]:
    """Flag loading="lazy" on the first N images — above-the-fold lazy-load
    delays LCP."""
    if not soup:
        return None
    imgs = soup.find_all("img")
    if not imgs:
        return None
    bad = []
    for img in imgs[:3]:  # first three are almost always above the fold
        loading = (img.get("loading") or "").lower()
        if loading == "lazy":
            src = (img.get("src") or img.get("data-src") or "")[:80]
            bad.append(src or "[no src]")
    if not bad:
        return None
    return Finding(
        code="lazy-above-fold",
        severity=SEVERITY_WARNING,
        message=f"{len(bad)} above-the-fold image(s) use loading=\"lazy\" (delays LCP)",
        detail=", ".join(bad),
        category="perf",
    )


def check_hydration_cost(js_bytes: int) -> Optional[Finding]:
    """Heuristic thresholds from HTTPArchive median (≈600 KB JS transfer). Over
    1 MB transfer is a TBT risk even before Lighthouse lab results come in."""
    if js_bytes <= 0:
        return None
    mb = js_bytes / (1024 * 1024)
    if mb >= 1.5:
        return Finding(
            code="hydration-cost-high",
            severity=SEVERITY_WARNING,
            message=f"{mb:.1f} MB of JavaScript shipped (high TBT/INP risk)",
            detail=f"{js_bytes:,} bytes",
            category="perf",
        )
    if mb >= 1.0:
        return Finding(
            code="hydration-cost-medium",
            severity=SEVERITY_INFO,
            message=f"{mb:.1f} MB of JavaScript shipped (elevated TBT/INP risk)",
            detail=f"{js_bytes:,} bytes",
            category="perf",
        )
    return None


def check_failed_critical_requests(failed: list[dict]) -> Optional[Finding]:
    critical = [f for f in failed
                if f.get("resource_type") in ("script", "stylesheet", "document")]
    if not critical:
        return None
    return Finding(
        code="blocked-critical",
        severity=SEVERITY_CRITICAL,
        message=f"{len(critical)} critical resource(s) failed to load",
        detail="; ".join(f["url"][:100] for f in critical[:3]),
        category="perf",
    )


# ---------- aggregate runner ----------

def run_all_checks(
    *,
    raw_html: str,
    rendered_html: str,
    raw_links: set[str],
    base_url: str,
    status: int,
    final_url: str,
    js_bytes: int,
    failed_requests: list[dict],
    allowed_registrable: Optional[str] = None,
) -> tuple[list[Finding], dict]:
    """Run all diff checks. Returns (findings, summary).

    Summary keys:
      render_pattern       classification string
      frameworks           list of detected framework names
      link_delta_count     count of links only present after JS
      raw_text_len         raw visible text length
      rendered_text_len    rendered visible text length
    """
    raw_soup = BeautifulSoup(raw_html or "", "lxml") if raw_html else None
    rendered_soup = (BeautifulSoup(rendered_html or "", "lxml")
                     if rendered_html else None)

    findings: list[Finding] = []

    f = check_soft_404(rendered_soup, status, final_url)
    if f: findings.append(f)

    only_rendered, f = check_link_delta(raw_links, rendered_soup, base_url,
                                        allowed_registrable)
    if f: findings.append(f)

    f = check_canonical_mismatch(raw_soup, rendered_soup)
    if f: findings.append(f)

    f = check_robots_mismatch(raw_soup, rendered_soup)
    if f: findings.append(f)

    findings.extend(check_title_meta_injection(raw_soup, rendered_soup))

    f = check_fragment_routes(rendered_soup)
    if f: findings.append(f)

    f = check_lazy_above_fold(rendered_soup)
    if f: findings.append(f)

    f = check_hydration_cost(js_bytes)
    if f: findings.append(f)

    f = check_failed_critical_requests(failed_requests)
    if f: findings.append(f)

    pattern = classify_render_pattern(raw_html or "", rendered_html or "")
    frameworks = detect_hydration_frameworks(raw_html or "")
    summary = {
        "render_pattern": pattern,
        "frameworks": frameworks,
        "link_delta_count": len(only_rendered),
        "raw_text_len": _visible_text_length(raw_soup),
        "rendered_text_len": _visible_text_length(rendered_soup),
    }
    return findings, summary
