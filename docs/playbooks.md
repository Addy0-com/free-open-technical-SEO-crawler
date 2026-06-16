# Technical SEO playbooks

The canonical **intent → command → how to read the output** reference for the
common technical-SEO jobs this repo is built for. Each playbook names the exact
command, the columns / finding rules / report sections to read, and how to
triage what you find — so a goal stated in plain language ("audit my site",
"did my migration keep its redirects?", "which pages have thin content?") maps
to a repeatable run.

**How this fits the other docs:**

| Doc | Role |
|---|---|
| **This file** | Job-oriented playbooks (what to run for a given SEO goal), plus extension areas for jobs not yet fully wired. |
| [`../CLAUDE.md`](../CLAUDE.md) | The short intent → command map Claude Code drives from. Mirrors Part A below. |
| [`../README.md`](../README.md) | Full CLI reference — every flag, every output column, derivation rules. |
| [`../GETTING-STARTED.md`](../GETTING-STARTED.md) | Non-coder setup + first crawl. |
| [`audit.md`](./audit.md) | The `--render` audit pipeline: every check, scoring rubric, exit codes. |
| [`checklist-coverage.md`](./checklist-coverage.md) | How output maps to a 55-point SEO checklist, with per-item coverage status. |
| [`google-apis.md`](./google-apis.md) | Setup/quotas for the optional Google connectors (`--psi-key`, `--crux-key`, and Search Console). |

**Status legend** — ✅ fully wired (one command, output answers the question) ·
🟡 wired today via existing columns + a manual step (a streamlined version is
discussed in [Part B](#part-b--where-it-can-go-further)) · 🔭 not built into
this template — see [Part B](#part-b--where-it-can-go-further).

| Scenario | Status | Playbook |
|---|---|---|
| Full technical audit | ✅ | [A1](#a1--full-technical-audit) |
| Crawl / structured site data | ✅ | [A2](#a2--crawl--structured-site-data) |
| JS rendering view (raw vs rendered) | ✅ | [A3](#a3--js-rendering-view-raw-vs-rendered) |
| Content audit (duplicate / thin) | ✅ | [A4](#a4--content-audit-duplicate--thin) |
| Metadata audit | ✅ | [A5](#a5--metadata-audit) |
| Schema markup / structured data | 🟡 | [A6](#a6--schema-markup--structured-data-audit) |
| Core Web Vitals / PageSpeed | ✅ | [A7](#a7--core-web-vitals--pagespeed) |
| Web accessibility | ✅ | [A8](#a8--web-accessibility-audit) |
| XML sitemap audit | 🟡 | [A9](#a9--xml-sitemap-audit) |
| Site migration / redirect audit | 🟡 | [A10](#a10--site-migration--redirect-audit) |
| Prioritising high / low impact | 🟡 | [A11](#a11--prioritising-findings-by-impact) |
| Security & best practices | ✅ | [A12](#a12--security--best-practices) |
| CI gate (pass/fail) | ✅ | [A13](#a13--ci-gate-passfail) |
| Nav / footer link extraction | ✅ | [A14](#a14--nav--footer-link-extraction) |
| Schema **validation** (required fields) | 🔭 | [B1](#b1--schema-validation) |
| Sitemap **coverage diff** (one command) | 🔭 | [B2](#b2--sitemap-coverage-diff) |
| Migration **before/after** mapping | 🔭 | [B3](#b3--migration-beforeafter-mapping) |
| Prioritisation **quick-wins** view | 🔭 | [B4](#b4--quick-wins--impacteffort) |
| **Keyword relevancy / search intent** (GSC queries) | 🔭 | [B5a](#b5--google-search-console--keyword-relevancy) |
| Index-status ground truth (GSC inspection) | 🔭 | [B5b](#b5--google-search-console--keyword-relevancy) |
| Benchmark vs **Google Analytics (GA4)** | 🔭 | [B6](#b6--google-analytics-ga4) |

> Convention for every playbook below: run from the repo root with the venv
> active (`source .venv/bin/activate`). `--render` workflows need
> `python -m playwright install chromium` once (see
> [`GETTING-STARTED.md`](../GETTING-STARTED.md) Step 5). Outputs are gitignored.

---

## Part A — Fully wired playbooks

### A1 — Full technical audit

**When:** "Audit my site." A crawl + render + score across all five categories
(Performance, SEO, Security, Accessibility, Best Practices), with an HTML
report for humans and a JSON sidecar + findings CSV for you.

```bash
python crawler.py --mode spider --seed https://example.com \
  --output audit.xlsx --render \
  --report-html audit.html --report-json audit.json --findings-csv findings.csv
```

**Read:** open `audit.html` (score grid + Top findings + per-page drilldowns).
For programmatic triage read `audit.json` (`overall_score`, `category_scores`,
`finding_totals`, `top_findings[]`) and `findings.csv` (one row per finding:
`url, severity, category, code, message, detail`).

**Triage:** start with the lowest category score, then work the `top_findings`
(highest page-count first) — see [A11](#a11--prioritising-findings-by-impact).
For PageSpeed-exact numbers add `--psi-key $PSI_API_KEY`. Full check list,
scoring rubric and exit codes: [`audit.md`](./audit.md).

### A2 — Crawl / structured site data

**When:** "Pull all my pages and their on-page data." No render — fast. One row
per URL: status, indexability, canonical, titles, meta, headings, hreflang,
structured-data types, security headers, duplicate flags.

```bash
# from a sitemap
python crawler.py --mode sitemap --sitemap https://example.com/sitemap.xml --output crawl.xlsx
# or crawl outward from a seed
python crawler.py --mode spider --seed https://example.com --max-pages 5000 --output crawl.xlsx
```

**Read:** the `internal_all` sheet (column meanings in
[`README.md` → Output columns](../README.md#output-columns)). Spider mode also
writes `inlinks`, `outlinks_external`, `redirects` sheets. For targeted
scraping of any CSS-selected element (e.g. nav/footer links), use the generic
[`examples/link-extraction/extract.py`](../examples/link-extraction/README.md)
`--selector "…"`.

### A3 — JS rendering view (raw vs rendered)

**When:** "Is my JavaScript hurting SEO?" Diffs the raw HTML Google sees before
JS against the hydrated DOM — surfaces soft-404s, late-injected
canonical/title/noindex, CSR-only links, and the render pattern
(`SSR-Hydrate` / `CSR` / `Static` / `SSR/SSG`) + framework.

```bash
python crawler.py --mode list --input urls.txt --output js.xlsx \
  --render --report-html js.html --findings-csv js-findings.csv
```

**Read / triage:** filter `js-findings.csv` for the `*-injected-late`,
`fragment-routes`, `link-delta`, `soft-404`, `robots-injected-noindex` codes.
Full rule descriptions: [`audit.md` → Raw-vs-rendered diff](./audit.md#what-gets-checked).

### A4 — Content audit (duplicate / thin)

**When:** "Find duplicate or thin content." **This is one of the highest-impact
on-page levers** — duplicate/templated bodies dilute relevance, waste crawl
budget, and split ranking signals across near-identical URLs, which matters far
more than cosmetic metadata length ([A5](#a5--metadata-audit)). Duplicate
detection runs **automatically post-crawl — no `--render` needed.** Every row
gets `Is Duplicate` / `Group Size` for Title, Meta Description, H1, Title+MD,
Path+Query, and **Body** (SHA-256 `Body Content Hash` of main visible text —
the on-page unique-content comparison).

```bash
python crawler.py --mode spider --seed https://example.com \
  --output content.xlsx --report-csv content.csv
```

**Read / triage:** in `content.csv` or the `internal_all` sheet, report rows
where `Is Duplicate (Body)` is true (duplicate/templated bodies — candidates
for canonicalisation, consolidation, or `noindex`). A large
`Duplicate Body Group Size` across distinct URLs is the strongest thin-content
signal. Cross-reference with [A5](#a5--metadata-audit) for the metadata side.

### A5 — Metadata audit

**When:** "Check my titles and meta descriptions." Every page's title and meta
description, plus canonical, hreflang and the duplicate flags.

> **Priority note.** Title/description **length and pixel width are
> low-priority cosmetics** — useful for spotting SERP truncation, but they
> rarely move rankings. The high-impact metadata signals are **duplication**
> (templated/boilerplate metadata across many URLs) and **canonical /
> indexability** mismatches. Read those first; treat length/width as a tidy-up
> pass. The real content-quality lever is [A4](#a4--content-audit-duplicate--thin),
> and relevance-to-search-intent comes from the GSC connector discussed in
> [B5](#b5--google-search-console--keyword-relevancy).

```bash
python crawler.py --mode spider --seed https://example.com \
  --output metadata.xlsx --report-csv metadata.csv
```

**Read / triage** the `internal_all` sheet (or `metadata.csv`), high-impact
first:

| Priority | Issue | Columns to filter |
|---|---|---|
| **High** | Duplicated across pages | `Is Duplicate Title`, `Is Duplicate Meta Description`, `Is Duplicate Title+MD` (+ Group Size) |
| **High** | Canonical / indexability mismatch | `Canonical Self-Match`, `Indexability`, `Indexability Status` |
| Medium | Missing title / meta | `Title 1` or `Meta Description 1` blank |
| Medium | Wrong H1 structure | `H1 Count` ≠ 1 |
| Low | Truncated in SERP | `Title 1 Pixel Width` > ~580, `Meta Description 1 Pixel Width` > ~990 |
| Low | Thin / stuffed title | `Title 1 Length` very low or very high |

Pixel widths use an Arial approximation (bold 16px titles, regular 13px
descriptions) — a close approximation of SERP pixel width; see
[`README.md` → Derivation rules](../README.md#derivation-rules). To catch
titles/descriptions that only appear **after** JS, add `--render` and look for
`title-injected-late` / `meta-desc-injected-late` ([A3](#a3--js-rendering-view-raw-vs-rendered)).

### A6 — Schema markup / structured data audit

**When:** "What structured data do my pages have?" The base crawl detects and
enumerates structured data; it does **not yet validate** required fields — see
[B1](#b1--schema-validation).

```bash
python crawler.py --mode spider --seed https://example.com --output schema.xlsx
```

**Read / triage** the `internal_all` sheet:

| Column | What it tells you |
|---|---|
| `Structured Data Types` | Every distinct JSON-LD `@type` on the page (incl. `@graph` nesting) |
| `Has BreadcrumbList`, `Has LocalBusiness` | Presence flags for the two most-checked types |
| `Product JSON-LD Present`, `Schema Name/Price/SKU/Availability` | Extracted Product fields (blank on non-product pages) |
| `og:title`, `og:image` | Open Graph presence for social/rich previews |

**Today's audit:** flag key templates (product, article, local) whose
`Structured Data Types` is blank, and product pages where
`Product JSON-LD Present` is true but `Schema Price` / `Schema Availability` is
empty (an incomplete-markup signal you can read by eye). **Limits:** JSON-LD
only (no microdata/RDFa), and no schema-syntax/required-field validation
against Google's rich-result rules — both in [B1](#b1--schema-validation).

### A7 — Core Web Vitals / PageSpeed

**When:** "How fast are my pages?" `--render` computes LCP / TBT / CLS / FCP
locally with Lighthouse-12 curves (mobile preset by default — Googlebot is
mobile-first; add `--render-desktop` for desktop).

```bash
python crawler.py --mode list --input urls.txt --output cwv.xlsx --render \
  --psi-key $PSI_API_KEY --psi-sample 10 --report-html cwv.html
```

**Read / triage:** the CWV grid in `cwv.html` (and per-page `Performance`
score). For numbers that match pagespeed.web.dev **exactly**, add `--psi-key`;
for real-user **field** data (incl. INP) add `--crux-key`. Caveat: local render
is not a full Lighthouse run (no 4× CPU throttle / Speed Index) — use
`--psi-key` for canonical TBT/SI. Scoring detail + curves:
[`audit.md` → Performance scoring](./audit.md#performance-scoring); key setup:
[`google-apis.md`](./google-apis.md).

### A8 — Web accessibility audit

**When:** "Is my site accessible?" The Accessibility category runs in the
render pass (`a11y.py`): lang, alt text, form labels, accessible names, heading
order, landmarks, duplicate ids, tabindex.

```bash
python crawler.py --mode spider --seed https://example.com --output a11y.xlsx \
  --render --render-all --report-html a11y.html --findings-csv a11y-findings.csv
```

**Read / triage:** grep `a11y-findings.csv` for `img-missing-alt`,
`form-input-unlabelled`, `heading-skip`, `no-h1`, `multiple-h1`,
`no-main-landmark`, `interactive-no-name`, `positive-tabindex`,
`html-no-lang`. **Limits** (documented): no colour-contrast or touch-target
checks — those need computed styles/layout (not covered here; see
[`checklist-coverage.md`](./checklist-coverage.md)); use axe-core for full WCAG
coverage. `--render-all` only on small sites or warn about runtime.

### A9 — XML sitemap audit

**When:** "Is my sitemap right / does it match what's crawlable?" `sitemap`
mode fetches the sitemap (following `<sitemapindex>` recursively), expands to a
URL list, and crawls it — so you immediately see which **listed** URLs are
non-200, non-indexable, redirected, or canonicalised elsewhere.

```bash
python crawler.py --mode sitemap --sitemap https://example.com/sitemap.xml \
  --output sitemap-crawl.xlsx --report-csv sitemap-crawl.csv
```

**Read / triage:** in `sitemap-crawl.csv`, any sitemap URL whose `Status Code`
≠ 200, `Indexability` = `Non-Indexable`, or `Canonical Self-Match` = false is a
sitemap-hygiene problem (a sitemap should list only canonical, indexable 200s).

**Coverage diff (manual today).** To find URLs **in the sitemap but not linked**
(and vice-versa), run both a sitemap crawl and a spider crawl, then diff the
`Address` columns:

```bash
python crawler.py --mode spider  --seed https://example.com --output spider.xlsx
python crawler.py --mode sitemap --sitemap https://example.com/sitemap.xml --output sitemap.xlsx
# compare the Address columns of the two internal_all sheets:
#   in sitemap.xlsx but not spider.xlsx  → listed but not internally linked (orphan-in-sitemap)
#   in spider.xlsx but not sitemap.xlsx  → crawlable but missing from the sitemap
```

A streamlined one-command version is discussed in
[B2](#b2--sitemap-coverage-diff).

### A10 — Site migration / redirect audit

**When:** "Did my migration / redesign keep its redirects?" Two angles, both
wired today.

**(a) Redirect hygiene on the live site** — spider mode captures every redirect
chain:

```bash
python crawler.py --mode spider --seed https://example.com --output migration.xlsx
```

Read the `redirects` sheet (full `chain` per URL) plus `Redirect Hop Count` and
`Final URL` on `internal_all`. Triage: hop count > 1 (redirect chains to
flatten), `Redirect loop` rows, and any `Final URL` that lands on a non-200.

**(b) Before/after redirect integrity** — feed your **old** URL inventory
(e.g. exported from the previous site or another crawler) as a list and crawl it
against the **new** site:

```bash
python crawler.py --mode list --input old-urls.txt --output redirect-check.xlsx --report-csv redirect-check.csv
```

Triage `redirect-check.csv`: every old URL should be a single `301` whose
`Final URL` is the intended new page. Flag old URLs that return `404`/`410`
(lost), `200` (should have redirected but didn't), `Redirect Hop Count` > 1
(chain), or whose `Final URL` is wrong/cross-domain. Join old→new on the
`Address` column.

An automated before/after integrity check is discussed in
[B3](#b3--migration-beforeafter-mapping).

### A11 — Prioritising findings by impact

**When:** "What do I fix first?" Findings carry a **severity** and aggregate by
**frequency** — together that's your impact ranking today.

- **Severity** — every finding is `critical`, `warning`, or `info`. Category
  scores start at 100 and subtract **20 / 5 / 1** respectively, so the
  lowest-scoring category points at the heaviest issues.
- **Frequency** — `top_findings[]` in the JSON sidecar (and the "Top findings"
  table in the HTML report) rank issues by how many pages they hit. A critical
  on 200 pages outranks a critical on one.

```bash
python crawler.py --mode spider --seed https://example.com --output audit.xlsx \
  --render --report-json audit.json --findings-csv findings.csv
```

**Triage recipe:** sort `findings.csv` by `severity` then pivot on `code` to
get count-per-issue; fix critical-and-frequent first. The `cigate` always-fail
codes (`soft-404`, `robots-injected-noindex`, `canonical-mismatch`,
`blocked-critical`, `mixed-content`) are the de-facto "must fix" set.

**Impact ordering (high → low)** — when everything technically "fails", weight
by ranking impact, not finding count:

1. **Indexability / crawl blockers** — `soft-404`, `robots-injected-noindex`,
   `canonical-mismatch`, non-200s, `Non-Indexable` pages. A page Google can't
   index or trust ranks for nothing.
2. **Content duplication** — large `Duplicate Body Group Size`
   ([A4](#a4--content-audit-duplicate--thin)). Splits/dilutes ranking signals.
3. **Relevance to search intent** — whether each page actually answers the
   queries it should. Not derivable from a crawl alone — needs the GSC keyword
   connector ([B5](#b5--google-search-console--keyword-relevancy)).
4. **Core Web Vitals / security** — real but secondary to the above.
5. **Cosmetic metadata** — title/description length & pixel width
   ([A5](#a5--metadata-audit)). Tidy-up, lowest priority.

A dedicated **Quick wins / impact×effort** view is discussed in
[B4](#b4--quick-wins--impacteffort).

### A12 — Security & best practices

**When:** "Any security-header or best-practice gaps?" Runs in the render pass
(`bp.py`); response-header columns are captured even without render.

```bash
python crawler.py --mode spider --seed https://example.com --output sec.xlsx \
  --render --findings-csv sec-findings.csv
```

**Read / triage:** the `Content-Security-Policy`, `X-Frame-Options`,
`Referrer-Policy` columns on `internal_all`, plus the `sec`/`bp` findings:
`no-csp`, `csp-unsafe-inline`, `no-clickjack-protection`, `no-hsts`,
`no-referrer-policy`, `no-nosniff`, `target-blank-noopener`, `mixed-content`;
and best-practice rules `dom-too-large`, `render-blocking-script`,
`deprecated-html`, `no-charset`, `no-viewport`, `img-no-dimensions`,
`legacy-image-format`. Full list: [`audit.md`](./audit.md#what-gets-checked).

### A13 — CI gate (pass/fail)

**When:** "Fail my pipeline if SEO regresses." Add `--ci` plus thresholds; exit
code **10** means the gate failed (distinct from 1 = runtime error). Full exit
codes: [`audit.md` → Exit codes](./audit.md#exit-codes).

```bash
python crawler.py --mode list --input urls.txt --output ci.xlsx --render --ci \
  --ci-min-performance 80 --ci-min-seo 90 --ci-max-critical 0 --ci-max-404s 0
```

Thresholds: `--ci-min-{overall,performance,seo,security,accessibility,best-practices}`,
`--ci-max-{critical,warnings,404s,5xxs}`. With `--ci`, `--render-samples`
auto-bumps to 3 (median metrics, majority-vote findings) for stability.

### A14 — Nav / footer link extraction

**When:** "What links are in the nav / footer, and are they consistent across
the site?" The spider already maps the whole internal link graph (the `inlinks`
/ `outlinks_external` sheets); this example pulls links from **one region** of
the page so you can compare them across templates.

```bash
python examples/link-extraction/extract.py --input urls.txt \
  --selector "footer a[href]" --attr href > footer-links.csv
```

**Read / triage:** pivot `footer-links.csv` on `value` to spot footer/nav links
that differ between pages (inconsistent navigation) or count distinct targets to
quantify footer-link bloat; feed the `href` column back through `--mode list` to
check the links resolve. Any CSS selector works (`nav a`, `header a.button`,
`main p a[href^=http]`). Full example:
[`examples/link-extraction/README.md`](../examples/link-extraction/README.md).

---

## Part B — Where it can go further

Some of the jobs above are served partially today (noted inline); others would
need optional connectors that aren't built into this template. This section
describes those extension areas and **why each one matters for online business
growth** — at a high level, not as an implementation spec.

> **Why these connectors matter — the business case.** The crawler already
> answers *is the site technically healthy?* The connectors below answer the
> question that actually grows an online business: *is the site winning the
> traffic and revenue it should?* Each one closes a different growth loop —
> the **GSC keyword connector ([B5](#b5--google-search-console--keyword-relevancy))**
> ties pages to the queries and intent that bring qualified visitors;
> **GA4 ([B6](#b6--google-analytics-ga4))** ties technical fixes to
> sessions and conversions so effort goes where the money is; **schema
> validation ([B1](#b1--schema-validation))** unlocks rich results and higher
> SERP CTR; **sitemap coverage ([B2](#b2--sitemap-coverage-diff))** and
> **migration integrity ([B3](#b3--migration-beforeafter-mapping))** protect
> rankings (and revenue) you've already earned. In short: the crawl finds
> problems; the connectors prove which problems are costing you customers.
>
> **Want these built (or built for you)?** These are exactly the kind of
> growth-focused technical-SEO integrations
> **[HGDR Consulting](https://www.hgdrconsulting.co.uk/)** builds — reach out
> via <https://www.hgdrconsulting.co.uk/> to scope or implement any of the
> connectors below.

### B1 — Schema validation

Today [A6](#a6--schema-markup--structured-data-audit) *detects* structured
data; the natural extension is *validating* it against search engines'
rich-result requirements (required fields present, correct types) so problems
surface as findings. **Why it matters:** valid structured data is what unlocks
rich results, which lift SERP click-through and bring more qualified traffic
for the same ranking.

### B2 — Sitemap coverage diff

Automating the manual diff described in [A9](#a9--xml-sitemap-audit) —
surfacing URLs listed in the sitemap but not internally linked, and crawlable
URLs missing from the sitemap — in a single run. **Why it matters:** clean,
complete sitemaps help search engines discover and prioritise the pages you
actually want ranked, and stop wasting crawl budget on the ones you don't.

### B3 — Migration before/after mapping

Turning the manual redirect check in [A10](#a10--site-migration--redirect-audit)
into an automated, scored before/after report driven by an old→new URL list.
**Why it matters:** a botched migration silently loses rankings — and the
revenue behind them — that you've already earned; catching broken or missing
redirects before they cost you is far cheaper than recovering afterwards.

### B4 — Quick wins / impact×effort

A "fix these first" view on top of [A11](#a11--prioritising-findings-by-impact)
that ranks findings by impact against the effort to fix them, instead of a
manual pivot. **Why it matters:** it focuses limited development time on the
changes that move the needle, so the audit turns into action rather than a long
backlog.

### B5 — Google Search Console — keyword relevancy

**The highest-value connector.** Google Search Console is the only source of
*which queries each page actually earns*, so it's what lets an audit reason
about **relevance to real user search intent** rather than technical health
alone. With that query data joined to the crawl you can see:

- **Intent match** — does a page's content
  ([A4](#a4--content-audit-duplicate--thin)/[A5](#a5--metadata-audit)) align
  with the queries it ranks for, or is it pulling the wrong intent?
- **Keyword cannibalisation** — multiple URLs competing for the same query
  (often the same pages flagged as duplicate bodies in [A4](#a4--content-audit-duplicate--thin)).
- **Striking-distance opportunities** — queries ranking just off page one with
  impressions but low click-through: the highest-ROI content fixes.
- **Content gaps** — demand (high-impression queries) with no well-matched page.

Search Console can also provide **index-status ground truth** — what Google has
really crawled and indexed versus what the crawler thinks should be indexable
(it currently only detects the verification meta tag; see
[`README.md`](../README.md#optional-api-keys--connectors) and
[`google-apis.md`](./google-apis.md)). **Why it matters:** this is the loop that
ties pages to qualified, converting search traffic — the difference between a
site that's technically fine and one that actually grows.

### B6 — Google Analytics (GA4)

Joining crawl data to actual visitor behaviour — finding indexable pages with
**no organic traffic** (potential dead or thin content) and high-traffic pages
that also carry technical issues (where a fix pays back the most). Today the
crawler only detects the GA4 tag's presence, not its data. **Why it matters:**
it points effort at the pages that genuinely drive sessions and conversions,
so technical work is judged by revenue impact, not finding counts.

---

*Maintained by [HGDR Consulting](https://www.hgdrconsulting.co.uk/). When you
add or change a playbook here, mirror the one-line intent → command entry in
[`../CLAUDE.md`](../CLAUDE.md) and update the coverage status in
[`checklist-coverage.md`](./checklist-coverage.md).*
</content>
</invoke>
