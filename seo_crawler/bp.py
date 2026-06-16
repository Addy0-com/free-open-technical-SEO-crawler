"""Best-practices and security-header checks.

Emits findings in categories "bp" (best practices) and "sec" (security).
Pure BeautifulSoup + response-header inspection; no network I/O.
"""

from __future__ import annotations

import re
from typing import Optional

from bs4 import BeautifulSoup, Tag

from .jsseo import Finding, SEVERITY_CRITICAL, SEVERITY_WARNING, SEVERITY_INFO


# ---------- DOM size & depth (Lighthouse thresholds) ----------

# Lighthouse "Avoid an excessive DOM size": warn > 1,400, fail > 3,000.
DOM_NODES_WARN = 1_400
DOM_NODES_FAIL = 3_000
# Deepest path in the DOM tree. >32 per Lighthouse.
DOM_DEPTH_WARN = 32


def _count_and_depth(root: Tag) -> tuple[int, int]:
    count = 0
    max_depth = 0
    stack: list[tuple[Tag, int]] = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, Tag):
            count += 1
            if depth > max_depth:
                max_depth = depth
            for child in node.children:
                if isinstance(child, Tag):
                    stack.append((child, depth + 1))
    return count, max_depth


def check_dom_size(soup: BeautifulSoup) -> list[Finding]:
    findings: list[Finding] = []
    body = soup.body
    if not body:
        return findings
    count, depth = _count_and_depth(body)
    if count >= DOM_NODES_FAIL:
        findings.append(Finding(
            code="dom-too-large",
            severity=SEVERITY_CRITICAL,
            message=f"DOM has {count} nodes (>={DOM_NODES_FAIL} severely hurts performance)",
            category="bp",
        ))
    elif count >= DOM_NODES_WARN:
        findings.append(Finding(
            code="dom-large",
            severity=SEVERITY_WARNING,
            message=f"DOM has {count} nodes (>={DOM_NODES_WARN} is excessive)",
            category="bp",
        ))
    if depth >= DOM_DEPTH_WARN:
        findings.append(Finding(
            code="dom-deep",
            severity=SEVERITY_WARNING,
            message=f"DOM depth is {depth} (>={DOM_DEPTH_WARN} is excessive)",
            category="bp",
        ))
    return findings


# ---------- render-blocking scripts ----------

def check_render_blocking(soup: BeautifulSoup) -> Optional[Finding]:
    head = soup.head
    if not head:
        return None
    bad = []
    for s in head.find_all("script"):
        if s.get("src") and not (s.get("async") is not None or
                                 s.get("defer") is not None or
                                 (s.get("type") or "").lower() == "module"):
            bad.append((s.get("src") or "")[:80])
    if not bad:
        return None
    severity = SEVERITY_CRITICAL if len(bad) >= 3 else SEVERITY_WARNING
    return Finding(
        code="render-blocking-script",
        severity=severity,
        message=f"{len(bad)} render-blocking script(s) in <head>",
        detail=", ".join(bad[:3]),
        category="bp",
    )


# ---------- deprecated / anti-pattern tags ----------

_DEPRECATED_TAGS = {"font", "center", "marquee", "blink", "big", "strike"}


def check_deprecated_tags(soup: BeautifulSoup) -> Optional[Finding]:
    hits = {}
    for t in _DEPRECATED_TAGS:
        found = soup.find_all(t)
        if found:
            hits[t] = len(found)
    if not hits:
        return None
    return Finding(
        code="deprecated-html",
        severity=SEVERITY_WARNING,
        message=f"Deprecated HTML tags used: {', '.join(hits.keys())}",
        category="bp",
    )


# ---------- target=_blank without rel=noopener ----------

def check_target_blank_noopener(soup: BeautifulSoup) -> Optional[Finding]:
    bad = 0
    for a in soup.find_all("a", href=True):
        if (a.get("target") or "").lower() != "_blank":
            continue
        rel = a.get("rel") or []
        rel_list = rel.split() if isinstance(rel, str) else list(rel)
        rel_lc = [r.lower() for r in rel_list]
        if "noopener" not in rel_lc and "noreferrer" not in rel_lc:
            bad += 1
    if bad == 0:
        return None
    return Finding(
        code="target-blank-noopener",
        severity=SEVERITY_WARNING,
        message=f"{bad} target=\"_blank\" link(s) without rel=\"noopener\"",
        category="sec",
    )


# ---------- charset / viewport ----------

def check_charset(soup: BeautifulSoup) -> Optional[Finding]:
    head = soup.head
    if not head:
        return None
    if head.find("meta", attrs={"charset": True}):
        return None
    ct = head.find("meta", attrs={"http-equiv": re.compile(r"^content-type$", re.I)})
    if ct and "charset" in (ct.get("content") or "").lower():
        return None
    return Finding(
        code="no-charset",
        severity=SEVERITY_WARNING,
        message="No <meta charset> declared",
        category="bp",
    )


def check_viewport(soup: BeautifulSoup) -> Optional[Finding]:
    mv = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    if mv and (mv.get("content") or "").strip():
        return None
    return Finding(
        code="no-viewport",
        severity=SEVERITY_CRITICAL,
        message="No <meta name=\"viewport\"> — page won't adapt to mobile",
        category="bp",
    )


# ---------- image best practices ----------

def check_image_dimensions(soup: BeautifulSoup) -> Optional[Finding]:
    """width + height attrs prevent CLS. Missing on >half of images is a flag."""
    imgs = soup.find_all("img")
    if len(imgs) < 3:
        return None
    missing = sum(1 for img in imgs if not (img.get("width") and img.get("height")))
    if missing < len(imgs) / 2:
        return None
    return Finding(
        code="img-no-dimensions",
        severity=SEVERITY_WARNING,
        message=f"{missing}/{len(imgs)} images missing width/height (CLS risk)",
        category="bp",
    )


def check_modern_image_format(soup: BeautifulSoup) -> Optional[Finding]:
    """Count images served as jpg/png with no <picture> fallback to webp/avif.
    Not a hard rule, just surfaces an optimisation opportunity."""
    legacy = 0
    total = 0
    for img in soup.find_all("img"):
        src = (img.get("src") or "").lower()
        if not src:
            continue
        total += 1
        if re.search(r"\.(jpe?g|png)(\?|$)", src):
            # Check if wrapped in <picture> with a modern <source>.
            parent = img.parent
            if parent and parent.name == "picture":
                has_modern = any(
                    re.search(r"\.(webp|avif)(\?|$)", (s.get("srcset") or "").lower())
                    for s in parent.find_all("source")
                )
                if has_modern:
                    continue
            legacy += 1
    if total == 0 or legacy < 5:
        return None
    return Finding(
        code="legacy-image-format",
        severity=SEVERITY_INFO,
        message=f"{legacy} images use JPEG/PNG without WebP/AVIF fallback",
        category="bp",
    )


# ---------- security headers ----------

def check_security_headers(headers: dict[str, str]) -> list[Finding]:
    """Takes the raw response headers (case-insensitive dict-like)."""
    findings: list[Finding] = []
    h = {k.lower(): v for k, v in (headers or {}).items()}

    csp = h.get("content-security-policy", "")
    if not csp:
        findings.append(Finding(
            code="no-csp",
            severity=SEVERITY_WARNING,
            message="No Content-Security-Policy header",
            category="sec",
        ))
    elif "unsafe-inline" in csp.lower() and "script-src" in csp.lower():
        findings.append(Finding(
            code="csp-unsafe-inline",
            severity=SEVERITY_INFO,
            message="CSP allows 'unsafe-inline' for scripts",
            category="sec",
        ))

    if not h.get("x-frame-options") and "frame-ancestors" not in csp.lower():
        findings.append(Finding(
            code="no-clickjack-protection",
            severity=SEVERITY_WARNING,
            message="No X-Frame-Options and no CSP frame-ancestors directive",
            category="sec",
        ))

    if not h.get("strict-transport-security"):
        findings.append(Finding(
            code="no-hsts",
            severity=SEVERITY_WARNING,
            message="No Strict-Transport-Security header (HSTS)",
            category="sec",
        ))

    if not h.get("referrer-policy"):
        findings.append(Finding(
            code="no-referrer-policy",
            severity=SEVERITY_INFO,
            message="No Referrer-Policy header",
            category="sec",
        ))

    if not h.get("x-content-type-options"):
        findings.append(Finding(
            code="no-nosniff",
            severity=SEVERITY_INFO,
            message="No X-Content-Type-Options: nosniff header",
            category="sec",
        ))

    return findings


# ---------- mixed content ----------

def check_mixed_content(rendered_html: str, final_url: str) -> Optional[Finding]:
    if not final_url.startswith("https://"):
        return None
    # Heuristic: look for http:// in src/href for script/img/iframe/link.
    # False-positives on text content are possible; we restrict to attr values.
    pat = re.compile(
        r'<(?:script|img|iframe|link)\b[^>]*\b(?:src|href)\s*=\s*[\'"]http://',
        re.I,
    )
    hits = pat.findall(rendered_html or "")
    if not hits:
        return None
    return Finding(
        code="mixed-content",
        severity=SEVERITY_CRITICAL,
        message=f"{len(hits)} HTTP resource(s) referenced from an HTTPS page",
        category="sec",
    )


# ---------- runner ----------

def run_bp_checks(rendered_html: str, response_headers: dict[str, str],
                  final_url: str) -> list[Finding]:
    findings: list[Finding] = []
    if not rendered_html:
        findings.extend(check_security_headers(response_headers))
        return findings

    soup = BeautifulSoup(rendered_html, "lxml")
    findings.extend(check_dom_size(soup))
    for fn in (
        check_render_blocking,
        check_deprecated_tags,
        check_target_blank_noopener,
        check_charset,
        check_viewport,
        check_image_dimensions,
        check_modern_image_format,
    ):
        f = fn(soup)
        if f:
            findings.append(f)

    findings.extend(check_security_headers(response_headers))
    f = check_mixed_content(rendered_html, final_url)
    if f:
        findings.append(f)
    return findings
