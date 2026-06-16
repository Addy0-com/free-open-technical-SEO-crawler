"""Optional PageSpeed Insights / CrUX enrichment.

Used only when --psi-key / --crux-key is supplied on the CLI, or when a caller
explicitly invokes these functions from the library API. The crawler's own
scoring (scoring.py + Playwright lab metrics) is the primary path — this
module is enrichment, never a hard dependency.

Free as of April 2026 (see docs/google-apis.md):
  PSI:  25k/day/project, 240/min/project
  CrUX: 150/min/project

Uses httpx, which is already a dependency.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Optional

import httpx


logger = logging.getLogger(__name__)


PSI_ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
CRUX_ENDPOINT = "https://chromeuxreport.googleapis.com/v1/records:queryRecord"


@dataclass
class PsiResult:
    url: str
    strategy: str                          # "mobile" | "desktop"
    lab_performance: Optional[int] = None  # 0..100, official LH number
    lab_fcp_ms: Optional[float] = None
    lab_si_ms: Optional[float] = None
    lab_lcp_ms: Optional[float] = None
    lab_tbt_ms: Optional[float] = None
    lab_cls: Optional[float] = None
    # Field (CrUX via PSI loadingExperience)
    field_lcp_ms: Optional[float] = None
    field_inp_ms: Optional[float] = None
    field_cls: Optional[float] = None
    field_ttfb_ms: Optional[float] = None
    field_fcp_ms: Optional[float] = None
    field_category: str = ""               # FAST / AVERAGE / SLOW / NONE
    error: str = ""


@dataclass
class CruxResult:
    url: str
    form_factor: str = "PHONE"
    lcp_ms: Optional[float] = None
    inp_ms: Optional[float] = None
    cls: Optional[float] = None
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    has_data: bool = False
    error: str = ""


def _num(audit: dict, key: str) -> Optional[float]:
    try:
        v = audit["audits"][key]["numericValue"]
        return float(v) if v is not None else None
    except (KeyError, TypeError, ValueError):
        return None


def _parse_psi(data: dict, url: str, strategy: str) -> PsiResult:
    r = PsiResult(url=url, strategy=strategy)
    lh = data.get("lighthouseResult") or {}
    perf_cat = (lh.get("categories") or {}).get("performance") or {}
    if perf_cat.get("score") is not None:
        r.lab_performance = int(round(perf_cat["score"] * 100))
    r.lab_fcp_ms = _num(lh, "first-contentful-paint")
    r.lab_si_ms = _num(lh, "speed-index")
    r.lab_lcp_ms = _num(lh, "largest-contentful-paint")
    r.lab_tbt_ms = _num(lh, "total-blocking-time")
    r.lab_cls = _num(lh, "cumulative-layout-shift")

    loading = data.get("loadingExperience") or {}
    metrics = loading.get("metrics") or {}
    def _pct(key: str) -> Optional[float]:
        try:
            return float(metrics[key]["percentile"])
        except (KeyError, TypeError, ValueError):
            return None
    r.field_lcp_ms = _pct("LARGEST_CONTENTFUL_PAINT_MS")
    r.field_inp_ms = _pct("INTERACTION_TO_NEXT_PAINT")
    # CLS is reported × 100 by the API.
    cls_raw = _pct("CUMULATIVE_LAYOUT_SHIFT_SCORE")
    r.field_cls = (cls_raw / 100) if cls_raw is not None else None
    r.field_ttfb_ms = _pct("EXPERIMENTAL_TIME_TO_FIRST_BYTE")
    r.field_fcp_ms = _pct("FIRST_CONTENTFUL_PAINT_MS")
    r.field_category = loading.get("overall_category", "")
    return r


async def run_psi_one(
    client: httpx.AsyncClient, url: str, api_key: str,
    *, strategy: str = "mobile", timeout: float = 60.0,
    categories: Optional[list[str]] = None,
) -> PsiResult:
    params = {"url": url, "key": api_key, "strategy": strategy}
    for c in (categories or ["performance"]):
        params.setdefault("category", c)
    # Python requests / httpx collapse duplicate params unless we pass a list.
    # Build a list of pairs for categories.
    pairs = [(k, v) for k, v in params.items() if k != "category"]
    for c in (categories or ["performance"]):
        pairs.append(("category", c))
    try:
        resp = await client.get(PSI_ENDPOINT, params=pairs, timeout=timeout)
        if resp.status_code != 200:
            return PsiResult(url=url, strategy=strategy,
                             error=f"HTTP {resp.status_code}: {resp.text[:200]}")
        return _parse_psi(resp.json(), url, strategy)
    except httpx.HTTPError as e:
        return PsiResult(url=url, strategy=strategy, error=f"{type(e).__name__}: {e}")


async def run_psi_many(
    urls: list[str], api_key: str,
    *, strategy: str = "mobile", concurrency: int = 4,
    timeout: float = 60.0,
) -> list[PsiResult]:
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient() as client:
        async def one(u: str) -> PsiResult:
            async with sem:
                return await run_psi_one(client, u, api_key,
                                         strategy=strategy, timeout=timeout)
        return await asyncio.gather(*(one(u) for u in urls))


async def run_crux_one(
    client: httpx.AsyncClient, url: str, api_key: str,
    *, form_factor: str = "PHONE", timeout: float = 10.0,
) -> CruxResult:
    payload = {"url": url, "formFactor": form_factor}
    try:
        resp = await client.post(
            CRUX_ENDPOINT, params={"key": api_key}, json=payload, timeout=timeout,
        )
        if resp.status_code == 404:
            return CruxResult(url=url, form_factor=form_factor, has_data=False)
        if resp.status_code != 200:
            return CruxResult(url=url, form_factor=form_factor,
                              error=f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json().get("record", {})
        metrics = data.get("metrics", {})

        def _p75(key: str) -> Optional[float]:
            try:
                v = metrics[key]["percentiles"]["p75"]
                return float(v)
            except (KeyError, TypeError, ValueError):
                return None

        r = CruxResult(url=url, form_factor=form_factor, has_data=True)
        r.lcp_ms = _p75("largest_contentful_paint")
        r.inp_ms = _p75("interaction_to_next_paint")
        cls = _p75("cumulative_layout_shift")
        # CrUX reports CLS as a float already (not ×100).
        r.cls = cls
        r.ttfb_ms = _p75("experimental_time_to_first_byte")
        r.fcp_ms = _p75("first_contentful_paint")
        return r
    except httpx.HTTPError as e:
        return CruxResult(url=url, form_factor=form_factor,
                          error=f"{type(e).__name__}: {e}")
