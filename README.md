# Free Open Technical-SEO Crawler

A free, open-source ([MIT](./LICENSE)) single-operator command-line
technical-SEO crawler producing a structured one-row-per-URL `.xlsx` plus
HTML / Markdown / CSV audit reports. Crawl a site, render eligible pages in
headless Chromium, diff raw-vs-rendered DOM, measure Core Web Vitals, and score
Performance / SEO / Security / Accessibility / Best-Practices locally.

The audit engine (`seo_crawler/`) is importable as a library and can also run
as a FastAPI service for webapp integration (maintained separately; not needed
for CLI use).

**New to this / not a coder?** Start with **[`GETTING-STARTED.md`](./GETTING-STARTED.md)**
— step-by-step setup for Mac and Windows, then your first crawl (auto-discover
from a homepage, or a pasted URL list). The sections below are the full
reference for everything it covers.

**Task-oriented playbooks:** [`docs/playbooks.md`](docs/playbooks.md) is the
canonical *intent → command → how to read the output* reference — full audit,
content-duplication audit, metadata, schema, CWV, accessibility, sitemap
coverage, site-migration/redirect checks, and finding prioritisation, plus the
extension areas where optional connectors would add the most (schema
validation, sitemap coverage, migration checks, and a Google Search Console
keyword-relevancy / search-intent connector). If you drive this with Claude
Code, `CLAUDE.md` carries the short version of the same map.

## Repository layout

| Path | What it is |
|---|---|
| `crawler.py` | CLI entry point — crawl (list/spider/sitemap) → `.xlsx`, plus the opt-in render + audit pass. |
| `seo_crawler/` | The audit engine, importable as a library (`jsseo.py` raw-vs-rendered diff, `a11y.py`, `bp.py` best-practices + security, `psi.py`/`render.py`/`scoring.py` CWV, `orchestrator.py` library API, `report.py` writers, `api.py` optional FastAPI service). |
| `examples/link-extraction/` | Standalone example of the generic CSS-selector extractor, applied to auditing nav + footer links. |
| `examples/schema-audit/` | Standalone schema-markup-only audit (JSON-LD / Microdata / RDFa, required-property checks). |
| `docs/` | `playbooks.md` (intent → command), `audit.md` (render-pass checks + scoring), `checklist-coverage.md`, `google-apis.md`. |
| `docs/sample-reports/` | Generated sample output (quick crawl + full audit) so you can see finished reports before running anything. |
| `README.md` · `GETTING-STARTED.md` · `CLAUDE.md` | Full CLI reference · non-coder setup walkthrough · Claude Code playbook. |
| `requirements.txt` · `.env.example` | Python dependencies · template for optional config (copy to `.env` for Shopify auth or to save an API key). |

Outputs you generate (`.xlsx`, `.jsonl`, `.csv`, report files) land in the repo
root and are git-ignored — only code + docs ship in the template.

## CLI mode

Lightweight single-operator crawler. Three source modes, two auth strategies.

## Source modes (`--mode`)

| Mode | Flag | Description |
|---|---|---|
| `list` | `--input urls.txt` | Crawl a fixed URL list (one URL per line; blank lines and `#` comments skipped). |
| `spider` | `--seed https://…` | BFS graph crawl from one or more seeds. Captures inlinks, outlinks, redirect chains, canonical aggregation, orphan detection. Repeat `--seed` for multi-seed. |
| `sitemap` | `--sitemap https://…/sitemap.xml` | Fetch an XML sitemap (follows `<sitemapindex>` recursively), expand to a URL list, then crawl like list mode. |

## Auth strategies (`--auth`)

| Strategy | Flag | Description |
|---|---|---|
| `none` (default) | `--auth none` | Plain HTTP. Sends `User-Agent`, `Accept`, `Accept-Language`. |
| `shopify` | `--auth shopify` | RFC 9421 HTTP Message Signatures from Shopify admin → **Crawler Access**. Bypasses the Shopify storefront bot rate limiter. Reads `SHOPIFY_SIGNATURE*` env vars; aborts on startup if the signature is expired. |

**Pre-launch stores — `--storefront-password` / `SHOPIFY_STOREFRONT_PASSWORD`.**
A Shopify store in **Private mode** (Online Store > Preferences > Store access;
older docs and the mobile app call it Password protection) serves only its
password page to every visitor. Crawler Access signatures don't open it: they
get past the bot rate limiter, not the password. Pass the storefront password,
which is the one shoppers would type and not the admin login. The crawler signs
in once and sends the session cookie with every request. It works with either
`--auth` value. If the store turns out not to be private, the crawler logs that
and carries on, so the setting can stay in `.env`.

The two axes are independent — you can spider a Shopify store (`--mode spider --auth shopify`), pull a sitemap from a generic site (`--mode sitemap --auth none`), etc.

When `--auth shopify` is selected, a Shopify-specific default exclude list is
applied to the spider (`/cart`, `/account`, `/apps/`, `/search`, `?variant=`,
`?page=`). With `--auth none` the only default exclude is `?page=`. Pass
`--exclude <regex>` (repeatable) to override.

## Install

```
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configure

Copy `.env.example` to `.env`. Only fill in the sections for the auth strategy
you plan to use.

```
cp .env.example .env
```

Optional for any auth strategy:

```
CRAWLER_USER_AGENT=MyBot/1.0 (+contact@example.com)
CRAWLER_ACCEPT_LANGUAGE=en-GB,en;q=0.9
```

`--user-agent` on the CLI overrides `CRAWLER_USER_AGENT`.

### Shopify setup

1. Open Shopify admin for the store.
2. Go to **Online Store → Preferences → Crawler access → Create signature**.
   Give it a name, choose the domain to crawl and a **Valid for** period, then
   copy the **Signature**, **Signature-Input** and **Signature-Agent** values.
3. Paste each into `.env`:

```
SHOPIFY_SIGNATURE=sig1=:…=:
SHOPIFY_SIGNATURE_INPUT=sig1=("@authority" "signature-agent");…;expires=…;…
SHOPIFY_SIGNATURE_AGENT="https://shopify.com"
```

Notes:
- Each signature covers one domain and lasts at most 3 months. It can't be
  renewed, so create a new one when it expires. The `expires=` timestamp inside `Signature-Input`
  is parsed on startup and the script aborts with a clear error if already
  expired. A mid-crawl expiry is caught and the checkpoint is preserved.
- `Signature-Agent` is an RFC 8941 sf-string — the header on the wire must
  include the surrounding double quotes. The script adds them if missing.

## Optional API keys & connectors

Everything below is **opt-in** — the crawler and the local audit run fully
without any of them. Add a connector only to pull in the extra signal it
provides. Each is passed as a CLI flag or set in `.env` (the flag wins).

The crawler already maps the on-page and link-graph factors itself (titles,
canonicals, indexability, internal inlinks/orphans, duplicate content). These
connectors layer on **Google's own measurements** so your audit reflects the
signals Google actually ranks on — see Google's
[ranking systems guide](https://developers.google.com/search/docs/appearance/ranking-systems-guide).

### Google PageSpeed Insights — `--psi-key` / `PSI_API_KEY`

**Unlocks:** exact Lighthouse lab scores (LCP, TBT, CLS, FCP, SI) for the
top-N pages, matching pagespeed.web.dev. **Why it helps:** Core Web Vitals are
a confirmed Google ranking signal inside the **page-experience** system — they
weight the *user-experience* side of ranking. Our local scoring approximates
them; the PSI key gives the canonical numbers Google computes, so your
Performance category reflects the real weighting.
Free (Google Cloud Console → Credentials). Setup/quotas: `docs/google-apis.md` §1.
Official docs: [Core Web Vitals & page experience](https://developers.google.com/search/docs/appearance/page-experience) ·
[CWV metrics](https://web.dev/articles/vitals) ·
[PSI API](https://developers.google.com/speed/docs/insights/v5/about)

### Chrome UX Report (CrUX) — `--crux-key` / `CRUX_API_KEY`

**Unlocks:** real-user **field** data (p75 LCP, INP, CLS, TTFB, FCP) per URL
or origin. **Why it helps:** the page-experience signal is driven by *field*
data from real Chrome users, not lab tests — CrUX is that dataset. It tells you
whether actual visitors experience good UX (and whether your lab scores match
reality). Note INP replaced FID as a Core Web Vital in 2024.
Free (API key, no OAuth). Setup/quotas: `docs/google-apis.md` §2.
Official docs: [CrUX overview](https://developer.chrome.com/docs/crux) ·
[CrUX API](https://developer.chrome.com/docs/crux/api) ·
[Interaction to Next Paint (INP)](https://web.dev/articles/inp)

### Search Console URL Inspection — `--gsc-oauth` *(planned, not in v1)*

**Unlocks:** Google's *actual* index status, last-crawl date, and the canonical
URL Google chose, per page. **Why it helps:** this is ground truth for
**indexability and crawlability** — what Google has really crawled and indexed
versus what the crawler *thinks* should be indexable. The gap between the two is
where lost rankings hide.
Free (OAuth; you must own the property). Setup: `docs/google-apis.md` §3.
Official docs: [URL Inspection API](https://developers.google.com/webmaster-tools/v1/urlInspection.index/inspect) ·
[Crawling & indexing](https://developers.google.com/search/docs/crawling-indexing)

### Shopify Crawler Access — `--auth shopify` + `SHOPIFY_SIGNATURE*`

**Unlocks:** crawling a Shopify storefront without tripping its bot rate
limiter. **Why it helps:** pure **crawlability** — if the crawler gets
throttled or blocked you get partial coverage and false "broken" results.
Authenticated access means a complete, accurate crawl. See
[Shopify setup](#shopify-setup) above.
Official docs: [Shopify Crawler Access / web bot auth](https://shopify.dev/docs/apps/build/web-bot-auth)

> **On internal links / PageRank:** the connectors above don't supply
> PageRank — Google doesn't expose it. The crawler approximates *internal*
> link equity itself (inlink counts, crawl depth, orphan detection in the
> `inlinks` sheet), which reflects how authority flows through your site. See
> Google's [crawlable-links guidance](https://developers.google.com/search/docs/crawling-indexing/links-crawlable).

Where to put a key (PSI example):

```
# either pass on the command line…
python crawler.py --mode spider --seed https://example.com/ \
  --output results.xlsx --render --psi-key YOUR_PSI_KEY

# …or set once in .env and omit the flag:
#   PSI_API_KEY=YOUR_PSI_KEY
```

Full setup, quotas, and how each key is used: **`docs/google-apis.md`**.
Non-coder walkthrough for the PageSpeed key: **`GETTING-STARTED.md`**.

## Run

List mode:
```
python crawler.py --mode list --input urls.txt --output results.xlsx --rate 1.0
```

Sitemap mode:
```
python crawler.py --mode sitemap \
  --sitemap https://example.com/sitemap.xml \
  --output results.xlsx --rate 2.0
```

Spider mode:
```
python crawler.py --mode spider \
  --seed https://example.com/ \
  --output results.xlsx \
  --max-depth 5 --max-pages 5000 --concurrency 8 \
  --check-external
```

With Shopify auth, just add `--auth shopify` to any of the above. For a store
in Private mode, add `--storefront-password '<password>'` (or set
`SHOPIFY_STOREFRONT_PASSWORD`).

### Common flags

- `--output` *(required)* output `.xlsx`
- `--checkpoint` rows JSONL checkpoint (default `<output>.jsonl`)
- `--rate` requests per second (list/sitemap mode, default 1.0)
- `--timeout` request timeout seconds (default 30)
- `--max-retries` 429 retries per URL (list/sitemap mode, default 3)
- `--max-hops` max redirect hops before marking `Redirect loop` (default 5)

### Spider-only flags

- `--max-depth` BFS depth cap (default 5)
- `--max-pages` total page cap (default 5000)
- `--concurrency` concurrent workers (default 8)
- `--exclude` regex excluded from frontier (repeatable; any use replaces the default list)
- `--check-external` HEAD-check external URLs after crawl
- `--external-concurrency`, `--external-timeout`

## Resume / interrupted runs

Every completed URL is appended to the JSONL checkpoint before the next
request. If the run is interrupted (Ctrl-C, crash, credential expired
mid-run), re-run with the same flags — URLs already in the checkpoint are
skipped. The `.xlsx` is rebuilt from the checkpoint each run, so output is
always consistent with what has been crawled so far.

In spider mode, edges, externals, and redirects are checkpointed separately
to sibling `.jsonl` files.

## Output columns

One row per crawled URL. Main sheet `internal_all`:

**Response & indexability:** Address, Status Code, Status, Content Type,
Final URL, Redirect Hop Count, Indexability, Indexability Status,
Canonical Link Element 1, Canonical Self-Match, Canonical Status,
Meta Robots 1, X-Robots-Tag 1, Response Time (ms)

**On-page:** Title 1 (+ Length + Pixel Width), Meta Description 1 (+ Length + Pixel Width), H1-1, H1-2, H1 Count, H2-1, H2 Count, Hreflang Tags, Body Content Hash

**Product JSON-LD:** Product JSON-LD Present, Schema Name, Schema Price,
Schema SKU, Schema Availability, og:title, og:image *(blank on non-product pages)*

**Structured data (JSON-LD, Microdata and RDFa):** Structured Data Types,
Structured Data Formats, Has BreadcrumbList, Has LocalBusiness

`Structured Data Types` is the union of every `@type`, `itemtype` and `typeof`
on the page, so the BreadcrumbList/LocalBusiness/Product checks fire whichever
syntax a site uses. `Structured Data Formats` records which syntaxes were found.
JSON-LD arrays and `@graph` are expanded at any nesting depth.

**Tags & verification (on-page signals only):** GA4 Present, GTM Present,
Google Tag IDs, GSC Verification, Bing Verification *(detects the tag/meta, not
account status)*

`Google Tag IDs` lists every Google tag ID in the HTML — `G-` (GA4), `GT-`
(Google tag), `GTM-` (Tag Manager), `AW-` (Ads), `DC-` (Floodlight) — so the
booleans can be checked and a domain migration can prove the same property
carried across. `GA4 Present` requires a `G-` ID: the `googletagmanager.com/gtag`
loader alone is not GA4, because Ads and the Google tag load from that same path.
Raw HTML only, so a sandboxed web pixel or server-side tagging leaves no ID here.

**Performance hints (head):** Has Preconnect, Has Font Preload, Legacy Polyfill

**Security headers:** X-Frame-Options, Content-Security-Policy, Referrer-Policy

**Graph (spider only):** Crawl Depth, URL Source, First Parent URL,
No. Incoming/Outgoing Internal Links, No. Outgoing External Links,
No. Broken Outgoing Links, No. Incoming Canonicals, Is Paginated,
Is Isolated, Isolation Reason, Missing Viewport, No. Query String Keys

**Duplicate detection (post-crawl):** Is Duplicate / Group Size for Title,
Meta Description, H1, Title+MD, Path+Query, Body.

Spider mode also writes four sheets:

| Sheet | Contents |
|---|---|
| `inlinks` | Every internal link: From/To URL, Anchor Text, Alt Text, Link Position, Rel Attribute, Follow, Image, CSS Path |
| `outlinks_external` | Every external link, plus Status Code when `--check-external` is passed |
| `redirects` | From URL, **HTTP Status Code** (what the requested URL itself returned), Redirect Chain, Hop Count, Final URL, Final Status Code |
| `host_canonicalisation` | The four scheme x host variants (http/https, www/non-www) of the seed path and two sample pages, with a verdict per variant: temporary 302, explicit `:443` in the Location header, multi-hop chain, or two variants both answering 200 (duplicate content). Skip with `--no-host-check`. |

`CSS Path` is a short selector locating the anchor in the template, e.g.
`div#main>nav.menu>ul>li>a` — enough for whoever fixes a bad link to find it.

Merge key for joining against existing crawl exports from other tools: **Address**.

## Derivation rules

- **Indexability** is `Indexable` only if final status is 2xx, no redirects
  occurred, no `noindex` in meta-robots or `X-Robots-Tag`, and canonical is
  either absent or equals Final URL (case- and trailing-slash-normalised).
  Otherwise `Non-Indexable` with a reason: `Redirected`, `Canonicalised`,
  `Noindex`, `4xx Error`, `5xx Error`, `Rate Limited`, `Request Failed`,
  or `Redirect loop`.
- **Pixel widths** use a per-character Arial approximation (bold 16px for
  titles, regular 13px for meta descriptions). A close approximation of
  SERP pixel width, not a precise rendering.
- **Body Content Hash** is SHA-256 of visible text inside `<main>` (or
  `<body>`), with `<nav>`, `<header>`, `<footer>`, `<script>`, `<style>`,
  `<noscript>` stripped, whitespace collapsed, lowercased. Used for
  duplicate-content detection.
- **Redirects** are followed manually (up to `--max-hops`). If exceeded, the
  row is marked `Redirect loop`.

## 429 handling (list/sitemap mode)

Exponential backoff: 2s, 4s, 8s, capped at 60s, up to `--max-retries` times.
If all retries return 429 the row is recorded with Status Code 429 /
Indexability Status `Rate Limited` and the crawl moves on. If this happens
on more than a handful of URLs with `--auth shopify`, the signature is
likely invalid or expired — regenerate and resume.

## Built with

This project stands on excellent open-source libraries — thank you to their
maintainers:

| Library | What it does | License |
|---|---|---|
| [httpx](https://www.python-httpx.org/) | Async HTTP client for fetching pages | BSD-3-Clause |
| [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) | HTML parsing / element extraction | MIT |
| [lxml](https://lxml.de/) | Fast HTML/XML parser backend | BSD-3-Clause |
| [openpyxl](https://openpyxl.readthedocs.io/) | Writes the `.xlsx` crawl workbook | MIT |
| [tldextract](https://github.com/john-kurkowski/tldextract) | Domain parsing for crawl scope | BSD-3-Clause |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Loads `.env` configuration | BSD-3-Clause |
| [Playwright](https://playwright.dev/python/) | Headless Chromium render pass (`--render`) | Apache-2.0 |

The optional service mode additionally uses
[FastAPI](https://fastapi.tiangolo.com/),
[Uvicorn](https://www.uvicorn.org/),
[Pydantic](https://docs.pydantic.dev/), and
[asyncpg](https://github.com/MagicStack/asyncpg).

Performance scoring follows [Google Lighthouse](https://developer.chrome.com/docs/lighthouse/)'s
published metric weights and log-normal curves.

## Made by

Built by **[HGDR Consulting](https://www.hgdrconsulting.co.uk/)** — a search
marketing and technical-SEO consultancy — and **[Addy](https://www.addy0.com/)**,
AI-powered workflows for Search Engine Marketing, both founded by the same team.

Need a connector built (Search Console keyword-relevancy, GA4, schema
validation, migration checks — see [`docs/playbooks.md`](docs/playbooks.md)) or
a technical-SEO audit run for you? Reach out via
<https://www.hgdrconsulting.co.uk/>.

## Disclaimer

This is a technical tool provided **"as is", without warranty of any kind** (see
[LICENSE](./LICENSE)). By using it you agree that:

- **Authorised use only.** Crawl and render only sites you own or have explicit
  permission to test. Respect each site's `robots.txt`, rate limits, and terms
  of service, and applicable law in your jurisdiction. You are responsible for
  how you use the tool and for any data you collect.
- **`--render` executes real JavaScript.** It loads pages in a real browser and
  will fire analytics, tracking pixels, and any auto-submit forms. Prefer a
  staging environment or a User-Agent your analytics excludes.
- **Scores are local approximations.** Performance/SEO/Security/Accessibility/
  Best-Practices scores are computed locally and approximate — they are **not**
  official numbers and improving them does not guarantee any search ranking or
  business outcome. For canonical Lighthouse/CrUX numbers use `--psi-key` /
  `--crux-key`.
- **No affiliation.** Google, Lighthouse, PageSpeed Insights, Chrome UX Report,
  Search Console, Shopify and other names are trademarks of
  their respective owners; this project is independent and not endorsed by or
  affiliated with them.

## License

Released under the [MIT License](./LICENSE) — free to use, modify, and
distribute, including commercially, with attribution and no warranty. It builds
on excellent open-source libraries credited under [Built with](#built-with)
above, each under its own permissive license.
