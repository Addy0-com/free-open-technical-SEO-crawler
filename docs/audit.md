# Audit pipeline

The audit pipeline is an opt-in second pass that runs after the static-HTML
crawl. It renders eligible URLs in a headless Chromium, diffs the rendered
DOM against the raw HTML Google sees before JavaScript runs, measures Core
Web Vitals, computes a Lighthouse-12-compatible Performance score locally,
runs accessibility / best-practices / security checks, and writes a
self-contained HTML audit report (plus optional JSON sidecar).

## Install

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

Only Chromium is required. About ~200MB one-time download.

> For *which* audit to run for a given goal (and how to read the results), see
> the task-oriented [`playbooks.md`](./playbooks.md). This file is the
> reference for what every `--render` check does and how scoring works.

## Quick start

```bash
# Crawl + render a sample of 20 URLs + write HTML report.
python crawler.py \
  --mode spider --seed https://example.com \
  --output audit.xlsx \
  --render --report-html audit.html
```

Open `audit.html` in a browser. It's a single self-contained file — no
external assets — safe to email or attach to Slack.

## Flags

| Flag | Purpose |
|---|---|
| `--render` | Enable the render pass (opt-in; crawl is unchanged without it). |
| `--render-sample N` | Cap rendered URLs (default 20). Playwright is slow; keep small. |
| `--render-all` | Render every eligible URL. |
| `--render-concurrency N` | Parallel headless contexts (default 2). |
| `--render-timeout N` | Per-URL render timeout seconds (default 30). |
| `--render-desktop` | Use desktop preset. Default is mobile (Googlebot is mobile-first). |
| `--report-html PATH` | Write a self-contained HTML audit. |
| `--report-json PATH` | Write a JSON sidecar for programmatic consumption. |
| `--psi-key KEY` | Enrich top-N URLs with PSI (free; see `docs/google-apis.md`). |
| `--psi-sample N` | Number of URLs to enrich via PSI (default 10). |
| `--crux-key KEY` | CrUX field-data enrichment (free). |
| `--ci` | Evaluate CI gate; exit code 10 on failure. |
| `--ci-min-overall N` | Min overall score (0-100). |
| `--ci-min-performance N` | Min Performance category score. |
| `--ci-min-seo N` | Min SEO category score. |
| `--ci-min-security N` | Min Security category score. |
| `--ci-min-accessibility N` | Min Accessibility category score. |
| `--ci-min-best-practices N` | Min Best Practices category score. |
| `--ci-max-critical N` | Max total critical findings. |
| `--ci-max-warnings N` | Max total warnings. |
| `--ci-max-404s N` | Max 4xx status pages. |
| `--ci-max-5xxs N` | Max 5xx status pages. |

## What gets checked

### Raw-vs-rendered diff (`seo_crawler/jsseo.py`)

- **soft-404** — 200 OK but rendered page looks like a 404.
- **robots-injected-noindex** — JS injects `noindex` after a 200 response
  (Google's documented trap; noindex may be ignored in this case).
- **canonical-mismatch** — raw canonical differs from rendered canonical.
- **canonical-injected-late** — canonical only present after JS.
- **title-injected-late** / **meta-desc-injected-late** — missing in raw HTML.
- **fragment-routes** — `<a href="#/...">` instead of History API URLs.
- **link-delta** — warning if 10+ internal links are only in rendered DOM.
- **lazy-above-fold** — `loading="lazy"` on the first 3 images (delays LCP).
- **hydration-cost-high** / **-medium** — JS transfer size ≥ 1.5 MB / 1.0 MB.
- **blocked-critical** — critical script/stylesheet/document failed to load.
- **render-pattern** classification: `SSR-Hydrate` / `CSR` / `Static` / `SSR/SSG`.
- **framework detection**: Next.js, Nuxt, SvelteKit, Remix, Astro, Qwik,
  Gatsby, Angular, Vue SSR, React, Solid.

### Accessibility (`seo_crawler/a11y.py`)

- `html-no-lang` / `html-invalid-lang`
- `img-missing-alt`
- `form-input-unlabelled`
- `interactive-no-name`
- `heading-skip` / `no-h1` / `multiple-h1` / `no-headings`
- `duplicate-ids`
- `positive-tabindex`
- `no-main-landmark`

### Best practices (`seo_crawler/bp.py`)

- `dom-too-large` / `dom-large` / `dom-deep`
- `render-blocking-script` (head scripts without async/defer/module)
- `deprecated-html` (`<font>`, `<center>`, etc.)
- `no-charset` / `no-viewport`
- `img-no-dimensions` (CLS risk)
- `legacy-image-format` (JPEG/PNG without WebP/AVIF fallback)

### Security (`seo_crawler/bp.py`)

- `no-csp` / `csp-unsafe-inline`
- `no-clickjack-protection` (no X-Frame-Options and no CSP frame-ancestors)
- `no-hsts`
- `no-referrer-policy`
- `no-nosniff`
- `target-blank-noopener`
- `mixed-content`

## Performance scoring

Computed locally using Lighthouse 12's log-normal curves. Weights:

| Metric | Weight | Mobile p10 / p50 | Desktop p10 / p50 |
|---|---|---|---|
| LCP | 25% | 2500 / 4000 ms | 1200 / 2400 ms |
| TBT | 30% | 200 / 600 ms | 150 / 350 ms |
| CLS | 25% | 0.1 / 0.25 | 0.1 / 0.25 |
| FCP | 10% | 1800 / 3000 ms | 900 / 1600 ms |
| SI  | 10% | 3387 / 5800 ms | 1311 / 2300 ms |

Speed Index needs a filmstrip we don't collect; when SI is absent, its 10%
weight is redistributed across the remaining metrics (explicit deviation
from Lighthouse, flagged in the raw payload).

TBT is approximated from long-task entries in the window
`[FCP, load + 2000ms]`. Lighthouse uses `[FCP, TTI]` which needs trace
analysis. For the canonical TBT, pass `--psi-key` to enrich top-N URLs.

## 5-category rubric

Per-page audit score = weighted mean of:

| Category | Weight | Source |
|---|---|---|
| Performance | 20% | Lighthouse-compatible Performance score |
| SEO | 20% | findings (soft-404, robots-injected-noindex, etc.) |
| Security | 25% | findings (CSP, HSTS, mixed content, etc.) |
| Accessibility | 20% | findings (alt, labels, landmarks, etc.) |
| Best Practices | 15% | findings (DOM size, deprecated HTML, etc.) |

Finding-based categories start at 100 and subtract:
- 20 per critical
- 5 per warning
- 1 per info

Color bands match Lighthouse exactly: 90–100 good (green), 50–89
needs-improvement (orange), 0–49 poor (red).

## Library API

For the orchestration webapp, use the package directly — no CLI needed:

```python
import asyncio
from seo_crawler.orchestrator import AuditConfig, run_audit_async

rows = [...]  # rows produced by crawler.py, or your own source
cfg = AuditConfig(
    site="example.com",
    render_sample=20,
    render_mobile=True,
    psi_api_key=os.getenv("PSI_KEY", ""),
    report_html_path=Path("audit.html"),
    report_json_path=Path("audit.json"),
)
site_audit, gate = asyncio.run(run_audit_async(rows, cfg))
print(site_audit.overall_score(), site_audit.overall_scores())
```

`SiteAudit` and `PageAudit` are plain dataclasses — easy to serialise.

## Rendering: important caveats

- **Not a full Lighthouse run.** We collect the same metrics using the same
  scoring curves, but Lighthouse's throttling (4x CPU, Slow 4G), TTI
  computation, and Speed Index filmstrip require the full Lighthouse engine.
  For numbers that match PSI/PageSpeed.web.dev exactly, use `--psi-key`.
- **Per-URL cost is 5–15 seconds** at default concurrency. Plan accordingly.
- **JavaScript execution is real.** The crawler will trigger analytics,
  tracking, and any auto-submit forms. Use a staging environment or a
  dedicated User-Agent that your tracking excludes.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Crawl + audit + gate all passed |
| 1 | Runtime error (bug, network, etc.) — investigate |
| 2 | CLI args invalid |
| 3 | Auth expired mid-crawl |
| 10 | CI gate failed (distinct from runtime errors) |
