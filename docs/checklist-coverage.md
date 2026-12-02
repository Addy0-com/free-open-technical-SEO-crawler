# SEO checklist coverage

How this crawler's report output maps to a practical 55-point technical-SEO
checklist (the [Addy SEO checklist](https://www.addy0.com/tools/seo-checklist)).
Use it to know what the tool answers for you, what it partially answers, and
what it structurally can't (off-page / account-level items).

**Legend** — ✅ covered · 🟡 partial · ❌ not yet (crawlable, on the roadmap) ·
⛔ out of scope (off-page, account-level, or needs an external account/API).

> This is the *checklist-item* view. For the *run-this-for-that-goal* view —
> commands, output to read, and the scoped roadmap for the gaps — see
> [`playbooks.md`](./playbooks.md).

Most page-level checks need the render pass (`--render`); titles, meta,
canonicals, hreflang, links, redirects and duplicate detection come from the
base crawl. Core Web Vitals field metrics (incl. **INP**) need a
`--psi-key`/`--crux-key`.

> Status after the **Tier 1** pass (see Roadmap): **23 ✅ · 16 🟡 · 8 ❌ · 8 ⛔.**
> Items added in Tier 1 are marked **(new)**.

## Setup & Analytics
| Item | Status | Where / note |
|---|---|---|
| Google Search Console verified | 🟡 **(new)** | `GSC Verification` — detects the `google-site-verification` meta only, not account status |
| Google Analytics (GA4) installed | 🟡 **(new)** | `GA4 Present` / `GTM Present` / `Google Tag IDs` — tag presence, not whether it reports. `GA4 Present` needs a `G-` ID; the shared gtag loader also serves Ads and the Google tag |
| Bing Webmaster Tools | 🟡 **(new)** | `Bing Verification` — `msvalidate.01` meta presence |
| IndexNow configured | ⛔ | Not reliably page-detectable |

## Technical SEO
| Item | Status | Where / note |
|---|---|---|
| Unique title tags | ✅ | `Title 1` + `Is Duplicate Title` / Group Size |
| Meta descriptions | ✅ | `Meta Description 1` (+ Length / Pixel Width) |
| Canonical tags | ✅ | `Canonical Link Element 1`, `Canonical Self-Match`, `Canonical Status` |
| www / trailing-slash consistency | 🟡 | Normalised internally + `redirects` sheet; no single flag (Tier 2) |
| XML sitemap submitted | ❌ | Sitemap is an input mode; submission not verified (Tier 2: robots `Sitemap:`) |
| Robots.txt configured | ❌ | Not fetched/reported (Tier 2). Page-level `Meta Robots`/`X-Robots-Tag` are captured |
| 301s for changed/deleted pages | 🟡 | `Status Code` + `redirects` sheet show 301s; intent unknown |
| Redirect chains cleaned up | ✅ | `Redirect Hop Count` + `redirects` sheet |
| Broken internal/external links | ✅ | `No. Broken Outgoing Links`, `--check-external`, `inlinks`/`outlinks` |
| Structured data on key pages | ✅ **(new)** | `Structured Data Types` — all JSON-LD `@type`s (was Product-only) |
| Descriptive alt text | 🟡 | `img-missing-alt` flags missing; doesn't judge quality |
| Logical internal linking | ✅ | `inlinks`, `Crawl Depth`, `Is Isolated` / `Isolation Reason` |
| Custom 404 page | 🟡 | Status codes + `soft-404`; doesn't confirm a designed 404 |
| Breadcrumb + structured data | 🟡 **(new)** | `Has BreadcrumbList` — schema presence only, not nav UI |
| Meaningful HTML elements | 🟡 | `no-main-landmark`, `deprecated-html` |
| Key content in initial HTML | ✅ | `title/meta/content-injected-late`, `link-delta`, `render-pattern` |
| Interactive elements readable by AI agents | 🟡 | `interactive-no-name` + CSR/render-pattern detection |

## Local Business
| Item | Status | Where / note |
|---|---|---|
| Google Business Profile claimed | ⛔ | Off-page |
| Consistent NAP | ⛔ | Cross-source; off-page |
| Google Merchant Centre | ⛔ | Off-page |
| LocalBusiness structured data | ✅ **(new)** | `Has LocalBusiness` (literal type; exact subtypes like Restaurant not flagged) |

## International / Multimarket
| Item | Status | Where / note |
|---|---|---|
| Clear URL structure per market | 🟡 | `Address` data present to inspect; no per-market logic |
| Hreflang tags across variants | ✅ | `Hreflang Tags` |
| Per-market XML sitemaps | ❌ | Not assessed |
| Cross-domain tracking | ⛔ | Off-page |
| Localised (not just translated) content | ⛔ | Not auto-assessable |

## Core Web Vitals
| Item | Status | Where / note |
|---|---|---|
| LCP < 2.5s | ✅ | Render pass (exact with PSI/CrUX) |
| INP < 200ms | ✅ **(new)** | Surfaced in report/CSV — **field-only**, needs `--crux-key`/`--psi-key` |
| CLS < 0.1 | ✅ | Render pass |
| Images optimised & sized | ✅ | `img-no-dimensions`, `legacy-image-format`, `lazy-above-fold` |
| Efficient font loading | 🟡 **(new)** | `Has Font Preload` (preload-as-font presence) |
| Minimise render-blocking | ✅ | `render-blocking-script` |
| Drop polyfills | 🟡 **(new)** | `Legacy Polyfill` (polyfill.io / core-js heuristic) |
| Preconnect to third-party origins | ✅ **(new)** | `Has Preconnect` |

## Accessibility
| Item | Status | Where / note |
|---|---|---|
| Colour contrast | ❌ | Needs computed styles (Tier 3, Playwright) |
| Logical heading structure | ✅ | `heading-skip`, `no-h1`, `multiple-h1` |
| Visible form labels | ✅ | `form-input-unlabelled` |
| Keyboard-reachable interactive | 🟡 | `positive-tabindex`, `interactive-no-name` |
| Touch target size | ❌ | Needs layout (Tier 3, Playwright) |
| Visible focus indicators | ❌ | Needs `:focus` diffing (Tier 3, low ROI) |
| Skip-to-content link | ❌ | Not checked |

## Security
| Item | Status | Where / note |
|---|---|---|
| Loads over HTTPS | ✅ | URL scheme + `mixed-content` + `no-hsts` |
| SSL cert valid & auto-renewing | 🟡 | Invalid cert → `Request Failed`; no expiry column yet (Tier 2) |
| No mixed content | ✅ | `mixed-content` |
| CSP header | ✅ | `Content-Security-Policy` + `no-csp` / `csp-unsafe-inline` |
| Clickjacking (X-Frame-Options) | ✅ | `X-Frame-Options` + `no-clickjack-protection` |

*(Bonus beyond the checklist: `no-referrer-policy`, `no-nosniff`, `target-blank-noopener`.)*

## Page Experience
| Item | Status | Where / note |
|---|---|---|
| No intrusive interstitials | ❌ | Heuristic possible (Tier 3, optional) |
| Pages pass mobile usability | 🟡 | `Missing Viewport` only (Tier 3 composite) |
| No safe-browsing issues | ⛔ | Needs Safe Browsing / GSC API |
| Ad density (Better Ads) | ⛔ | No public standard |
| Regular PageSpeed / Lighthouse | ✅ | This tool's audit pass (+ PSI) |

---

## Roadmap — closing the crawlable gaps (existing libraries only)

No new dependencies: httpx, BeautifulSoup/lxml, openpyxl, tldextract,
Playwright, plus Python stdlib (`json`, `urllib.robotparser`, `ssl`).

### Tier 1 — base-crawl additions ✅ done (this pass)
- **Generic structured-data types** → `Structured Data Types`, `Has BreadcrumbList`, `Has LocalBusiness` (generalised the JSON-LD parser).
- **Verification + analytics tags** → `GA4 Present`, `GTM Present`, `Google Tag IDs`, `GSC Verification`, `Bing Verification`.
- **Surface INP** → field INP now flows from `psi.py` into the report, CSV and per-page table.
- **Head perf hints** → `Has Preconnect`, `Has Font Preload`, `Legacy Polyfill`.

### Tier 2 — site-level checks (httpx + stdlib, one probe per host)
- **robots.txt** fetch + parse (`urllib.robotparser`) → present?, `Sitemap:` directive?, URL allowed? → Robots.txt + partial sitemap.
- **www / http→https / trailing-slash consistency** → probe homepage variants, confirm one canonical.
- **SSL cert expiry** (`ssl`/`socket`) → days-to-expiry column.

### Tier 3 — render-pass additions (Playwright `page.evaluate`)
- **Touch-target size + tap spacing** (WCAG 2.2 <24×24px) → Touch targets + mobile usability.
- **Mobile usability composite** (content wider than viewport, tiny base font, tap spacing).
- **Colour contrast** (computed color/bg + WCAG ratio) — the one larger item.
- **Intrusive interstitial** heuristic (full-viewport overlay at load) — optional, noisy.
- Focus indicators — flaky / low ROI; recommended to leave ❌.

### Out of scope (needs an external account/API, not a library)
GSC/Bing/GA4 *working* status, IndexNow, GBP / NAP / Merchant Centre,
per-market analytics & cross-domain tracking, localised-content quality,
Better Ads / ad density. **Safe browsing** is coverable only by adding the free
Google Safe Browsing API as an optional connector (a key, not a library).
