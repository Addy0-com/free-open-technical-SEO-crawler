# Example: navigation & footer link extraction

A tiny, standalone example of the crawler's generic **CSS-selector extraction** —
pointed at a common technical-SEO job: auditing the links in a site's
**primary navigation** and **footer**.

> The main crawler already maps the *whole* internal link graph in spider mode
> (the `inlinks` / `outlinks_external` sheets — see
> [`../../README.md` → Output columns](../../README.md#output-columns) and
> [`../../docs/playbooks.md`](../../docs/playbooks.md)). This script answers the
> narrower question: **"what links live in a specific region of the page, and
> are they consistent across the site?"**

## Why audit nav & footer links

- **Navigation consistency** — primary nav should be the same on every page;
  links that appear or disappear between templates leak crawl signals and
  confuse users.
- **Footer-link bloat** — bloated footers dilute internal-link equity; counting
  distinct footer targets across the site surfaces it quickly.
- **Orphan / priority pages** — pages that *should* be one click from the nav or
  footer but aren't.
- **Broken or off-site links** — feed the extracted `href` list back through the
  crawler in `list` mode to check status codes.

## Usage

From the repo root, with the venv active (see
[`../../GETTING-STARTED.md`](../../GETTING-STARTED.md)):

```bash
# Primary-nav anchor text, per page:
python examples/link-extraction/extract.py --input urls.txt --selector "nav a" > nav-text.csv

# Footer link targets (href), per page:
python examples/link-extraction/extract.py --input urls.txt \
  --selector "footer a[href]" --attr href > footer-links.csv

# Header call-to-action buttons:
python examples/link-extraction/extract.py --input urls.txt \
  --selector "header a.button" > header-cta.csv
```

`urls.txt` is one URL per line (blank lines and `#` comments skipped).

### Options

| Flag | Purpose |
|---|---|
| `--input` *(required)* | Text file, one URL per line. |
| `--selector` *(required)* | Any CSS selector, e.g. `nav a`, `footer a[href]`, `main p a`. |
| `--attr` | Emit this attribute (e.g. `href`) instead of the element's text. |
| `--timeout` | Per-request timeout in seconds (default 30). |
| `--user-agent` | Override the request User-Agent. |
| `--no-follow-redirects` | Record the first response instead of following redirects. |

## Output

CSV to stdout with columns: `url, final_url, status, match_index, value`.
Pipe it into a spreadsheet and **pivot on `value`** to spot nav/footer links
that differ between pages, or count distinct footer targets to quantify
footer-link bloat. To check the extracted links resolve, save the `href` column
to a file and run it back through the crawler:

```bash
python crawler.py --mode list --input footer-links.txt --output footer-link-check.xlsx
```

## Generalising

`extract.py` is deliberately generic — any CSS selector works (`main h2`,
`article p a[href^=http]`, `[itemprop]`, …), so it's a handy scratch tool
whenever you need one specific element pulled from a list of pages. Please only
run it against sites you own or are authorised to crawl, and respect each site's
`robots.txt`, rate limits, and terms of service (see the project
[Disclaimer](../../README.md#disclaimer)).
