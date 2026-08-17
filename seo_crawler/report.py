"""Self-contained HTML audit report.

One file out, inline CSS + JS, no external assets. Intended to be emailed or
served by the orchestration webapp. No Jinja2 dependency — pure string
formatting so we own the template stack.

Color bands match Lighthouse:
    >=90  good (green)
    50..89 needs-improvement (orange)
    <50   poor (red)
"""

from __future__ import annotations

import csv
import html
import json
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .jsseo import Finding
from .scoring import AuditScore, PerformanceScore, score_band


@dataclass
class PageAudit:
    """One row in the HTML report."""
    url: str
    final_url: str = ""
    status: int = 0
    render_pattern: str = ""
    frameworks: list[str] = field(default_factory=list)
    title: str = ""
    meta_description: str = ""
    # Metrics (raw, ms or unitless)
    ttfb_ms: Optional[float] = None
    fcp_ms: Optional[float] = None
    lcp_ms: Optional[float] = None
    inp_ms: Optional[float] = None       # field-only (CrUX/PSI); no local lab INP
    cls: Optional[float] = None
    tbt_ms: Optional[float] = None
    js_bytes: int = 0
    resource_bytes: int = 0
    # Scores
    performance_score: Optional[int] = None
    audit: Optional[AuditScore] = None
    findings: list[Finding] = field(default_factory=list)
    render_time_ms: int = 0
    preset: str = "mobile"


@dataclass
class SiteAudit:
    site: str
    generated_at: str
    pages: list[PageAudit]
    config_note: str = ""

    def overall_scores(self) -> dict[str, int]:
        """Median category scores across pages.

        A category with no measurable values on any page is omitted rather than
        reported as 0. Only performance can hit this — the finding-based
        categories always score. Callers must treat a missing key as "not
        measured", never as a zero.
        """
        cats = ["performance", "seo", "security", "accessibility", "best_practices"]
        out: dict[str, int] = {}
        for c in cats:
            vals = [p.audit.categories[c] for p in self.pages
                    if p.audit and c in p.audit.categories]
            if vals:
                out[c] = int(round(sorted(vals)[len(vals) // 2]))
        return out

    def overall_score(self) -> int:
        vals = [p.audit.overall for p in self.pages if p.audit]
        if not vals:
            return 0
        return int(round(sorted(vals)[len(vals) // 2]))

    def finding_totals(self) -> dict[str, int]:
        totals = {"critical": 0, "warning": 0, "info": 0}
        for p in self.pages:
            for f in p.findings:
                if f.severity in totals:
                    totals[f.severity] += 1
        return totals

    def top_findings(self, limit: int = 10) -> list[tuple[str, int, str, str]]:
        """Group by (code, severity, message), return top-N by count."""
        agg: dict[tuple[str, str, str], int] = {}
        for p in self.pages:
            for f in p.findings:
                k = (f.code, f.severity, f.message)
                agg[k] = agg.get(k, 0) + 1
        ranked = sorted(agg.items(), key=lambda kv: -kv[1])[:limit]
        return [(code, count, sev, msg) for (code, sev, msg), count in ranked]


# ---------- rendering ----------

_STYLE = r"""
:root {
  --bg: #f6f7f9;
  --card: #ffffff;
  --fg: #0f172a;
  --muted: #64748b;
  --border: #e2e8f0;
  --good: #0f8a4a;
  --good-bg: #e6f4ec;
  --ni: #c76a02;
  --ni-bg: #fdf2e3;
  --poor: #c62828;
  --poor-bg: #fde8e7;
  --accent: #1f6feb;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0b1220;
    --card: #111a2e;
    --fg: #e2e8f0;
    --muted: #94a3b8;
    --border: #1f2a44;
    --good: #34d39a;
    --good-bg: #0f2a22;
    --ni: #f2a254;
    --ni-bg: #2a1f0f;
    --poor: #f87171;
    --poor-bg: #2a1414;
    --accent: #60a5fa;
  }
}
* { box-sizing: border-box; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
               "Helvetica Neue", Arial, sans-serif;
  margin: 0;
  padding: 32px;
  background: var(--bg);
  color: var(--fg);
  line-height: 1.5;
}
h1 { margin: 0 0 4px 0; font-size: 24px; }
h2 { margin: 32px 0 12px 0; font-size: 18px; }
.sub { color: var(--muted); font-size: 14px; }
.card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 20px;
  margin-bottom: 20px;
}
.score-row { display: flex; gap: 16px; flex-wrap: wrap; }
.score {
  flex: 1 1 140px;
  min-width: 140px;
  padding: 16px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--card);
}
.score .label { font-size: 12px; color: var(--muted); text-transform: uppercase;
                letter-spacing: 0.5px; }
.score .value { font-size: 32px; font-weight: 600; margin-top: 4px; }
.score .band { font-size: 12px; margin-top: 4px; }
.band-good { color: var(--good); }
.band-needs-improvement { color: var(--ni); }
.band-poor { color: var(--poor); }
.bg-good { background: var(--good-bg); border-color: var(--good); }
.bg-needs-improvement { background: var(--ni-bg); border-color: var(--ni); }
.bg-poor { background: var(--poor-bg); border-color: var(--poor); }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); }
th { font-weight: 600; color: var(--muted); font-size: 12px; text-transform: uppercase; }
tr:last-child td { border-bottom: none; }
.pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  vertical-align: middle;
}
.pill-critical { background: var(--poor-bg); color: var(--poor); }
.pill-warning { background: var(--ni-bg); color: var(--ni); }
.pill-info { background: var(--good-bg); color: var(--good); }
.sev-critical td { }
details { margin: 8px 0; }
summary { cursor: pointer; font-weight: 500; padding: 8px 0; }
summary:hover { color: var(--accent); }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
               gap: 8px; margin: 12px 0; }
.metric-grid .m { background: var(--bg); border: 1px solid var(--border);
                  border-radius: 8px; padding: 8px 12px; }
.metric-grid .m .k { font-size: 11px; color: var(--muted); text-transform: uppercase; }
.metric-grid .m .v { font-size: 16px; font-weight: 600; }
.finding { padding: 8px 12px; border-left: 3px solid var(--muted);
           margin: 4px 0; background: var(--bg); }
.finding.critical { border-left-color: var(--poor); }
.finding.warning { border-left-color: var(--ni); }
.finding.info { border-left-color: var(--muted); }
.finding .code { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco,
                 Consolas, monospace; font-size: 11px; color: var(--muted); }
.finding .msg { margin: 2px 0; }
.finding .detail { font-size: 12px; color: var(--muted); }
.kbd {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  background: var(--bg);
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--border);
}
footer { margin-top: 48px; font-size: 12px; color: var(--muted); text-align: center; }
"""


def _fmt_ms(v: Optional[float]) -> str:
    if v is None:
        return "—"
    if v >= 1000:
        return f"{v / 1000:.2f} s"
    return f"{int(round(v))} ms"


def _fmt_cls(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"{v:.3f}"


def _fmt_bytes(b: int) -> str:
    if b <= 0:
        return "—"
    if b >= 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    if b >= 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b} B"


def _score_card(label: str, score: int) -> str:
    band = score_band(score)
    return (
        f'<div class="score bg-{band}">'
        f'<div class="label">{html.escape(label)}</div>'
        f'<div class="value band-{band}">{score}</div>'
        f'<div class="band band-{band}">{band.replace("-", " ")}</div>'
        f'</div>'
    )


def _finding_block(f: Finding) -> str:
    return (
        f'<div class="finding {html.escape(f.severity)}">'
        f'<span class="code">{html.escape(f.code)}</span> '
        f'<span class="pill pill-{html.escape(f.severity)}">{html.escape(f.severity)}</span>'
        f'<div class="msg">{html.escape(f.message)}</div>'
        + (f'<div class="detail">{html.escape(f.detail)}</div>' if f.detail else "")
        + '</div>'
    )


def _page_details(p: PageAudit) -> str:
    metrics = (
        '<div class="metric-grid">'
        f'<div class="m"><div class="k">TTFB</div><div class="v">{_fmt_ms(p.ttfb_ms)}</div></div>'
        f'<div class="m"><div class="k">FCP</div><div class="v">{_fmt_ms(p.fcp_ms)}</div></div>'
        f'<div class="m"><div class="k">LCP</div><div class="v">{_fmt_ms(p.lcp_ms)}</div></div>'
        f'<div class="m"><div class="k">INP</div><div class="v">{_fmt_ms(p.inp_ms)}</div></div>'
        f'<div class="m"><div class="k">TBT</div><div class="v">{_fmt_ms(p.tbt_ms)}</div></div>'
        f'<div class="m"><div class="k">CLS</div><div class="v">{_fmt_cls(p.cls)}</div></div>'
        f'<div class="m"><div class="k">JS bytes</div><div class="v">{_fmt_bytes(p.js_bytes)}</div></div>'
        f'<div class="m"><div class="k">Total bytes</div><div class="v">{_fmt_bytes(p.resource_bytes)}</div></div>'
        f'<div class="m"><div class="k">Pattern</div><div class="v">{html.escape(p.render_pattern or "—")}</div></div>'
        '</div>'
    )
    frameworks = ""
    if p.frameworks:
        frameworks = (
            '<p class="sub">Frameworks detected: '
            + ", ".join(f'<span class="kbd">{html.escape(n)}</span>' for n in p.frameworks)
            + '</p>'
        )
    findings_html = "".join(_finding_block(f) for f in p.findings) or \
        '<p class="sub">No findings.</p>'
    cat_scores = ""
    if p.audit:
        cat_scores = (
            '<div class="score-row" style="margin:12px 0">'
            + "".join(_score_card(k.replace("_", " ").title(), v)
                      for k, v in p.audit.categories.items())
            + '</div>'
        )
    return metrics + frameworks + cat_scores + findings_html


def render_html(audit: SiteAudit) -> str:
    overall = audit.overall_score()
    cats = audit.overall_scores()
    totals = audit.finding_totals()
    top = audit.top_findings(10)

    # Top bar
    head_html = (
        '<div class="card">'
        f'<h1>SEO Audit — {html.escape(audit.site)}</h1>'
        f'<div class="sub">Generated {html.escape(audit.generated_at)} · '
        f'{len(audit.pages)} page(s) · '
        f'<span class="pill pill-critical">{totals["critical"]} critical</span> '
        f'<span class="pill pill-warning">{totals["warning"]} warning</span> '
        f'<span class="pill pill-info">{totals["info"]} info</span></div>'
        + (f'<p class="sub">{html.escape(audit.config_note)}</p>' if audit.config_note else "")
        + '<div class="score-row" style="margin-top:16px">'
        + _score_card("Overall", overall)
        + "".join(_score_card(k.replace("_", " ").title(), v) for k, v in cats.items())
        + '</div></div>'
    )

    # Top findings
    top_rows = "".join(
        f'<tr><td><span class="pill pill-{html.escape(sev)}">{html.escape(sev)}</span></td>'
        f'<td><span class="code">{html.escape(code)}</span></td>'
        f'<td>{html.escape(msg)}</td>'
        f'<td style="text-align:right">{count}</td></tr>'
        for code, count, sev, msg in top
    ) or '<tr><td colspan="4" class="sub">No findings.</td></tr>'
    top_html = (
        '<div class="card"><h2>Top findings</h2>'
        '<table><thead><tr><th>Severity</th><th>Code</th>'
        '<th>Message</th><th style="text-align:right">Pages</th></tr></thead>'
        f'<tbody>{top_rows}</tbody></table></div>'
    )

    # Per-page table
    page_rows = []
    for i, p in enumerate(audit.pages):
        perf = p.performance_score if p.performance_score is not None else "—"
        perf_band = score_band(p.performance_score) if p.performance_score is not None else "poor"
        crit = sum(1 for f in p.findings if f.severity == "critical")
        warn = sum(1 for f in p.findings if f.severity == "warning")
        row = (
            f'<tr>'
            f'<td style="max-width:420px;overflow:hidden;text-overflow:ellipsis">'
            f'<details><summary>{html.escape(p.url[:120])}</summary>{_page_details(p)}</details></td>'
            f'<td>{p.status or "—"}</td>'
            f'<td>{html.escape(p.render_pattern or "—")}</td>'
            f'<td><span class="band-{perf_band}">{perf}</span></td>'
            f'<td>{_fmt_ms(p.lcp_ms)}</td>'
            f'<td>{_fmt_ms(p.inp_ms)}</td>'
            f'<td>{_fmt_ms(p.tbt_ms)}</td>'
            f'<td>{_fmt_cls(p.cls)}</td>'
            f'<td>{crit}</td>'
            f'<td>{warn}</td>'
            f'</tr>'
        )
        page_rows.append(row)
    pages_html = (
        '<div class="card"><h2>Pages</h2>'
        '<table><thead><tr>'
        '<th>URL</th><th>Status</th><th>Pattern</th><th>Perf</th>'
        '<th>LCP</th><th>INP</th><th>TBT</th><th>CLS</th><th>Crit</th><th>Warn</th>'
        '</tr></thead><tbody>'
        + "".join(page_rows)
        + '</tbody></table></div>'
    )

    return (
        '<!DOCTYPE html><html lang="en"><head>'
        '<meta charset="utf-8">'
        f'<title>SEO Audit — {html.escape(audit.site)}</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<style>{_STYLE}</style>'
        '</head><body>'
        + head_html + top_html + pages_html
        + f'<footer>seo-crawler audit · {html.escape(audit.generated_at)}</footer>'
        '</body></html>'
    )


def write_report(audit: SiteAudit, path: Path) -> None:
    path.write_text(render_html(audit), encoding="utf-8")


def write_report_json(audit: SiteAudit, path: Path) -> None:
    """Sidecar JSON for programmatic consumption by the orchestration webapp."""
    def default(o):
        if hasattr(o, "__dict__"):
            return o.__dict__
        return str(o)
    payload = {
        "site": audit.site,
        "generated_at": audit.generated_at,
        "overall_score": audit.overall_score(),
        "category_scores": audit.overall_scores(),
        "finding_totals": audit.finding_totals(),
        "top_findings": [
            {"code": c, "count": n, "severity": s, "message": m}
            for c, n, s, m in audit.top_findings(50)
        ],
        "pages": [asdict(p) for p in audit.pages],
    }
    path.write_text(json.dumps(payload, default=default, indent=2), encoding="utf-8")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- CSV ----------

# One row per page. Flat schema suitable for pivot tables / BI tools.
PAGE_CSV_COLUMNS = [
    "url", "final_url", "status", "render_pattern", "frameworks",
    "title", "meta_description",
    "ttfb_ms", "fcp_ms", "lcp_ms", "inp_ms", "cls", "tbt_ms",
    "js_bytes", "resource_bytes",
    "performance_score", "overall_score",
    "score_performance", "score_seo", "score_security",
    "score_accessibility", "score_best_practices",
    "findings_critical", "findings_warning", "findings_info",
    "render_time_ms", "preset",
]


def write_report_csv(audit: "SiteAudit", path: Path) -> None:
    """Per-page metrics + scores, one row per URL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(PAGE_CSV_COLUMNS)
        for p in audit.pages:
            cats = p.audit.categories if p.audit else {}
            counts = Counter(f.severity for f in p.findings)
            w.writerow([
                p.url, p.final_url, p.status, p.render_pattern,
                ",".join(p.frameworks),
                p.title, p.meta_description,
                _csv_num(p.ttfb_ms), _csv_num(p.fcp_ms), _csv_num(p.lcp_ms),
                _csv_num(p.inp_ms), _csv_num(p.cls), _csv_num(p.tbt_ms),
                p.js_bytes or "", p.resource_bytes or "",
                p.performance_score if p.performance_score is not None else "",
                p.audit.overall if p.audit else "",
                cats.get("performance", ""), cats.get("seo", ""),
                cats.get("security", ""), cats.get("accessibility", ""),
                cats.get("best_practices", ""),
                counts.get("critical", 0), counts.get("warning", 0),
                counts.get("info", 0),
                p.render_time_ms, p.preset,
            ])


FINDINGS_CSV_COLUMNS = ["url", "severity", "category", "code", "message", "detail"]


def write_findings_csv(audit: "SiteAudit", path: Path) -> None:
    """One row per finding — long format, easy to group-by in a sheet."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FINDINGS_CSV_COLUMNS)
        for p in audit.pages:
            for f in p.findings:
                w.writerow([p.url, f.severity, f.category, f.code,
                            f.message, f.detail])


def _csv_num(v: Optional[float]) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, float):
        return f"{v:.3f}" if abs(v) < 10 else f"{v:.1f}"
    return str(v)


# ---------- Markdown ----------

def write_report_markdown(audit: "SiteAudit", path: Path) -> None:
    """Narrative audit summary. Readable in any markdown viewer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_render_markdown(audit), encoding="utf-8")


def _md_band(score: int) -> str:
    band = score_band(score)
    icon = {"good": "🟢", "needs-improvement": "🟠", "poor": "🔴"}.get(band, "⚪")
    return f"{icon} {score}"


def _md_ms(v: Optional[float]) -> str:
    if v is None:
        return "—"
    if v >= 1000:
        return f"{v / 1000:.2f} s"
    return f"{int(round(v))} ms"


def _md_cls(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:.3f}"


def _md_bytes(b: int) -> str:
    if not b or b <= 0:
        return "—"
    if b >= 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    if b >= 1024:
        return f"{b / 1024:.0f} KB"
    return f"{b} B"


def _percentile(vals: list, pct: float) -> Optional[float]:
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    vals = sorted(vals)
    idx = min(int(len(vals) * pct), len(vals) - 1)
    return vals[idx]


def _render_markdown(audit: "SiteAudit") -> str:
    overall = audit.overall_score()
    cats = audit.overall_scores()
    totals = audit.finding_totals()
    top = audit.top_findings(15)

    lines: list[str] = []
    lines.append(f"# SEO audit — {audit.site}")
    lines.append("")
    lines.append(f"_Generated {audit.generated_at} · "
                 f"{len(audit.pages)} page(s) rendered_")
    if audit.config_note:
        lines.append(f"_{audit.config_note}_")
    lines.append("")

    # Scores
    lines.append("## Scores")
    lines.append("")
    lines.append("| Category | Score |")
    lines.append("|---|---|")
    lines.append(f"| **Overall** | {_md_band(overall)} |")
    for k in ("performance", "seo", "security", "accessibility", "best_practices"):
        label = k.replace("_", " ").title()
        if k not in cats:
            lines.append(f"| {label} | not measured |")
        else:
            lines.append(f"| {label} | {_md_band(cats[k])} |")
    lines.append("")

    # Finding totals
    lines.append("## Findings")
    lines.append("")
    lines.append(f"- 🔴 **Critical:** {totals['critical']}")
    lines.append(f"- 🟠 **Warning:** {totals['warning']}")
    lines.append(f"- ⚪ **Info:** {totals['info']}")
    lines.append("")

    # Top findings
    lines.append("### Most frequent issues")
    lines.append("")
    lines.append("| Severity | Code | Pages | Message |")
    lines.append("|---|---|---:|---|")
    for code, count, sev, msg in top:
        icon = {"critical": "🔴", "warning": "🟠", "info": "⚪"}.get(sev, "")
        lines.append(f"| {icon} {sev} | `{code}` | {count} | {msg} |")
    lines.append("")

    # CWV distribution
    lines.append("## Core Web Vitals (mobile lab)")
    lines.append("")
    lines.append("| Metric | p50 | p75 | p95 | Threshold (good) |")
    lines.append("|---|---|---|---|---|")
    for label, attr, fmt, good in (
        ("TTFB", "ttfb_ms", _md_ms, "≤ 800 ms"),
        ("FCP", "fcp_ms", _md_ms, "≤ 1800 ms"),
        ("LCP", "lcp_ms", _md_ms, "≤ 2500 ms"),
        ("INP", "inp_ms", _md_ms, "≤ 200 ms (field)"),
        ("TBT", "tbt_ms", _md_ms, "≤ 200 ms"),
        ("CLS", "cls", _md_cls, "≤ 0.1"),
    ):
        vals = [getattr(p, attr) for p in audit.pages]
        lines.append(
            f"| {label} | {fmt(_percentile(vals, 0.5))} "
            f"| {fmt(_percentile(vals, 0.75))} "
            f"| {fmt(_percentile(vals, 0.95))} | {good} |"
        )
    lines.append("")

    # Render pattern
    patterns = Counter(p.render_pattern for p in audit.pages if p.render_pattern)
    frameworks = Counter()
    for p in audit.pages:
        for fw in p.frameworks:
            frameworks[fw] += 1
    lines.append("## Rendering")
    lines.append("")
    if patterns:
        parts = ", ".join(f"**{k}** × {v}" for k, v in patterns.most_common())
        lines.append(f"- Render patterns: {parts}")
    if frameworks:
        parts = ", ".join(f"**{k}** × {v}" for k, v in frameworks.most_common())
        lines.append(f"- Frameworks detected: {parts}")
    else:
        lines.append("- No JS framework markers detected.")
    lines.append("")

    # Per-page table
    lines.append("## Per-page scores")
    lines.append("")
    lines.append("| URL | Status | Pattern | Perf | LCP | TBT | CLS | Crit | Warn |")
    lines.append("|---|---:|---|---:|---|---|---|---:|---:|")
    for p in audit.pages:
        crit = sum(1 for f in p.findings if f.severity == "critical")
        warn = sum(1 for f in p.findings if f.severity == "warning")
        perf = p.performance_score if p.performance_score is not None else "—"
        lines.append(
            f"| {p.url} | {p.status or '—'} | {p.render_pattern or '—'} "
            f"| {perf} | {_md_ms(p.lcp_ms)} | {_md_ms(p.tbt_ms)} "
            f"| {_md_cls(p.cls)} | {crit} | {warn} |"
        )
    lines.append("")

    # Pages with critical findings — drill-down
    pages_with_critical = [p for p in audit.pages
                           if any(f.severity == "critical" for f in p.findings)]
    if pages_with_critical:
        lines.append("## Pages with critical findings")
        lines.append("")
        for p in pages_with_critical:
            lines.append(f"### {p.url}")
            lines.append("")
            lines.append(f"_Perf {p.performance_score if p.performance_score is not None else '—'} "
                         f"· LCP {_md_ms(p.lcp_ms)} · TBT {_md_ms(p.tbt_ms)} "
                         f"· CLS {_md_cls(p.cls)} · JS {_md_bytes(p.js_bytes)}_")
            lines.append("")
            for f in p.findings:
                if f.severity != "critical":
                    continue
                lines.append(f"- 🔴 `{f.code}` — {f.message}"
                             + (f" · _{f.detail}_" if f.detail else ""))
            # Notable warnings too, cap at 5
            warnings = [f for f in p.findings if f.severity == "warning"][:5]
            for f in warnings:
                lines.append(f"- 🟠 `{f.code}` — {f.message}")
            lines.append("")

    return "\n".join(lines) + "\n"
