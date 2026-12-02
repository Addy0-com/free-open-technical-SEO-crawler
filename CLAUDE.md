# CLAUDE.md

Guidance for Claude Code when helping a user run **technical SEO workflows**
with this repo. This is a template: a single-operator crawler + a shared
audit engine that you (Claude) drive from the CLI on the user's behalf.

When a user describes an SEO goal in plain language ("audit my site", "find
duplicate content", "is my JS hurting SEO?"), map it to one of the workflows
in **§ Playbook** below, run the command, then **read the produced report/CSV
and summarise the findings** — don't just hand back a file path.

## What's in this repo

| Path | What it is |
|---|---|
| `crawler.py` | CLI entry point. Crawl (list/spider/sitemap) → structured one-row-per-URL `.xlsx`, plus opt-in render + audit reports. |
| `seo_crawler/` | The audit engine (importable library). `jsseo.py` raw-vs-rendered diff, `a11y.py`, `bp.py` (best-practices + security), `psi.py`/`render.py`/`scoring.py` CWV, `orchestrator.py` library API, `report.py` report writers, `api.py` FastAPI service. |
| `examples/link-extraction/` | Standalone example of the generic CSS-selector extractor, applied to auditing nav + footer links. See its `README.md`. |
| `examples/schema-audit/` | Standalone schema-markup-only audit: reads JSON-LD, Microdata and RDFa, checks Google's required properties, flags markup that earns no rich result. See its `README.md`. |
| `docs/audit.md` | **Canonical** audit-pipeline reference (all `--render` checks, scoring, exit codes). |
| `docs/client-audit-workflow.md` | **Read before building a client deliverable.** Gather order, workbook/tab column specs, and the judgement calls that produce wrong recommendations. |
| `README.md` | **Canonical** CLI reference (modes, auth, flags, output columns). |
| `docs/sample-reports/` | Generated sample output (quick crawl + full audit) from a synthetic demo site — show users what finished reports look like. |
| `docs/google-apis.md` | How to get/scope `PSI_API_KEY` and `CRUX_API_KEY`. |

## Setup (one-time, do this first if `.venv` is missing)

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium   # only needed for --render workflows
cp .env.example .env                      # only if using --auth shopify
```

Always run `crawler.py` and the `examples/` scripts **from the repo root**
with the venv active.

## Playbook — intent → command

Pick `--mode` by what the user gives you: a URL list (`list`), a sitemap URL
(`sitemap`), or a single seed to crawl outward from (`spider`). Reports are
produced when `--render` **or any `--report-*` flag** is present.

> **Full job-oriented reference:** [`docs/playbooks.md`](docs/playbooks.md) —
> each scenario below with the exact output columns/findings to read, an impact
> ordering (indexability & content duplication first; metadata length/pixel
> width last), and the extension areas where connectors would add the most
> (schema validation, sitemap coverage, migration checks, and a **GSC
> keyword-relevancy / search-intent connector**). The entries here are the
> short version.

### Full technical audit
Crawl + render + score across all five categories (Performance, SEO,
Security, Accessibility, Best Practices), HTML report for humans + JSON for you.
```bash
python crawler.py --mode spider --seed https://example.com \
  --output audit.xlsx --render \
  --report-html audit.html --report-json audit.json --findings-csv findings.csv
```
Then read `audit.json` / `findings.csv` and summarise top findings + scores.
For exact PageSpeed-matching numbers add `--psi-key $PSI_API_KEY`. Full check
list and scoring rubric: `docs/audit.md`.

### Crawl / scrape (structured site data)
No render — fast. One row per URL with status, indexability, canonical,
titles, meta, headings, schema, security headers (see README § Output columns).
```bash
python crawler.py --mode sitemap --sitemap https://example.com/sitemap.xml --output crawl.xlsx
python crawler.py --mode spider  --seed https://example.com --max-pages 5000 --output crawl.xlsx
```
For **targeted scraping** of any CSS-selected element (e.g. auditing nav/footer
links) use `examples/link-extraction/extract.py --selector "..."`.

### JS rendering view (raw HTML vs rendered DOM)
Diffs what Google's crawler sees pre-JS against the hydrated DOM — surfaces
soft-404s, late-injected canonical/title/noindex, CSR-only links, framework
+ render-pattern (`SSR-Hydrate`/`CSR`/`Static`). All in `jsseo.py`.
```bash
python crawler.py --mode list --input urls.txt --output js.xlsx \
  --render --report-html js.html --findings-csv js-findings.csv
```
Filter `js-findings.csv` for `*-injected-late`, `fragment-routes`, `link-delta`.

### Core Web Vitals / PageSpeed audit
`--render` computes LCP/TBT/CLS/FCP locally with Lighthouse-12 curves (mobile
preset by default — Googlebot is mobile-first; add `--render-desktop` for
desktop). For numbers that match pagespeed.web.dev exactly, add `--psi-key`;
for real-user field data add `--crux-key`.
```bash
python crawler.py --mode list --input urls.txt --output cwv.xlsx --render \
  --psi-key $PSI_API_KEY --psi-sample 10 --report-html cwv.html
```
Caveat (see `docs/audit.md`): local render is not a full Lighthouse run (no
4x CPU throttle / Speed Index). Use `--psi-key` for canonical TBT/SI.

### Web accessibility audit
The Accessibility category is part of the render pass (`a11y.py`: missing alt,
unlabelled inputs, heading order, landmarks, lang, duplicate ids, tabindex).
```bash
python crawler.py --mode spider --seed https://example.com --output a11y.xlsx \
  --render --render-all --report-html a11y.html --findings-csv a11y-findings.csv
```
Grep `a11y-findings.csv` for the `img-missing-alt`, `form-input-unlabelled`,
`heading-skip`, `no-h1`, `no-main-landmark` rules.

### Content issues (duplicates, metadata, unique-content comparison)
Duplicate detection runs **automatically post-crawl — no `--render` needed**.
Every row gets `Is Duplicate` / `Group Size` for Title, Meta Description, H1,
Title+MD, Path+Query, and **Body** (SHA-256 `Body Content Hash` of main visible
text). This is the on-page extraction comparison for unique content.
```bash
python crawler.py --mode spider --seed https://example.com \
  --output content.xlsx --report-csv content.csv
```
To diagnose: read `content.csv` (or the `internal_all` sheet) and report rows
where `Is Duplicate (Body)` is true (thin/duplicate pages), missing/oversized
Title/Meta (use the Length + Pixel Width columns), or `H1 Count` ≠ 1.

### Nav / footer / region link extraction
For "what links are in the nav or footer, and are they consistent site-wide?"
use the generic extractor: `python examples/link-extraction/extract.py --input
urls.txt --selector "footer a[href]" --attr href`. See
`examples/link-extraction/README.md`. (Whole-site internal linking is already in
the spider-mode `inlinks` sheet — this is for one region of the page.)

### Client audit deliverable (a spreadsheet someone acts on)
When the ask is "audit brand X" rather than "run a crawl", the crawl is step one
of about four. Read [`docs/client-audit-workflow.md`](docs/client-audit-workflow.md)
first — it has the gather order, the summary/detail tab column specs, the
disclosure preface an audit needs when you fixed something mid-window, and the
judgement calls that reliably go wrong (bot-blocked links reported as broken,
`Product` schema on a services business, quoting the Performance score without
its caveat, marking a half-fixed item DONE, shipping one finding as three rows).

When the ask is to **close out an audit already shipped** — "did the fixes
work", a post-implementation crawl — go to that doc's § 4. The short version:
archive the previous run, repeat the original gather command *exactly* (a
dropped `--check-external` makes the diff meaningless), never resume into the
old checkpoint, diff the two `.jsonl` runs before rewriting a row, and update
the existing sheet's `Status` rather than starting a second one. A re-crawl
cannot close manual actions, console verification, field CWV, colour contrast
or keyboard operation — those rows keep their Status until re-checked at source.

Client work lives in `clients/<brand>/` — `deliverables/`, `crawl/`, `inputs/`,
`build/`, `archive/`. The whole folder is gitignored: it is real site data.

### Structured data audit (schema only)
`examples/schema-audit/audit_schema.py` reads JSON-LD, Microdata and RDFa,
checks Google's required properties, and classifies each type by whether it can
actually earn a rich result. Use it when the brief is schema-specific, or to go
deeper than the crawl's `Structured Data Types` column.
```bash
python examples/schema-audit/audit_schema.py --sitemap https://example.com/sitemap.xml --format report
```

### CI gate (pass/fail in pipelines)
Add `--ci` plus thresholds; exit code **10** means the gate failed (distinct
from 1 = runtime error). E.g. `--ci --ci-min-performance 80 --ci-max-404s 0`.

## Library API (when scripting instead of shelling out)

```python
from seo_crawler.orchestrator import AuditConfig, run_audit_async
site_audit, gate = asyncio.run(run_audit_async(rows, AuditConfig(site="example.com", ...)))
```
`SiteAudit` / `PageAudit` are plain dataclasses. Full example: `docs/audit.md` § Library API.

## Service mode (optional)

The engine can also run as a FastAPI service (`seo_crawler/api.py`) behind a
webapp's AI tools. That webapp integration (Neon schema, drop-in TypeScript,
contract tests) is maintained separately and isn't part of this template — CLI
and library use need none of it.

## Conventions & gotchas

- **Render is slow** — 5–15s per URL. Default `--render-sample` is 20; only use
  `--render-all` on small sites or warn the user about runtime.
- **`--render` executes JavaScript for real** — it fires analytics, tracking,
  and auto-submit forms. Prefer staging, or a User-Agent the site's analytics
  excludes (`--user-agent` / `CRAWLER_USER_AGENT`).
- **Resumable**: every URL is checkpointed to `<output>.jsonl` before the next
  request. Re-run the **same** command after an interruption — done URLs are
  skipped and the `.xlsx` is rebuilt from the checkpoint.
- **Shopify auth** (`--auth shopify`) signatures expire (3 months at most, no
  renewal); the run aborts on startup if expired. Create a new one under Online
  Store > Preferences > Crawler access. A store in Private mode also needs
  `--storefront-password`; the signature does not open the password page.
- **Outputs are gitignored** — `*.xlsx`, `*.jsonl`, ad-hoc `*.csv` run data and
  the whole of `clients/` are not tracked (sample reports are the exception).
  Only code + docs ship in the template.
- **Always pass `--check-external`** when the deliverable needs outbound link
  status. Without it every external link records a blank status and three
  response-code rows cannot be filled. Easiest flag to forget.
- **Check for error rows after every crawl.** A URL whose fetch failed writes a
  row with `Status Code` 0 rather than vanishing, but nothing warns you:
  `grep -c '"Status Code": 0' <output>.jsonl`.
- **The Performance score reads high by design.** No CPU throttling means TBT is
  0ms everywhere and Speed Index is never collected — 40% of Lighthouse's mobile
  weighting. Trust TTFB/LCP/CLS, not TBT; INP is never measurable in a lab. Use
  `--psi-key` before quoting the number.
- **Don't resume a crawl across a crawler change that adds a column.** Old
  checkpoint rows lack the key and write blank, silently mixing schemas.

## Don't

- Don't commit crawl output, scraped CSVs, `.env`, or real site data.
- Don't point `--render` at production without telling the user about the JS
  side effects above.
- Don't duplicate `README.md` / `docs/audit.md` content into answers — read
  them and cite the specific flag or column the user needs.
