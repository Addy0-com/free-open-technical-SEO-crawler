"""Accessibility checks on the rendered DOM.

Covers the subset of WCAG 2.2 Level A/AA criteria that are detectable from
static DOM inspection. We don't compute color contrast (needs computed
styles + background resolution) or keyboard-handler presence (needs runtime
listeners) — those need a real axe-core run, which we don't ship as a
dependency. Everything here is pure BeautifulSoup.

Emits findings with category="a11y".
"""

from __future__ import annotations

import re
from typing import Optional
from bs4 import BeautifulSoup

from .jsseo import Finding, SEVERITY_CRITICAL, SEVERITY_WARNING, SEVERITY_INFO


_HEADING_RE = re.compile(r"^h([1-6])$", re.I)


def _accessible_name(tag) -> str:
    """Rough check: does this interactive element have an accessible name?"""
    if tag.get("aria-label"):
        return "aria-label"
    if tag.get("aria-labelledby"):
        return "aria-labelledby"
    txt = tag.get_text(" ", strip=True)
    if txt:
        return "text"
    img = tag.find("img")
    if img and (img.get("alt") or "").strip():
        return "img-alt"
    if tag.get("title"):
        return "title"
    return ""


def check_html_lang(soup: BeautifulSoup) -> Optional[Finding]:
    html = soup.find("html")
    if not html:
        return None
    lang = (html.get("lang") or "").strip()
    if not lang:
        return Finding(
            code="html-no-lang",
            severity=SEVERITY_CRITICAL,
            message="<html> is missing a lang attribute",
            category="a11y",
        )
    if not re.match(r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)*$", lang):
        return Finding(
            code="html-invalid-lang",
            severity=SEVERITY_WARNING,
            message=f"<html lang=\"{lang}\"> is not a valid BCP-47 tag",
            category="a11y",
        )
    return None


def check_images_alt(soup: BeautifulSoup) -> Optional[Finding]:
    imgs = soup.find_all("img")
    if not imgs:
        return None
    missing = 0
    for img in imgs:
        if (img.get("role") or "").lower() == "presentation":
            continue
        if (img.get("aria-hidden") or "").lower() == "true":
            continue
        # alt="" is intentional (decorative) and fine; missing attr is not.
        if img.get("alt") is None:
            missing += 1
    if missing == 0:
        return None
    severity = SEVERITY_CRITICAL if missing >= 5 else SEVERITY_WARNING
    return Finding(
        code="img-missing-alt",
        severity=severity,
        message=f"{missing} <img> without alt attribute",
        detail=f"{len(imgs)} images total",
        category="a11y",
    )


def check_form_labels(soup: BeautifulSoup) -> Optional[Finding]:
    inputs = soup.find_all(["input", "select", "textarea"])
    if not inputs:
        return None
    unlabelled = 0
    for inp in inputs:
        t = (inp.get("type") or "").lower()
        if t in ("hidden", "submit", "button", "reset", "image"):
            continue
        if inp.get("aria-label") or inp.get("aria-labelledby"):
            continue
        if inp.get("title"):
            continue
        iid = inp.get("id")
        if iid and soup.find("label", attrs={"for": iid}):
            continue
        # wrapped in a <label>?
        parent = inp.parent
        while parent is not None and parent.name not in ("form", "body", None):
            if parent.name == "label":
                break
            parent = parent.parent
        if parent is not None and parent.name == "label":
            continue
        unlabelled += 1
    if unlabelled == 0:
        return None
    return Finding(
        code="form-input-unlabelled",
        severity=SEVERITY_CRITICAL,
        message=f"{unlabelled} form input(s) without an associated label",
        category="a11y",
    )


def check_empty_interactive(soup: BeautifulSoup) -> Optional[Finding]:
    empties = 0
    for tag in soup.find_all(["a", "button"]):
        if tag.name == "a" and not tag.get("href"):
            continue
        if not _accessible_name(tag):
            empties += 1
            if empties >= 20:
                break
    if empties == 0:
        return None
    return Finding(
        code="interactive-no-name",
        severity=SEVERITY_CRITICAL,
        message=f"{empties}+ link(s)/button(s) without an accessible name",
        category="a11y",
    )


def check_heading_hierarchy(soup: BeautifulSoup) -> list[Finding]:
    findings: list[Finding] = []
    headings = [h for h in soup.find_all(re.compile(r"^h[1-6]$", re.I))]
    if not headings:
        return [Finding(
            code="no-headings",
            severity=SEVERITY_WARNING,
            message="Page has no heading elements",
            category="a11y",
        )]
    h1_count = sum(1 for h in headings if h.name.lower() == "h1")
    if h1_count == 0:
        findings.append(Finding(
            code="no-h1",
            severity=SEVERITY_CRITICAL,
            message="Page has no <h1>",
            category="a11y",
        ))
    elif h1_count > 1:
        findings.append(Finding(
            code="multiple-h1",
            severity=SEVERITY_WARNING,
            message=f"Page has {h1_count} <h1> elements",
            category="a11y",
        ))
    # Hierarchy skip: heading level jumps by more than 1.
    prev_level = 0
    skipped = 0
    for h in headings:
        m = _HEADING_RE.match(h.name)
        if not m:
            continue
        level = int(m.group(1))
        if prev_level and level > prev_level + 1:
            skipped += 1
        prev_level = level
    if skipped:
        findings.append(Finding(
            code="heading-skip",
            severity=SEVERITY_WARNING,
            message=f"Heading levels skipped {skipped} time(s)",
            category="a11y",
        ))
    return findings


def check_duplicate_ids(soup: BeautifulSoup) -> Optional[Finding]:
    seen: dict[str, int] = {}
    for tag in soup.find_all(attrs={"id": True}):
        iid = (tag.get("id") or "").strip()
        if not iid:
            continue
        seen[iid] = seen.get(iid, 0) + 1
    dups = {k: v for k, v in seen.items() if v > 1}
    if not dups:
        return None
    return Finding(
        code="duplicate-ids",
        severity=SEVERITY_WARNING,
        message=f"{len(dups)} duplicate id attribute(s)",
        detail=", ".join(f"{k}×{v}" for k, v in list(dups.items())[:5]),
        category="a11y",
    )


def check_positive_tabindex(soup: BeautifulSoup) -> Optional[Finding]:
    bad = 0
    for tag in soup.find_all(attrs={"tabindex": True}):
        try:
            if int(tag.get("tabindex")) > 0:
                bad += 1
        except (TypeError, ValueError):
            continue
    if bad == 0:
        return None
    return Finding(
        code="positive-tabindex",
        severity=SEVERITY_WARNING,
        message=f"{bad} element(s) use tabindex > 0 (breaks natural focus order)",
        category="a11y",
    )


def check_main_landmark(soup: BeautifulSoup) -> Optional[Finding]:
    if soup.find("main"):
        return None
    if soup.find(attrs={"role": re.compile(r"^main$", re.I)}):
        return None
    return Finding(
        code="no-main-landmark",
        severity=SEVERITY_WARNING,
        message="Page has no <main> landmark",
        category="a11y",
    )


def run_a11y_checks(rendered_html: str) -> list[Finding]:
    if not rendered_html:
        return []
    soup = BeautifulSoup(rendered_html, "lxml")
    findings: list[Finding] = []
    for fn in (
        check_html_lang,
        check_images_alt,
        check_form_labels,
        check_empty_interactive,
        check_duplicate_ids,
        check_positive_tabindex,
        check_main_landmark,
    ):
        f = fn(soup)
        if f:
            findings.append(f)
    findings.extend(check_heading_hierarchy(soup))
    return findings
