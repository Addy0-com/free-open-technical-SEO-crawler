"""Lighthouse-12-compatible Performance scoring, computed locally.

No dependency on PSI or any Google SaaS. The inputs (FCP, SI, LCP, TBT, CLS)
come from render.py's in-page PerformanceObserver. The output matches
Lighthouse's 0-100 score to within rounding for the same raw metric values.

How the math works
------------------
Lighthouse maps each raw metric to a 0-1 score using a log-normal
distribution fit to two control points derived from HTTPArchive:

    p10 (good control point)    → score 0.90
    median                      → score 0.50

The formula (matches Lighthouse core/lib/statistics.js):

    σ      = |ln(p10/median)| / Φ⁻¹(0.9)            # log-normal shape
    z      = ln(value/median) / (σ · √2)
    score  = 0.5 · erfc(z)                           # = 1 - Φ(z·√2)

Φ⁻¹(0.9) = 1.2815515655... (90th-percentile of standard normal).
Equivalent constant used in Lighthouse source: erfcInv(0.2) · √2.

For lower-is-better metrics (all CWV are), score decreases as value grows.
The Performance score is the weighted sum of the metric scores × 100.

Control points
--------------
Pulled from Lighthouse 12 defaults (Mobile and Desktop presets). Keep these
in sync with upstream — recheck when Lighthouse publishes new research. SI
control points are from Lighthouse's mobile/desktop config; LH's own source
is the reference.

Weights (LH 12, both presets): FCP 10, SI 10, LCP 25, TBT 30, CLS 25.

Category rubric
---------------
Our 5-category "audit score" wraps Lighthouse's Performance as one of five:

    Performance      20%  (= Lighthouse Performance score)
    SEO              20%
    Security         25%
    Accessibility    20%
    Best Practices   15%

Non-Performance categories are scored by penalising findings:
start at 100, subtract 20 per critical, 5 per warning, 1 per info, floor 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .jsseo import Finding, SEVERITY_CRITICAL, SEVERITY_WARNING, SEVERITY_INFO


# Φ⁻¹(0.9) — 90th percentile of the standard normal distribution.
# Same constant Lighthouse uses (via `standardNormalInverse(0.9)`).
STD_NORMAL_INV_0_9 = 1.2815515655446004


# Control points (Mobile preset, LH 12). Values in ms, CLS unitless.
MOBILE_CONTROLS = {
    "fcp": {"p10": 1800.0, "median": 3000.0},
    "si":  {"p10": 3387.0, "median": 5800.0},
    "lcp": {"p10": 2500.0, "median": 4000.0},
    "tbt": {"p10": 200.0,  "median": 600.0},
    "cls": {"p10": 0.1,    "median": 0.25},
}

DESKTOP_CONTROLS = {
    "fcp": {"p10": 900.0,  "median": 1600.0},
    "si":  {"p10": 1311.0, "median": 2300.0},
    "lcp": {"p10": 1200.0, "median": 2400.0},
    "tbt": {"p10": 150.0,  "median": 350.0},
    "cls": {"p10": 0.1,    "median": 0.25},
}

# Lighthouse 12 performance weights.
PERF_WEIGHTS = {"fcp": 0.10, "si": 0.10, "lcp": 0.25, "tbt": 0.30, "cls": 0.25}


# ---------- metric → score ----------

def log_normal_score(value: float, p10: float, median: float) -> float:
    """Return a 0..1 score for a lower-is-better metric, matching Lighthouse."""
    if value <= 0:
        return 1.0
    location = math.log(median)
    log_ratio = math.log(p10) - location
    if log_ratio == 0:
        return 1.0
    shape = abs(log_ratio) / STD_NORMAL_INV_0_9
    standardized = (math.log(value) - location) / (math.sqrt(2) * shape)
    score = 0.5 * math.erfc(standardized)
    return max(0.0, min(1.0, score))


# ---------- aggregate performance score ----------

@dataclass
class PerformanceScore:
    score: Optional[int]          # 0..100, or None when nothing was measurable
    sub_scores: dict[str, float]  # per-metric 0..1
    raw: dict[str, Optional[float]]  # per-metric raw value (ms / unitless)
    preset: str                   # "mobile" | "desktop"


def compute_performance(
    *, fcp_ms: Optional[float], si_ms: Optional[float],
    lcp_ms: Optional[float], tbt_ms: Optional[float], cls: Optional[float],
    preset: str = "mobile",
) -> PerformanceScore:
    """Compute the Lighthouse-compatible Performance score.

    Speed Index (SI) is expensive to compute ourselves (needs filmstrip
    sampling) and is not collected by render.py. When missing, its weight
    is redistributed proportionally across the other metrics. This is an
    explicit deviation from Lighthouse, noted in the returned raw dict.

    Pass None for any metric we couldn't measure.
    """
    controls = DESKTOP_CONTROLS if preset == "desktop" else MOBILE_CONTROLS

    raws: dict[str, Optional[float]] = {
        "fcp": fcp_ms, "si": si_ms, "lcp": lcp_ms, "tbt": tbt_ms, "cls": cls,
    }
    sub: dict[str, float] = {}
    effective_weights: dict[str, float] = {}
    for m, v in raws.items():
        if v is None:
            continue
        c = controls[m]
        sub[m] = log_normal_score(float(v), c["p10"], c["median"])
        effective_weights[m] = PERF_WEIGHTS[m]

    if not effective_weights:
        # Nothing was measurable — typically a render timeout. Score None, not
        # 0: a 0 is indistinguishable from a genuinely catastrophic page and
        # would be reported as fact. None propagates as "not measured" and is
        # excluded from the site medians.
        return PerformanceScore(score=None, sub_scores={}, raw=raws, preset=preset)

    # Re-normalise weights across the metrics we actually have.
    wsum = sum(effective_weights.values())
    score01 = sum(sub[m] * (effective_weights[m] / wsum) for m in effective_weights)
    return PerformanceScore(
        score=int(round(score01 * 100)),
        sub_scores=sub,
        raw=raws,
        preset=preset,
    )


# ---------- finding-based scoring (SEO / A11y / Sec / BP) ----------

def score_from_findings(findings: list[Finding], category: str) -> int:
    """Start at 100, subtract per severity within a single category."""
    score = 100
    for f in findings:
        if f.category != category:
            continue
        if f.severity == SEVERITY_CRITICAL:
            score -= 20
        elif f.severity == SEVERITY_WARNING:
            score -= 5
        elif f.severity == SEVERITY_INFO:
            score -= 1
    return max(0, score)


# ---------- 5-category rubric ----------

CATEGORY_WEIGHTS = {
    "performance": 0.20,
    "seo": 0.20,
    "security": 0.25,
    "accessibility": 0.20,
    "best_practices": 0.15,
}


@dataclass
class AuditScore:
    overall: int                          # 0..100
    categories: dict[str, int]            # per-category 0..100
    performance_detail: Optional[PerformanceScore]
    finding_counts: dict[str, int]        # "critical" / "warning" / "info"


def compute_audit(
    *, performance: Optional[PerformanceScore],
    findings: list[Finding],
) -> AuditScore:
    """Compose the 5-category audit score.

    Performance comes directly from Lighthouse-style log-normal scoring of
    lab metrics (so it's directly comparable to Lighthouse). The other four
    categories are scored from findings — a simple rubric; we'll refine per
    check weight as we collect more checks.
    """
    perf_score = performance.score if performance else None
    categories = {
        "seo": score_from_findings(findings, "seo"),
        "security": score_from_findings(findings, "sec"),
        "accessibility": score_from_findings(findings, "a11y"),
        "best_practices": score_from_findings(findings, "bp"),
    }
    # An unmeasurable page contributes no performance category at all rather
    # than a 0 — the remaining weights are renormalised over what we do have,
    # the same way compute_performance handles a missing Speed Index.
    if perf_score is not None:
        categories["performance"] = perf_score
    weights = {c: w for c, w in CATEGORY_WEIGHTS.items() if c in categories}
    wsum = sum(weights.values())
    overall = sum(categories[c] * (weights[c] / wsum) for c in weights)
    counts = {"critical": 0, "warning": 0, "info": 0}
    for f in findings:
        if f.severity in counts:
            counts[f.severity] += 1
    return AuditScore(
        overall=int(round(overall)),
        categories=categories,
        performance_detail=performance,
        finding_counts=counts,
    )


# ---------- color band helper (matches Lighthouse) ----------

def score_band(score: int) -> str:
    """Return 'good' (>=90), 'needs-improvement' (50..89), or 'poor' (<50)."""
    if score >= 90:
        return "good"
    if score >= 50:
        return "needs-improvement"
    return "poor"
