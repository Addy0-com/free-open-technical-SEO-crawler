"""CI gate.

Evaluates a SiteAudit against thresholds; returns pass/fail + a human-readable
list of reasons. Exit code convention (matches SiteOne):

    0   gate passed
    10  gate failed — build should fail
    1   runtime error (handled by caller, not this module)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .report import SiteAudit


EXIT_OK = 0
EXIT_GATE_FAIL = 10


@dataclass
class GateThresholds:
    min_overall: int = 0
    min_performance: int = 0
    min_seo: int = 0
    min_security: int = 0
    min_accessibility: int = 0
    min_best_practices: int = 0
    max_critical: Optional[int] = None
    max_warnings: Optional[int] = None
    max_404s: Optional[int] = None
    max_5xxs: Optional[int] = None
    # Codes that should always fail the gate regardless of count.
    fail_on_codes: list[str] = field(default_factory=lambda: [
        "soft-404",
        "robots-injected-noindex",
        "canonical-mismatch",
        "blocked-critical",
        "mixed-content",
    ])


@dataclass
class GateResult:
    passed: bool
    reasons: list[str]
    exit_code: int


def evaluate(audit: SiteAudit, t: GateThresholds) -> GateResult:
    reasons: list[str] = []

    # Score checks.
    overall = audit.overall_score()
    cats = audit.overall_scores()
    if overall < t.min_overall:
        reasons.append(f"overall score {overall} < {t.min_overall}")
    for k, floor in (
        ("performance", t.min_performance),
        ("seo", t.min_seo),
        ("security", t.min_security),
        ("accessibility", t.min_accessibility),
        ("best_practices", t.min_best_practices),
    ):
        if not floor:
            continue
        score = cats.get(k)
        if score is None:
            # Performance is omitted entirely when no page yielded lab metrics.
            # Still fail the gate — an unmeasurable run is not a passing run —
            # but say so rather than reporting a 0 that was never measured.
            reasons.append(f"{k} score not measured (threshold {floor})")
        elif score < floor:
            reasons.append(f"{k} score {score} < {floor}")

    # Finding counts.
    totals = audit.finding_totals()
    if t.max_critical is not None and totals["critical"] > t.max_critical:
        reasons.append(f"{totals['critical']} critical findings > {t.max_critical}")
    if t.max_warnings is not None and totals["warning"] > t.max_warnings:
        reasons.append(f"{totals['warning']} warning findings > {t.max_warnings}")

    # HTTP status counts.
    s_404 = sum(1 for p in audit.pages if p.status == 404)
    s_5xx = sum(1 for p in audit.pages if 500 <= p.status < 600)
    if t.max_404s is not None and s_404 > t.max_404s:
        reasons.append(f"{s_404} 404s > {t.max_404s}")
    if t.max_5xxs is not None and s_5xx > t.max_5xxs:
        reasons.append(f"{s_5xx} 5xx > {t.max_5xxs}")

    # Always-fail codes.
    for code in t.fail_on_codes:
        hits = sum(1 for p in audit.pages for f in p.findings if f.code == code)
        if hits > 0:
            reasons.append(f"'{code}' present on {hits} page(s)")

    passed = not reasons
    return GateResult(
        passed=passed,
        reasons=reasons,
        exit_code=EXIT_OK if passed else EXIT_GATE_FAIL,
    )


def format_result(r: GateResult) -> str:
    if r.passed:
        return "CI gate: PASS"
    bullets = "\n".join(f"  - {reason}" for reason in r.reasons)
    return f"CI gate: FAIL (exit {r.exit_code})\n{bullets}"
