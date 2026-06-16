"""Playwright render pass.

Second pass over each URL: execute JS, capture the rendered DOM and Core Web
Vitals via in-page PerformanceObserver. The output is consumed by jsseo
(raw-vs-rendered diff), scoring (Lighthouse-compatible), and report (HTML).

Metrics collected in-page, Lighthouse-compatible where possible:
  FCP   first-contentful-paint entry
  LCP   largest-contentful-paint, last entry before user input
  CLS   session-windowed sum (max 5s window, 1s gap), excludes had-recent-input
  TBT   Σ(long-task duration − 50ms) between FCP and load+2s
  TTFB  navigation.responseStart − navigation.fetchStart

TBT uses a load-based window, not Lighthouse's TTI-based one — TTI
computation needs the lab-trace tooling Lighthouse ships with. Documented as
an approximation; for the canonical number, PSI is available as an optional
enrichment (see seo_crawler.psi).

Device default: mobile (Moto G Power-ish), which matches Googlebot's
mobile-first indexing. Desktop available via the `mobile=False` option.

No external SaaS. Playwright 1.58+, Apache 2.0.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional


logger = logging.getLogger(__name__)


# Device presets. Kept minimal — we don't ship Playwright's full device DB.
# Lighthouse Mobile uses a Moto G Power with 4x CPU slowdown and Slow 4G
# network shaping. Replicating the throttle exactly is out of scope for the
# crawler; we emulate the viewport and UA, and users can opt into Playwright's
# built-in throttle if needed. Documented in docs/rendering.md.
MOBILE_VIEWPORT = {"width": 412, "height": 823}
MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 11; moto g power (2022)) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
)
DESKTOP_VIEWPORT = {"width": 1350, "height": 940}
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


@dataclass
class RenderMetrics:
    """Core Web Vitals + navigation timing captured in-page."""
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    cls: Optional[float] = None
    tbt_ms: Optional[float] = None
    dom_content_loaded_ms: Optional[float] = None
    load_event_ms: Optional[float] = None
    long_task_count: int = 0
    long_task_total_ms: float = 0.0
    resource_count: int = 0
    resource_bytes: int = 0
    transfer_bytes: int = 0
    js_bytes: int = 0
    css_bytes: int = 0
    image_bytes: int = 0
    font_bytes: int = 0


@dataclass
class RenderResult:
    url: str
    final_url: str
    status: int
    ok: bool
    rendered_html: str = ""
    metrics: RenderMetrics = field(default_factory=RenderMetrics)
    console_errors: list[str] = field(default_factory=list)
    failed_requests: list[dict[str, Any]] = field(default_factory=list)
    blocked_by_robots_candidates: list[str] = field(default_factory=list)
    error: str = ""
    elapsed_ms: int = 0
    viewport: str = "mobile"


# JS collected in-page. Installs observers *before* navigation so we don't miss
# the paint/layout-shift entries that fire during the first render tick.
#
# CLS algorithm: session windows per web.dev spec — entries within 1s of each
# other and within 5s total form one session; CLS = max session sum.
# TBT approximation: long-tasks in [FCP, load + 2000ms]; Lighthouse uses
# [FCP, TTI] which requires trace analysis we don't do here.
_OBSERVER_INIT_JS = r"""
(() => {
  if (window.__seoCrawlerObsInstalled) return;
  window.__seoCrawlerObsInstalled = true;

  const state = {
    fcp: null,
    lcpCandidates: [],
    layoutShifts: [],
    longTasks: [],
    clsSessions: [[]],
  };
  window.__seoCrawlerState = state;

  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.name === 'first-contentful-paint' && state.fcp === null) {
          state.fcp = e.startTime;
        }
      }
    }).observe({ type: 'paint', buffered: true });
  } catch (_) {}

  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        state.lcpCandidates.push({ t: e.startTime, size: e.size || 0 });
      }
    }).observe({ type: 'largest-contentful-paint', buffered: true });
  } catch (_) {}

  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.hadRecentInput) continue;
        state.layoutShifts.push({ t: e.startTime, v: e.value });
        // Session-window attribution.
        const session = state.clsSessions[state.clsSessions.length - 1];
        const first = session[0];
        const last = session[session.length - 1];
        if (first === undefined ||
            (e.startTime - last.t < 1000 && e.startTime - first.t < 5000)) {
          session.push({ t: e.startTime, v: e.value });
        } else {
          state.clsSessions.push([{ t: e.startTime, v: e.value }]);
        }
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (_) {}

  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        state.longTasks.push({ t: e.startTime, d: e.duration });
      }
    }).observe({ type: 'longtask', buffered: true });
  } catch (_) {}
})();
"""


_COLLECT_JS = r"""
(() => {
  const s = window.__seoCrawlerState || {};
  const nav = performance.getEntriesByType('navigation')[0];
  const loadEnd = nav ? nav.loadEventEnd : null;

  let lcp = null;
  if (s.lcpCandidates && s.lcpCandidates.length) {
    lcp = s.lcpCandidates[s.lcpCandidates.length - 1].t;
  }

  let cls = 0;
  if (s.clsSessions) {
    for (const sess of s.clsSessions) {
      const sum = sess.reduce((a, x) => a + x.v, 0);
      if (sum > cls) cls = sum;
    }
  }

  // TBT window: [FCP, load + 2000ms]. Bounded fallback if FCP missing.
  const fcp = s.fcp || 0;
  const tbtEnd = (loadEnd || (fcp + 5000)) + 2000;
  let tbt = 0;
  let ltCount = 0;
  let ltTotal = 0;
  if (s.longTasks) {
    for (const lt of s.longTasks) {
      ltCount += 1;
      ltTotal += lt.d;
      if (lt.t >= fcp && lt.t <= tbtEnd) {
        const blocking = Math.max(0, lt.d - 50);
        tbt += blocking;
      }
    }
  }

  // Resource breakdown.
  const resources = performance.getEntriesByType('resource');
  let jsB = 0, cssB = 0, imgB = 0, fontB = 0, totalB = 0, transferB = 0;
  for (const r of resources) {
    const size = r.encodedBodySize || 0;
    const xfer = r.transferSize || 0;
    totalB += size;
    transferB += xfer;
    const type = r.initiatorType;
    if (type === 'script' || /\.m?js($|\?)/i.test(r.name)) jsB += size;
    else if (type === 'link' || /\.css($|\?)/i.test(r.name)) cssB += size;
    else if (type === 'img' || /\.(png|jpe?g|webp|avif|gif|svg)($|\?)/i.test(r.name)) imgB += size;
    else if (/\.(woff2?|ttf|otf|eot)($|\?)/i.test(r.name)) fontB += size;
  }

  return {
    ttfb: nav ? (nav.responseStart - nav.fetchStart) : null,
    fcp: s.fcp,
    lcp,
    cls,
    tbt,
    dcl: nav ? nav.domContentLoadedEventEnd : null,
    load: loadEnd,
    long_task_count: ltCount,
    long_task_total: ltTotal,
    resource_count: resources.length,
    resource_bytes: totalB,
    transfer_bytes: transferB,
    js_bytes: jsB,
    css_bytes: cssB,
    image_bytes: imgB,
    font_bytes: fontB,
  };
})();
"""


async def render_page(
    browser,
    url: str,
    *,
    mobile: bool = True,
    timeout_ms: int = 30_000,
    wait_after_load_ms: int = 1_500,
    extra_headers: Optional[dict[str, str]] = None,
    block_resources: Optional[set[str]] = None,
) -> RenderResult:
    """Render a single URL and collect metrics.

    block_resources: set of resource types to abort before they start, e.g.
        {"image", "media", "font"}. Useful for fast diff-only runs.
    """
    start = time.monotonic()
    viewport = MOBILE_VIEWPORT if mobile else DESKTOP_VIEWPORT
    ua = MOBILE_UA if mobile else DESKTOP_UA

    context = await browser.new_context(
        viewport=viewport,
        user_agent=ua,
        is_mobile=mobile,
        device_scale_factor=2 if mobile else 1,
        extra_http_headers=extra_headers or {},
    )
    page = await context.new_page()
    await page.add_init_script(_OBSERVER_INIT_JS)

    console_errors: list[str] = []
    failed_requests: list[dict[str, Any]] = []

    def on_console(msg):
        if msg.type in ("error",):
            try:
                console_errors.append(msg.text[:500])
            except Exception:
                pass

    def on_request_failed(req):
        try:
            failed_requests.append({
                "url": req.url,
                "method": req.method,
                "resource_type": req.resource_type,
                "failure": (req.failure or "")[:200] if req.failure else "",
            })
        except Exception:
            pass

    page.on("console", on_console)
    page.on("requestfailed", on_request_failed)

    if block_resources:
        async def _route(route):
            if route.request.resource_type in block_resources:
                await route.abort()
            else:
                await route.continue_()
        await page.route("**/*", _route)

    status = 0
    final_url = url
    ok = False
    error = ""
    rendered_html = ""
    metrics = RenderMetrics()

    try:
        response = await page.goto(url, wait_until="load", timeout=timeout_ms)
        if response is not None:
            status = response.status
            final_url = response.url
            ok = 200 <= status < 400
        # Let lazy-loaded and post-load observers settle.
        try:
            await page.wait_for_load_state("networkidle", timeout=wait_after_load_ms)
        except Exception:
            # networkidle often doesn't fire on analytics-heavy pages; fall
            # back to a fixed settle window.
            await asyncio.sleep(wait_after_load_ms / 1000)

        raw_metrics = await page.evaluate(_COLLECT_JS)
        rendered_html = await page.content()
        final_url = page.url or final_url

        metrics = RenderMetrics(
            ttfb_ms=raw_metrics.get("ttfb"),
            fcp_ms=raw_metrics.get("fcp"),
            lcp_ms=raw_metrics.get("lcp"),
            cls=raw_metrics.get("cls"),
            tbt_ms=raw_metrics.get("tbt"),
            dom_content_loaded_ms=raw_metrics.get("dcl"),
            load_event_ms=raw_metrics.get("load"),
            long_task_count=int(raw_metrics.get("long_task_count") or 0),
            long_task_total_ms=float(raw_metrics.get("long_task_total") or 0),
            resource_count=int(raw_metrics.get("resource_count") or 0),
            resource_bytes=int(raw_metrics.get("resource_bytes") or 0),
            transfer_bytes=int(raw_metrics.get("transfer_bytes") or 0),
            js_bytes=int(raw_metrics.get("js_bytes") or 0),
            css_bytes=int(raw_metrics.get("css_bytes") or 0),
            image_bytes=int(raw_metrics.get("image_bytes") or 0),
            font_bytes=int(raw_metrics.get("font_bytes") or 0),
        )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        logger.warning("render failed for %s: %s", url, error)
    finally:
        try:
            await context.close()
        except Exception:
            pass

    elapsed_ms = int((time.monotonic() - start) * 1000)
    return RenderResult(
        url=url,
        final_url=final_url,
        status=status,
        ok=ok,
        rendered_html=rendered_html,
        metrics=metrics,
        console_errors=console_errors,
        failed_requests=failed_requests,
        error=error,
        elapsed_ms=elapsed_ms,
        viewport="mobile" if mobile else "desktop",
    )


async def render_many(
    urls: list[str],
    *,
    concurrency: int = 2,
    mobile: bool = True,
    timeout_ms: int = 30_000,
    wait_after_load_ms: int = 1_500,
    extra_headers: Optional[dict[str, str]] = None,
    block_resources: Optional[set[str]] = None,
    on_result=None,
) -> list[RenderResult]:
    """Render many URLs with a single browser and bounded concurrency.

    on_result: optional callback(RenderResult) invoked as each page completes.
    Useful for streaming checkpoint writes from the caller.
    """
    from playwright.async_api import async_playwright

    results: list[RenderResult] = []
    sem = asyncio.Semaphore(concurrency)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        try:
            async def one(u: str) -> RenderResult:
                async with sem:
                    r = await render_page(
                        browser, u,
                        mobile=mobile,
                        timeout_ms=timeout_ms,
                        wait_after_load_ms=wait_after_load_ms,
                        extra_headers=extra_headers,
                        block_resources=block_resources,
                    )
                    if on_result is not None:
                        try:
                            on_result(r)
                        except Exception:
                            logger.exception("on_result callback raised")
                    return r

            results = await asyncio.gather(*(one(u) for u in urls))
        finally:
            await browser.close()

    return results
