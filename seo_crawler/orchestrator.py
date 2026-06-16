"""Audit orchestrator.

Takes the output of the static-HTML crawl (a list of row dicts from
crawler.py) and runs the full rendered-pass + analysis pipeline:

  1. For each eligible URL (200 text/html, capped by render_sample):
       a. Re-fetch raw HTML via httpx (to get the exact pre-JS body)
       b. Render via Playwright (post-JS DOM + lab metrics)
       c. Run all diff / a11y / best-practices / security checks
       d. Compute Lighthouse-compatible Performance score locally
       e. Optionally enrich with PSI (CrUX field data + canonical LH score)
  2. Build SiteAudit; write HTML + JSON reports.
  3. Optionally evaluate the CI gate.

This is the library-API surface: call `run_audit()` from another Python app
(e.g. an AI orchestration webapp) without touching the CLI. No module-level
state.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from statistics import median
from typing import Optional, Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from . import a11y, bp, jsseo, psi as psi_module, render, report, scoring, cigate


logger = logging.getLogger(__name__)


# ---------- orchestrator config ----------

@dataclass
class AuditConfig:
    site: str = ""
    render_sample: int = 20                # cap on rendered pages
    render_concurrency: int = 2
    render_timeout_ms: int = 30_000
    render_mobile: bool = True
    render_all: bool = False               # override sample cap
    render_samples: int = 1                # per-URL render count (>1 = majority-filter)
    extra_headers: dict[str, str] = field(default_factory=dict)
    # Optional Google API enrichment.
    psi_api_key: str = ""
    psi_sample: int = 10                   # PSI is 10-30s/URL, keep sample small
    crux_api_key: str = ""
    crux_sample: int = 50
    # Output.
    report_html_path: Optional[Path] = None
    report_json_path: Optional[Path] = None
    report_csv_path: Optional[Path] = None
    report_md_path: Optional[Path] = None
    findings_csv_path: Optional[Path] = None
    # Restrict rendering to a specific list of URLs (overrides eligibility).
    only_urls: Optional[list[str]] = None
    # CI gate.
    ci_thresholds: Optional[cigate.GateThresholds] = None


# ---------- URL selection ----------

def _is_eligible(row: dict) -> bool:
    if row.get("Status Code") != 200:
        return False
    ct = (row.get("Content Type") or "").lower()
    if "text/html" not in ct:
        return False
    # Skip redirected-away URLs — render the final URL only.
    if row.get("Redirect Hop Count", 0) and row.get("Final URL") != row.get("Address"):
        return False
    return True


def _select_urls(rows: list[dict], cfg: AuditConfig) -> list[str]:
    if cfg.only_urls:
        return list(cfg.only_urls)
    eligible = [row["Address"] for row in rows if _is_eligible(row)]
    if cfg.render_all:
        return eligible
    return eligible[: cfg.render_sample]


# ---------- raw HTML re-fetch ----------

async def _refetch_raw(
    client: httpx.AsyncClient, url: str, headers: dict[str, str],
    timeout: float = 30.0,
) -> tuple[str, int, dict[str, str]]:
    try:
        r = await client.get(url, headers=headers, timeout=timeout,
                             follow_redirects=True)
        return r.text, r.status_code, dict(r.headers)
    except httpx.HTTPError as e:
        logger.warning("raw refetch failed for %s: %s", url, e)
        return "", 0, {}


def _extract_raw_internal_links(
    raw_html: str, base_url: str,
) -> set[str]:
    if not raw_html:
        return set()
    soup = BeautifulSoup(raw_html, "lxml")
    try:
        host = urlparse(base_url).hostname or ""
    except Exception:
        host = ""
    out: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#", "data:")):
            continue
        from urllib.parse import urljoin
        try:
            abs_url = urljoin(base_url, href)
        except Exception:
            continue
        p = urlparse(abs_url)
        if p.scheme not in ("http", "https"):
            continue
        # crude same-host filter (registrable would need tldextract; we'll
        # accept same-host + subdomains).
        if host and p.hostname and (
            p.hostname == host or p.hostname.endswith("." + host)
            or host.endswith("." + p.hostname)
        ):
            out.add(abs_url)
    return out


# ---------- per-URL audit ----------

def _to_page_audit(
    *, url: str, final_url: str, status: int,
    raw_html: str, raw_links: set[str],
    response_headers: dict[str, str],
    rr: render.RenderResult,
    findings: list[jsseo.Finding],
    summary: dict,
    perf: scoring.PerformanceScore,
    audit: scoring.AuditScore,
) -> report.PageAudit:
    rendered_soup = (BeautifulSoup(rr.rendered_html, "lxml")
                     if rr.rendered_html else None)
    title = ""
    meta_desc = ""
    if rendered_soup:
        t = rendered_soup.find("title")
        title = (t.get_text(strip=True) if t else "") or ""
        m = rendered_soup.find("meta", attrs={"name": "description"})
        meta_desc = ((m.get("content") or "").strip() if m else "")
    return report.PageAudit(
        url=url,
        final_url=final_url or rr.final_url or url,
        status=status or rr.status,
        render_pattern=summary.get("render_pattern", ""),
        frameworks=summary.get("frameworks", []),
        title=title,
        meta_description=meta_desc,
        ttfb_ms=rr.metrics.ttfb_ms,
        fcp_ms=rr.metrics.fcp_ms,
        lcp_ms=rr.metrics.lcp_ms,
        cls=rr.metrics.cls,
        tbt_ms=rr.metrics.tbt_ms,
        js_bytes=rr.metrics.js_bytes,
        resource_bytes=rr.metrics.resource_bytes,
        performance_score=perf.score if perf else None,
        audit=audit,
        findings=findings,
        render_time_ms=rr.elapsed_ms,
        preset=rr.viewport,
    )


def _median_or_none(values: list[Optional[float]]) -> Optional[float]:
    clean = [v for v in values if v is not None]
    return median(clean) if clean else None


def _aggregate_metrics(results: list[render.RenderResult]) -> render.RenderMetrics:
    """Per-metric median across samples; None metrics are dropped (not treated
    as 0). Bytes and counts use median of non-zero samples when any non-zero
    exists — a single 0 from a failed render shouldn't pull the median down."""
    m = render.RenderMetrics()
    rs = [r.metrics for r in results]
    m.ttfb_ms = _median_or_none([x.ttfb_ms for x in rs])
    m.fcp_ms = _median_or_none([x.fcp_ms for x in rs])
    m.lcp_ms = _median_or_none([x.lcp_ms for x in rs])
    m.cls = _median_or_none([x.cls for x in rs])
    m.tbt_ms = _median_or_none([x.tbt_ms for x in rs])
    m.dom_content_loaded_ms = _median_or_none([x.dom_content_loaded_ms for x in rs])
    m.load_event_ms = _median_or_none([x.load_event_ms for x in rs])
    m.long_task_count = int(median([x.long_task_count for x in rs]))
    m.long_task_total_ms = float(median([x.long_task_total_ms for x in rs]))
    for fld in ("resource_count", "resource_bytes", "transfer_bytes",
                "js_bytes", "css_bytes", "image_bytes", "font_bytes"):
        nz = [getattr(x, fld) for x in rs if getattr(x, fld) > 0]
        setattr(m, fld, int(median(nz)) if nz else 0)
    return m


def _pick_representative(results: list[render.RenderResult]) -> render.RenderResult:
    """Return the sample with TBT closest to the median TBT. Its DOM is used
    for per-page drill-downs and rendered-title / description extraction."""
    tbts = [(r, r.metrics.tbt_ms) for r in results if r.metrics.tbt_ms is not None]
    if not tbts:
        # No TBT anywhere — pick the one with rendered HTML, or first.
        for r in results:
            if r.rendered_html:
                return r
        return results[0]
    med = median(t for _, t in tbts)
    return min(tbts, key=lambda rt: abs(rt[1] - med))[0]


def _majority_findings(
    per_sample: list[list[jsseo.Finding]], threshold: int,
) -> list[jsseo.Finding]:
    """Keep a finding only if it appears in >= `threshold` samples.

    Identity is (code, severity, category). Message and detail are taken from
    the representative (first observed) occurrence. For findings whose message
    varies across samples (e.g., "N images without alt" where N differs), the
    median-sample's message is picked."""
    bucket: dict[tuple[str, str, str], list[jsseo.Finding]] = {}
    for findings in per_sample:
        seen_in_sample: set[tuple[str, str, str]] = set()
        for f in findings:
            key = (f.code, f.severity, f.category)
            if key in seen_in_sample:
                continue  # count each code once per sample
            seen_in_sample.add(key)
            bucket.setdefault(key, []).append(f)
    stable: list[jsseo.Finding] = []
    for key, occurrences in bucket.items():
        if len(occurrences) >= threshold:
            mid = occurrences[len(occurrences) // 2]
            stable.append(mid)
    return stable


async def _render_n_samples(
    browser, url: str, cfg: AuditConfig,
) -> list[render.RenderResult]:
    """Render the same URL N times sequentially (not in parallel) so that
    samples don't share a warm CDN cache or contend for CPU."""
    results: list[render.RenderResult] = []
    for _ in range(max(1, cfg.render_samples)):
        r = await render.render_page(
            browser, url,
            mobile=cfg.render_mobile,
            timeout_ms=cfg.render_timeout_ms,
            extra_headers=cfg.extra_headers or None,
        )
        results.append(r)
    return results


async def _audit_one(
    client: httpx.AsyncClient, browser, url: str, cfg: AuditConfig,
) -> Optional[report.PageAudit]:
    raw_html, raw_status, raw_headers = await _refetch_raw(
        client, url, cfg.extra_headers,
    )
    raw_links = _extract_raw_internal_links(raw_html, url)

    samples = await _render_n_samples(browser, url, cfg)
    if not samples:
        return None

    n = len(samples)
    threshold = (n // 2) + 1  # majority: 1 of 1, 2 of 3, 3 of 5
    metrics = _aggregate_metrics(samples) if n > 1 else samples[0].metrics
    rep = _pick_representative(samples) if n > 1 else samples[0]

    # Aggregate failed requests (union, deduped) and console errors (union).
    seen_fail: set[tuple[str, str]] = set()
    all_failed: list[dict] = []
    for r in samples:
        for fr in r.failed_requests:
            k = (fr.get("url", ""), fr.get("resource_type", ""))
            if k in seen_fail:
                continue
            seen_fail.add(k)
            all_failed.append(fr)

    # Run all checks on each sample's rendered DOM; keep findings that appear
    # in a majority of samples. Metric-based checks use aggregated values.
    per_sample_findings: list[list[jsseo.Finding]] = []
    shared_summary: Optional[dict] = None
    for r in samples:
        f_list, summary = jsseo.run_all_checks(
            raw_html=raw_html,
            rendered_html=r.rendered_html,
            raw_links=raw_links,
            base_url=url,
            status=r.status or raw_status,
            final_url=r.final_url or url,
            js_bytes=metrics.js_bytes,                      # aggregated
            failed_requests=all_failed,                     # unioned
        )
        f_list.extend(a11y.run_a11y_checks(r.rendered_html))
        f_list.extend(bp.run_bp_checks(
            r.rendered_html, raw_headers, r.final_url or url,
        ))
        per_sample_findings.append(f_list)
        if shared_summary is None:
            shared_summary = summary

    findings = _majority_findings(per_sample_findings, threshold)

    # Build an aggregated RenderResult that carries the representative DOM and
    # union failed-requests list — used for downstream display.
    rr_agg = replace(
        rep,
        metrics=metrics,
        failed_requests=all_failed,
    )

    perf = scoring.compute_performance(
        fcp_ms=metrics.fcp_ms,
        si_ms=None,
        lcp_ms=metrics.lcp_ms,
        tbt_ms=metrics.tbt_ms,
        cls=metrics.cls,
        preset="mobile" if cfg.render_mobile else "desktop",
    )
    audit_score = scoring.compute_audit(performance=perf, findings=findings)
    return _to_page_audit(
        url=url,
        final_url=rep.final_url or url,
        status=rep.status or raw_status,
        raw_html=raw_html,
        raw_links=raw_links,
        response_headers=raw_headers,
        rr=rr_agg,
        findings=findings,
        summary=shared_summary or {},
        perf=perf,
        audit=audit_score,
    )


# ---------- main library entrypoint ----------

async def run_audit_async(
    rows: list[dict], cfg: AuditConfig,
) -> tuple[report.SiteAudit, Optional[cigate.GateResult]]:
    urls = _select_urls(rows, cfg)
    if not urls:
        site_audit = report.SiteAudit(
            site=cfg.site,
            generated_at=report.now_iso(),
            pages=[],
            config_note="No eligible URLs to render.",
        )
        return site_audit, _maybe_gate(site_audit, cfg)

    from playwright.async_api import async_playwright

    pages: list[report.PageAudit] = []
    async with httpx.AsyncClient() as client:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage", "--no-sandbox"],
            )
            try:
                sem = asyncio.Semaphore(cfg.render_concurrency)

                async def one(u: str):
                    async with sem:
                        try:
                            return await _audit_one(client, browser, u, cfg)
                        except Exception:
                            logger.exception("audit failed for %s", u)
                            return None

                results = await asyncio.gather(*(one(u) for u in urls))
                pages = [p for p in results if p is not None]
            finally:
                await browser.close()

    # Optional PSI enrichment.
    if cfg.psi_api_key and pages:
        psi_urls = [p.url for p in pages[: cfg.psi_sample]]
        psi_results = await psi_module.run_psi_many(
            psi_urls, cfg.psi_api_key,
            strategy="mobile" if cfg.render_mobile else "desktop",
        )
        by_url = {r.url: r for r in psi_results}
        for p in pages:
            r = by_url.get(p.url)
            if r and r.lab_performance is not None and not r.error:
                # Keep our local score too but attach PSI's canonical score as
                # the primary. Field data wins if present.
                p.performance_score = r.lab_performance
                if r.field_lcp_ms is not None:
                    p.lcp_ms = r.field_lcp_ms
                if r.field_inp_ms is not None:
                    p.inp_ms = r.field_inp_ms
                if r.field_cls is not None:
                    p.cls = r.field_cls
                if r.field_ttfb_ms is not None:
                    p.ttfb_ms = r.field_ttfb_ms

    site_audit = report.SiteAudit(
        site=cfg.site,
        generated_at=report.now_iso(),
        pages=pages,
        config_note=_config_note(cfg, len(urls), len(rows)),
    )

    if cfg.report_html_path:
        report.write_report(site_audit, cfg.report_html_path)
        logger.info("HTML audit report: %s", cfg.report_html_path)
    if cfg.report_json_path:
        report.write_report_json(site_audit, cfg.report_json_path)
        logger.info("JSON audit report: %s", cfg.report_json_path)
    if cfg.report_md_path:
        report.write_report_markdown(site_audit, cfg.report_md_path)
        logger.info("Markdown audit report: %s", cfg.report_md_path)
    if cfg.report_csv_path:
        report.write_report_csv(site_audit, cfg.report_csv_path)
        logger.info("CSV per-page report: %s", cfg.report_csv_path)
    if cfg.findings_csv_path:
        report.write_findings_csv(site_audit, cfg.findings_csv_path)
        logger.info("CSV findings report: %s", cfg.findings_csv_path)

    return site_audit, _maybe_gate(site_audit, cfg)


def run_audit(rows: list[dict], cfg: AuditConfig):
    """Sync wrapper — convenient for CLI and non-async callers."""
    return asyncio.run(run_audit_async(rows, cfg))


def _maybe_gate(site_audit: report.SiteAudit, cfg: AuditConfig
                ) -> Optional[cigate.GateResult]:
    if cfg.ci_thresholds is None:
        return None
    return cigate.evaluate(site_audit, cfg.ci_thresholds)


def _config_note(cfg: AuditConfig, rendered_n: int, total_n: int) -> str:
    parts = [f"Rendered {rendered_n}/{total_n} pages"]
    if cfg.render_samples > 1:
        parts.append(f"{cfg.render_samples} samples/URL (median + majority-filter)")
    parts.append("mobile preset" if cfg.render_mobile else "desktop preset")
    if cfg.psi_api_key:
        parts.append(f"PSI enriched (top {cfg.psi_sample})")
    if cfg.crux_api_key:
        parts.append(f"CrUX field data (top {cfg.crux_sample})")
    return " · ".join(parts)
