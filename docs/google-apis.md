# Google APIs — costs, quotas, and setup (verified April 2026)

All Google APIs we integrate are **free at our expected crawl volume**. Quotas and auth model are tracked here so we know what breaks first if usage scales.

## 1. PageSpeed Insights API v5

Endpoint: `https://www.googleapis.com/pagespeedonline/v5/runPagespeed`
Used for: per-URL Lighthouse lab metrics + CrUX field data (when available).

| Item | Value |
|---|---|
| Cost | $0 |
| Key required | No (low volume), yes (recommended) — `key=` query param |
| Quota per project (with key) | 25,000 queries / day, 240 / minute |
| Quota per user (no key) | ~60 queries / 100 seconds |
| Auth | API key (Cloud Console → Credentials), no OAuth |
| Latency | 10–30 s/page (runs a real Lighthouse pass server-side) |

**What you get back:** `lighthouseResult` (lab — FCP, SI, LCP, TBT, CLS, overall Performance score) + `loadingExperience` (CrUX URL-level field data, p75) + `originLoadingExperience` (CrUX origin-level field data).

**How we use it:** `--psi-key` flag samples the top-N crawled URLs (default 10). Results enrich our Lighthouse-compatible locally-computed scores with canonical Google numbers + real-user field data. Never required — our own scoring is the primary path.

**Cost if we scale:** still free up to 25k/day/project. Above that, create additional projects or request quota increase (no paid tier as of April 2026).

## 2. Chrome UX Report (CrUX) API

Endpoint: `https://chromeuxreport.googleapis.com/v1/records:queryRecord`
Used for: bulk field data (LCP/INP/CLS/TTFB/FCP p75) per URL or origin without the Lighthouse cost.

| Item | Value |
|---|---|
| Cost | $0 |
| Key required | Yes — `key=` query param |
| Quota | 150 queries / minute per project |
| Auth | API key |
| Latency | <1 s |

**What you get back:** CrUX p75 metrics for the requested URL/origin, over the last 28 days. Null for low-traffic URLs (CrUX only reports URLs with sufficient real-user samples).

**How we use it:** `--crux-key` flag enriches every crawled URL with field data where available. Much faster than PSI when we don't need the Lighthouse lab pass.

## 3. URL Inspection API (Search Console)

Endpoint: `https://searchconsole.googleapis.com/v1/urlInspection/index:inspect`
Used for: per-URL index status, last crawl date, canonical URL as seen by Google, mobile usability, rich-results status.

| Item | Value |
|---|---|
| Cost | $0 |
| Key required | OAuth 2.0 (user must own the property in Search Console) |
| Quota | 2,000 queries / day / property |
| Auth | OAuth — more setup than API key |
| Latency | 1–3 s |

**How we use it:** opt-in via `--gsc-oauth` (not implemented in v1). Useful for post-launch audits where we want to know what Google actually indexed vs what we think should be indexable.

**Setup cost:** one-time OAuth flow, store refresh token. Caller must have Search Console access to the property. No dollar cost.

## 4. What we're NOT using (and why)

- **Custom Search JSON API** — paid after 100/day ($5 per 1,000). Would let us check SERP presence but not core to a crawler.
- **Web Risk / Safe Browsing API** — free tier ok, but malware/phishing classification isn't our scope.
- **Indexing API** — only for JobPosting and BroadcastEvent schema. Narrow use case.

## 5. Commercial licensing note

None of these APIs restrict commercial use. Terms: https://developers.google.com/terms. API-returned data (Lighthouse scores, CrUX p75) can be displayed to end users. We must not cache CrUX data for resale as a standalone dataset.

## 6. Rate-limit strategy

Default behaviour when PSI/CrUX is enabled:
- Token-bucket limiter per API (PSI: 240/min, CrUX: 150/min)
- Exponential backoff on 429/503 with jitter
- Per-URL timeout 60 s for PSI, 10 s for CrUX
- On quota exhaustion: log a warning, continue without enrichment, do not fail the crawl
