# Sample reports

Example output so you can see what the crawler produces before running it.

These were generated against a **synthetic demo site** (a fictional "Northwind
Coffee", served locally) — there is **no real-world data here**. The site is
crafted to exercise the crawler's detections: structured data, analytics /
verification tags, head performance hints, duplicate content, hreflang, the
internal-link graph, and the accessibility / best-practice / security findings.

## What's here

### Quick crawl — `quick-crawl.xlsx`
Spider crawl, **no render pass**. Fast, static-HTML only. The
crawl workbook:
- `internal_all` — one row per page. On-page fields plus the newer columns:
  **Structured Data Types**, **Has BreadcrumbList**, **Has LocalBusiness**,
  **GA4 Present**, **GSC/Bing Verification**, **Has Preconnect / Font Preload**,
  **Legacy Polyfill**.
- `inlinks`, `outlinks_external`, `redirects` — the link graph (crawl depth,
  orphans, broken outlinks).

Produced with:
```
python crawler.py --mode spider --seed https://www.example.com/ \
  --output quick-crawl.xlsx --check-external
```

### Full audit — `full-audit-report.*` + `full-audit-*.csv`
Spider crawl **with the render pass** (headless Chromium). Adds Core Web
Vitals, the raw-vs-rendered diff, and the five-category scoring.
- **`full-audit-report.html`** — the shareable, self-contained report. Open it
  in a browser. Per-page metric grid, category scores, findings.
- **`full-audit-report.json`** — same data, for programmatic use.
- **`full-audit-pages.csv`** — one row per page: CWV (incl. **INP**), scores,
  finding counts.
- **`full-audit-findings.csv`** — one row per finding (severity, category,
  code, page) — e.g. `no-hsts`, `no-csp`, `img-missing-alt`, `no-viewport`,
  `legacy-image-format`, `heading-skip`.

Produced with:
```
python crawler.py --mode spider --seed https://www.example.com/ \
  --output full-audit.xlsx --render --render-all \
  --report-html full-audit-report.html --report-json full-audit-report.json \
  --report-csv full-audit-pages.csv --findings-csv full-audit-findings.csv
```

## Notes
- **INP** is field-only (it has no local lab metric). In these samples it shows
  `—`; pass `--psi-key` or `--crux-key` to populate it from Google CrUX data.
- Core Web Vitals here are from a fast local render, so the numbers are
  illustrative, not representative of a production site. For numbers that match
  pagespeed.web.dev, add `--psi-key` (see `../google-apis.md`).
- See `../checklist-coverage.md` for exactly which SEO-checklist items each
  column / finding answers.
