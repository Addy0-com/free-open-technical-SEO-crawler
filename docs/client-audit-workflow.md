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

**Only mark `DONE` what has been re-crawled and verified.** Marking a partially
fixed item `DONE` loses the remainder.

**A partially fixed item is `In progress - <very short note>`,** not `TO DO`. The
note says what moved and what is left, in a few words that fit the column without
wrapping: `In progress - redirected, sync on the day`, `In progress - 4 of 476
written`, `In progress - metadata done, bodies still match`. The full account goes
in the description; the status has to be readable at a glance in a filtered view.
`TO DO` means nothing has happened yet.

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

### Disclose changes made during the audit window

An audit that spans more than one crawl is normal, and so is fixing something
urgent before the document ships — a live spam injection or a broken form should
not wait on a deliverable. What is not acceptable is a client reading numbers
that silently describe three different states of their site.

Put a preface at the top of the summary tab, above the header row, before the
sheet goes anywhere. It covers four things:

1. **The dates.** Which crawl is the baseline, which is the re-crawl, and what
   else fed in — a dedicated scan, a schema run, live checks.
2. **What you changed, and why it could not wait.** Name each fix and say who
   made it. Anything remediated mid-audit keeps the original finding *and* the
   verified current state on one row, so the history is not lost.
3. **What only looks like it changed.** Counts that moved because the crawl got
   better — a flag not passed the first time, a column that did not exist, a
   defect since fixed — are better measurement, not site changes. Say so, or the
   client reads them as regressions.
4. **What genuinely got worse.** A regression between crawls belongs in the
   preface as well as its own row. It is the one thing a reader must not skim.

**Denominators move between crawls, and that is not an error.** If the baseline
saw 64 HTML pages and the re-crawl 65, both are right for their date. State the
reason in the preface and leave the row figures alone. Establish *why* the count
moved before writing it up: a page added to the site and a page the baseline lost
to a crawler defect look identical in a diff and mean opposite things.

**An analytics fix needs a warning, not just a tick.** Removing a duplicate GA4
tag roughly halves recorded pageviews and makes bounce rate look worse from that
date. That instruction goes in the preface, not only in the row — the person
reading the GA4 numbers next month is not the person reading this sheet today.

### Proofread the consolidated list before it ships

Flattening a baseline pass and a follow-up pass into one list produces the same
finding two or three times, worded differently each time. It is the most visible
flaw an otherwise good sheet can have. Read the list by Category and merge:

- **One finding, one row.** A baseline row, a later re-measurement of the same
  thing, and a risk-framed restatement of it are one row — the count carries the
  movement (`3 (was 1)`) and the description carries both readings.
- **Keep cross-listings, but label them.** A finding that genuinely belongs to
  two categories — heading structure is Content *and* Accessibility, viewport is
  Page Experience *and* Accessibility — stays in both, with each copy saying
  `Also listed under X` and the fix written out once.
- **One row per action, not per source.** Three Search Console rows covering
  verification, sitemap submission and the manual-action check are one row too
  many, unless each is genuinely a separate job for a different person.
- **Check tense against Status.** A row whose Description says a fix was made
  while its Recommendation still tells the client to make it reads as unproofed.
  Once an item is DONE, the Recommendation becomes verification.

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

## 4. Re-crawl after remediation

The deliverable is not finished when it ships. Someone works the TO DO list and
the audit has to be re-run to close it out. That run is a **comparison**, not a
fresh audit, so it does not get fresh choices.

**Archive the previous run, then repeat the original command exactly.** Same
mode, same seed, same flags. A re-crawl that adds or drops a flag measures a
different thing and the diff stops meaning anything — `--check-external` is the
one usually forgotten, and its absence silently blanks every outbound status.

```bash
mkdir -p clients/<brand>/archive/$(date +%F)
mv clients/<brand>/crawl/* clients/<brand>/archive/$(date +%F)/
# then the identical gather command from § 1
```

**Never resume into the previous checkpoint.** `<output>.jsonl` is keyed by URL
and skips what it already has, so a resume returns the *old* measurements for
every fixed page. Move it aside, as above, and crawl fresh.

**Diff the runs before rewriting any row.** Rows move for two different reasons
and only one of them is remediation:

```bash
python - <<'PY'
import json
def load(p): return {r["Address"]: r for r in map(json.loads, open(p))}
a = load("clients/<brand>/archive/<date>/audit.xlsx.jsonl")
b = load("clients/<brand>/crawl/audit.xlsx.jsonl")
for url in sorted(a | b):
    x, y = a.get(url), b.get(url)
    if not x: print("NEW    ", url); continue
    if not y: print("GONE   ", url); continue
    for k in ("Status Code", "Indexability", "Title 1", "H1-1"):
        if x.get(k) != y.get(k):
            print(f"{k:14} {url}\n    was {x.get(k)!r}\n    now {y.get(k)!r}")
PY
```

A field that changed because the *crawler* changed is not a fix. Check the
NEW/GONE lines against the crawler's own history before reporting either as a
site change: a page that appears because a fetch defect was fixed is not a new
page, and a page that vanishes because the crawl was capped is not a deletion.

**Know what a re-crawl cannot close.** It re-measures anything in the crawl and
the render pass. It says nothing about a manual action, GSC or Bing
verification, field Core Web Vitals, colour contrast, keyboard operation, or
anything checked once by hand in a browser. Those rows keep their previous
Status until someone re-checks them at source; do not let a clean crawl imply
they cleared.

**Update the shipped sheet, not a new one.** One list, `Status` carrying the
movement, `DONE` only where the re-crawl actually verified it, and a partially
fixed item `In progress - <short note>` with the remainder named. Then re-read
the preface from § 2: it now describes a third state of the site, so its dates, its fixed list and
its regressions all need to say so.

## 5. Reproducibility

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
