#!/usr/bin/env python3
"""
Generic CSS-selector extractor — example use: auditing site navigation.

Reads a URL list (one per line; blank lines and `#` comments skipped) and pulls
out elements matching a CSS selector from each page, writing CSV to stdout. The
crawler already maps the full internal link graph in spider mode (the `inlinks`
/ `outlinks_external` sheets); this little script is for the narrower question
"what's in a specific region of the page?" — most usefully the primary
navigation and the footer, which should be consistent site-wide.

Navigation / footer link-audit examples:
    # Every primary-nav link's anchor text, per page:
    python extract.py --input urls.txt --selector "nav a" > nav-text.csv
    # Every footer link target (href), per page:
    python extract.py --input urls.txt --selector "footer a[href]" --attr href > footer-links.csv
    # Header CTA buttons:
    python extract.py --input urls.txt --selector "header a.button" > header-cta.csv

Generic examples (any region):
    python extract.py --input urls.txt --selector "main p a[href^=http]" --attr href > body-links.csv
    python extract.py --input urls.txt --selector "article h2" > h2s.csv

Pipe the CSV into a spreadsheet and pivot on `value` to spot nav/footer links
that differ between pages (inconsistent navigation), or count distinct footer
targets to find footer-link bloat.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import httpx
from bs4 import BeautifulSoup


def read_urls(path: Path) -> list[str]:
    urls = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", type=Path, required=True, help="text file, one URL per line")
    p.add_argument("--selector", required=True, help="CSS selector, e.g. 'nav a' or 'footer a[href]'")
    p.add_argument("--attr", default=None,
                   help="if set, emit this attribute (e.g. 'href') instead of the element text")
    p.add_argument("--timeout", type=float, default=30.0)
    p.add_argument("--user-agent", default="SEO-Crawler-Extract/1.0")
    p.add_argument("--no-follow-redirects", action="store_true")
    args = p.parse_args()

    urls = read_urls(args.input)

    w = csv.writer(sys.stdout)
    w.writerow(["url", "final_url", "status", "match_index", "value"])

    headers = {"User-Agent": args.user_agent}
    with httpx.Client(
        follow_redirects=not args.no_follow_redirects,
        timeout=args.timeout,
        headers=headers,
    ) as client:
        for url in urls:
            try:
                r = client.get(url)
            except Exception as e:
                w.writerow([url, "", "", "", f"ERROR: {e}"])
                continue

            final_url = str(r.url)
            status = r.status_code

            if "text/html" not in r.headers.get("content-type", "").lower():
                w.writerow([url, final_url, status, "", "SKIP: non-html"])
                continue

            try:
                soup = BeautifulSoup(r.text, "lxml")
                matches = soup.select(args.selector)
            except Exception as e:
                w.writerow([url, final_url, status, "", f"ERROR parsing: {e}"])
                continue

            if not matches:
                w.writerow([url, final_url, status, "", ""])
                continue

            for i, el in enumerate(matches):
                if args.attr:
                    value = el.get(args.attr, "")
                else:
                    value = el.get_text(" ", strip=True)
                w.writerow([url, final_url, status, i, value])

    return 0


if __name__ == "__main__":
    sys.exit(main())
