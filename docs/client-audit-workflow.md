# Client audit workflow

How to take a site from "we've been asked to audit brand X" to a spreadsheet a
client can act on. Brand-agnostic — substitute the site and the brand's own
sheet conventions where they have them.

The crawler produces *data*. This document is about turning that into a
*deliverable*, and about the judgement calls that go wrong if you don't know
them in advance.

---

## 1. Gather

Run these in order. Each is cheap except the render pass.

```bash
# 1. Full crawl + render + outbound link check + reports
python crawler.py --mode spider --seed https://example.com/ \
  --output audit.xlsx --render --render-all --check-external \
  --report-html audit.html --report-json audit.json \
  --report-csv crawl.csv --findings-csv findings.csv

# 2. Structured data, deeper than the crawl's type column
python examples/schema-audit/audit_schema.py \
  --sitemap https://example.com/sitemap.xml --format report > schema-audit.txt

# 3. Nav/footer consistency, when the brief mentions navigation
python examples/link-extraction/extract.py --input urls.txt \
  --selector "footer a[href]" --attr href > footer-links.csv
```

**Always `--check-external`.** Without it every outbound link is recorded with a
blank status and the three outbound response-code rows in the deliverable
cannot be filled. It is the single most commonly forgotten flag.

**Warn the client before `--render` on production.** It executes JavaScript for
real: analytics fire, tracking pixels fire, auto-submit forms submit. Prefer
staging, or a User-Agent their analytics excludes.

### Check the crawl before you trust it

```bash
# Any URL whose fetch failed leaves an error row. Never assume a clean run.
python -c "
import json,collections
rows=[json.loads(l) for l in open('audit.xlsx.jsonl')]
print(collections.Counter(r['Status Code'] for r in rows))
print('error rows:', [r['Address'] for r in rows if r['Status Code']==0])"
```

Then reconcile crawl coverage against the sitemap. A URL in the sitemap with no
internal links is an orphan — a real finding, not a crawl failure. A URL the
crawl reached that the sitemap omits is usually correct if it is noindex.

---

## 2. The deliverable

One workbook. A summary tab that does all the talking, plus detail tabs it
links into.

### Summary tab columns

`Category` | `Issue /name` | `# of issue URLs` | `Description` |
`Recommendation` | `Impact` | `Priority` | `Status`

Add `Detail tab` and `Reference` columns if the client will tolerate them; they
carry clickable links and cost nothing.

- **Impact** — what the issue costs. High / Medium / Low.
- **Priority** — how soon to act, which is *not* the same as impact. A cheap fix
  that unblocks other work outranks its impact; something already handled by the
  platform drops below it.
- **Status** — `DONE`, `TO DO`, `TBD (reason)`, `No action required (reason)`.
  Put the reason in brackets: `No action required (0 found)`,
  `TBD (needs a CrUX API key)`.

Do not split a deliverable into pre-audit and post-audit tabs. Clients find it
confusing. One list, with `Status` carrying the history, then a single post-fix
crawl tab once remediation is done.

**Only mark `DONE` what has been re-crawled and verified.** A partially fixed
item is `TO DO` with the progress noted in the description — marking it `DONE`
loses the remainder.

### Detail tab column specs

**301 redirect recommendations:**

`Root URL` | `HTTP Status Code` | `1st redirect link in chain` |
`2nd redirect link in chain` |
`Recommended single 301 redirect for root URL to a single final URL`

Hops broken out one per column, `--` where a hop does not exist. HTTP Status
Code is what the *root* URL returns — 301 vs 302 is the point of the tab, and
the final status hides it.

**Issue (hyper)links** — one row per link *instance*, internal and external:

`Issue link URL` | `Anchor Text` | `Linking URL` | `Location` | `Crawl Status` |
`Nofollow` | `Image` | `JavaScript Status` | `Internal` | `Malformed` |
`Sponsored` | `UGC` | `CSS Path` | `Recommendation`

Anchor Text reads `Empty` when blank. Crawl Status in words, not codes:
`Not Found`, `Redirect (301)`, `Blocked by host (403)`.

### Cross-references

Summary rows point at their detail tab, and detail tabs open with a note
explaining scope. Where a topic is covered by a separate document, cite it
rather than duplicating: `Also see "brand accessibility audit.pdf" for the
failing element snapshots.`

### Scope: what belongs in an SEO audit

Site security that a crawl did not surface — comment spam moderation, form
captchas, admin hardening — belongs in its own report. Keep the SEO-visible
overlap and reference the other document. In practice that means keeping:

- response headers (crawl-surfaced, and Page Experience adjacent)
- HTTPS and certificate expiry
- outbound links to spam domains (the crawl found them; they leak equity and
  risk a manual action)
- anything checkable in Search Console

---

## 3. Judgement calls that go wrong

Each of these produced a wrong recommendation at least once before being
caught. They are not obvious from the data alone.

### Performance

**Never quote the Performance score without its caveat.** The local render
applies no CPU throttling, so TBT reads 0ms on every page, and Speed Index is
not collected at all. In Lighthouse's mobile weighting that is 40% of the score,
30 points of it a guaranteed perfect. Treat the number as "no LCP/FCP/CLS
problem detected", not "the site is fast". TTFB, LCP and CLS are trustworthy;
TBT is not; INP is never measurable in a lab. Re-run with `--psi-key` before the
number goes in front of anyone.

### Links

**403 and 999 are not broken.** They are bot-blocking — LinkedIn, Yell and many
corporate sites do it. A crawler is refused where a person is not. Status them
`Blocked by host (403)` with `Ok for users; no action required.` Note that the
same URL can return 403 one day and 200 the next, so a single reading proves
little.

**Never recommend a redirect's final URL blindly.** Two traps: a login
interstitial hides the real target in a `?next=` parameter (`web.facebook.com`
does this, `www.facebook.com` does not), and a redirect that dumps a specific
page onto a generic hub is not an equivalent page — flag it for a human rather
than recommending the hub.

### Structured data

**"Has schema" is not "earns a rich result."** WordPress schema plugins ship
`SiteNavigationElement` on every page by default and Google uses it for nothing.
A site can look fully marked up and earn zero search features.

**Match the schema to the business model.** `Product` is for retail goods.
A services business selling assessments, consultations or bookings — even
through WooCommerce or Shopify — models them as `Service` with a nested `Offer`.
Declaring a service as a product is a structured-data mismatch.

**Do not mark up a business's own testimonials.** Google's self-serving review
policy makes reviews about a business, hosted by that business, ineligible for
star snippets. It earns nothing and risks a manual action. Drive review volume
to the Google Business Profile instead.

**`FAQPage` no longer produces rich results** for anyone outside recognised
government and health sites (restricted August 2023). Still useful for
understanding; do not schedule it as a visible win.

### Accessibility

An automated crawl catches roughly 30–40% of WCAG issues. A dedicated
single-page scan goes deeper on one page; the crawl goes wider at less depth.
Report both and label each row's scope — they are complements, not rivals, and a
good crawl score alongside a "non-compliant" scan verdict is not a contradiction.

Colour contrast and keyboard operation are **not tested** by either. Their
absence from a report is not a pass; say so explicitly.

### Analytics

Two tags on one GA4 property double `page_view` but not sessions, so **bounce
rate looks artificially good**. When the duplicate is removed, pageviews roughly
halve and bounce rate appears to worsen. That is the correction showing, not a
regression — annotate the date and warn whoever reads the numbers next.

---

## 4. Reproducibility

Commit the tooling before shipping figures. A client audit whose numbers cannot
be regenerated is a liability, and crawls cannot be repeated after the site
changes.

Never commit crawl output, client CSVs, `.env` or scraped data. Keep them
untracked in the working directory or an ignored archive folder.

When re-running an audit for comparison, archive the previous run rather than
overwriting it:

```bash
mkdir -p .audit-archive/run-$(date +%F)
mv audit.xlsx audit.xlsx.*.jsonl audit.json audit.html .audit-archive/run-$(date +%F)/
```

Resumable crawls checkpoint to `<output>.jsonl`. Do not resume across a crawler
change that adds a column — old checkpoint rows lack the key and write blank,
silently mixing schemas. Start fresh instead.
