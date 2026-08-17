# Example: structured-data (schema markup) audit

A standalone **schema-markup-only audit** — for when the job is "what schema
does this site publish, is it valid, and does any of it actually earn a rich
result?" and you don't need a full crawl to answer it.

> The main crawler already records `Structured Data Types`, `Structured Data
> Formats`, `Has BreadcrumbList` and `Has LocalBusiness` per URL in spider mode
> (see [`../../README.md` → Output columns](../../README.md#output-columns)).
> This script goes deeper on that one dimension: it reads every **entity node**
> rather than just the type names, checks Google's **required properties**, and
> flags the two failure modes a type list cannot show — markup that is present
> but invalid, and markup emitted **twice** by two competing plugins.

## Why a separate schema audit

- **"Has schema" is not the same as "gets a rich result."** WordPress schema
  plugins ship `SiteNavigationElement` on every page by default. Google uses it
  for nothing. A site can look fully marked up and be earning zero search
  features — the `inert_only` column and the `report` format exist to catch
  exactly that.
- **Present but ineligible.** A `Product` without `offers`, a `BreadcrumbList`
  without `itemListElement`, a `LocalBusiness` without `address` — all valid
  JSON, all ineligible. `missing_required` names the property.
- **Two plugins, two entities.** Rank Math, Yoast and Schema & Structured Data
  For WP will all happily emit `Organization` simultaneously. The script flags a
  singleton type declared more than once on a page.
- **Migration / redesign checks.** Diff the `--format summary` output before and
  after a launch to prove no markup was lost.

## Syntaxes and shapes it reads

JSON-LD, **Microdata** (`itemscope`/`itemtype`) and **RDFa** (`typeof`). A
JSON-LD-only reader reports "no structured data" on the many WooCommerce and
Shopify themes that still use Microdata for products.

JSON-LD emitters disagree on shape, and all of these are valid:

```jsonc
{"@type": "Product"}                            // bare object
[{"@type": "Product"}, {"@type": "Offer"}]      // array          (Shopify)
{"@graph": [ ... ]}                             // graph in object (Rank Math, Yoast)
[{"@graph": [ ... ]}, {"@type": "WebSite"}]     // graph in array  (SASWP)
```

Arrays and `@graph` are expanded wherever they occur, at any depth. The walker
is **imported from `crawler.py` rather than reimplemented** — a second copy of
that logic is precisely how the original `@graph`-inside-an-array bug went
unnoticed.

## Usage

From the repo root, with the venv active (see
[`../../GETTING-STARTED.md`](../../GETTING-STARTED.md)):

```bash
# Human-readable overview of a whole site, straight from its sitemap:
python examples/schema-audit/audit_schema.py \
  --sitemap https://example.com/sitemap.xml --format report

# One row per URL, for a spreadsheet:
python examples/schema-audit/audit_schema.py --input urls.txt > schema.csv

# One row per entity node — pivot on `type` or filter `missing_required`:
python examples/schema-audit/audit_schema.py --input urls.txt --format nodes > nodes.csv

# Which types does the site publish, and on what share of pages?
python examples/schema-audit/audit_schema.py --input urls.txt --format summary

# A single page, while you're iterating on a fix:
python examples/schema-audit/audit_schema.py --url https://example.com/ --format report

# CI gate — exit 10 if these types appear nowhere:
python examples/schema-audit/audit_schema.py --input urls.txt \
  --require Product,BreadcrumbList
```

`--limit N` stops after N URLs. `--user-agent` and `--timeout` behave as in the
main crawler. Progress goes to stderr, data to stdout, so redirecting is safe.

## Output

### `--format csv` (default) — one row per URL

| Column | What it tells you |
|---|---|
| `formats` | Which syntaxes the page uses: `JSON-LD`, `Microdata`, `RDFa` |
| `types` | Every distinct `@type` / `itemtype` / `typeof`, union across syntaxes |
| `rich_result_types` | The subset Google can actually turn into a search feature |
| `inert_only` | `Y` when the page's *only* markup is navigation boilerplate |
| `node_count` | Number of entity nodes — a sanity check against `types` |
| `issues` | Missing required properties, duplicate singletons, no eligible type |

### `--format nodes` — one row per entity

`url`, `type`, `kind`, `node_id`, `name`, `missing_required`. Filter
`missing_required` to get a fix list; pivot on `type` to see coverage per
template.

### `kind` classification

| kind | Meaning |
|---|---|
| `rich-result` | Can produce a Google search feature in its own right |
| `supporting` | Helps entity understanding, no feature of its own (`WebSite`, `Person`) |
| `inert` | Google uses it for nothing (`SiteNavigationElement`, `WPHeader`) |
| `other` | Unrecognised — read it and judge by eye (e.g. a `LocalBusiness` subtype) |

Being classified `rich-result` is **necessary, not sufficient** — the required
properties still have to be present, which is what `missing_required` reports.

## Caveats

- **Raw HTML only.** No JavaScript is executed, so schema injected client-side
  is not seen. Use the main crawler's `--render` pass for that (`jsseo.py`
  reports late-injected markup).
- **Not a validator.** It checks Google's *required* properties for the common
  types, not the full schema.org vocabulary or every recommended property.
  Validate the final markup in
  [Google's Rich Results Test](https://search.google.com/test/rich-results).
- **`other` is not a failure.** LocalBusiness has ~80 subtypes and they are not
  enumerated; a type landing in `other` usually just needs a human glance.
