#!/usr/bin/env python3
"""
Structured-data (schema markup) audit — standalone.

Answers the narrow question "what schema does this site actually publish, is it
valid, and does any of it earn a rich result?" without running a full crawl.

The main crawler already records `Structured Data Types` / `Structured Data
Formats` per URL in spider mode. This script goes deeper on that one dimension:
it reads every entity node rather than just the type names, checks Google's
required properties, and flags the two failure modes a type list cannot show —
markup that is present but invalid, and markup emitted twice by two plugins.

It reads JSON-LD, Microdata and RDFa. JSON-LD emitters disagree wildly on
shape (bare object, array, @graph in an object, @graph inside an array), so the
node walker is imported from the main crawler rather than reimplemented here —
a second copy is how the original @graph-in-array bug went unnoticed.

Usage — from the repo root, with the venv active:

    # From a URL list:
    python examples/schema-audit/audit_schema.py --input urls.txt > schema.csv

    # Straight from a sitemap (incl. sitemap index):
    python examples/schema-audit/audit_schema.py --sitemap https://example.com/sitemap.xml > schema.csv

    # A single page, human-readable:
    python examples/schema-audit/audit_schema.py --url https://example.com/ --format report

    # Which types does the site publish, and how often?
    python examples/schema-audit/audit_schema.py --input urls.txt --format summary

    # One row per entity node, for pivoting:
    python examples/schema-audit/audit_schema.py --input urls.txt --format nodes > nodes.csv

    # CI gate: fail (exit 10) if these types are missing anywhere:
    python examples/schema-audit/audit_schema.py --input urls.txt --require Product,BreadcrumbList

Exit codes: 0 ok · 10 --require not satisfied · 1 runtime error.
"""
from __future__ import annotations

import argparse
import collections
import csv
import re
import sys
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

# Run from the repo root so the crawler's extractors are importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
try:
    from crawler import (  # noqa: E402
        jsonld_nodes, node_types, collect_structured_data,
    )
except ImportError:  # pragma: no cover
    sys.exit("Run this from the repo root, e.g. "
             "`python examples/schema-audit/audit_schema.py --help`")


# ---------- what schema actually earns you ----------

# Types that can produce a Google rich result / search feature in their own
# right. Being on this list is necessary, not sufficient — the required
# properties below still have to be present.
RICH_RESULT_TYPES = {
    "Article", "NewsArticle", "BlogPosting", "BreadcrumbList", "Product",
    "Offer", "Review", "AggregateRating", "FAQPage", "HowTo", "Event",
    "JobPosting", "LocalBusiness", "Organization", "Recipe", "VideoObject",
    "Course", "SoftwareApplication", "Dataset", "QAPage", "Book", "Movie",
    "ProfilePage", "SpecialAnnouncement", "Vehicle",
}

# Present for entity understanding, but no search feature of their own.
SUPPORTING_TYPES = {
    "WebSite", "WebPage", "CollectionPage", "AboutPage", "ContactPage",
    "ImageObject", "ContactPoint", "PostalAddress", "Person", "ItemList",
    "SearchAction", "GeoCoordinates", "OpeningHoursSpecification",
}

# Emitted by WordPress schema plugins by default. Google uses none of them for
# any rich result, so a site whose only markup is these gets nothing from it.
INERT_TYPES = {
    "SiteNavigationElement", "WPHeader", "WPFooter", "WPSideBar",
}

# Google's required properties, by type. Missing any means the type is
# ineligible for its rich result even though the markup is present.
REQUIRED_PROPS: dict[str, tuple[str, ...]] = {
    "Product": ("name",),
    "Offer": ("price", "priceCurrency"),
    "LocalBusiness": ("name", "address"),
    "Organization": ("name",),
    "Corporation": ("name",),
    "BreadcrumbList": ("itemListElement",),
    "FAQPage": ("mainEntity",),
    "Article": ("headline",),
    "NewsArticle": ("headline",),
    "BlogPosting": ("headline",),
    "Event": ("name", "startDate", "location"),
    "Recipe": ("name", "image"),
    "JobPosting": ("title", "description", "datePosted", "hiringOrganization"),
    "Review": ("itemReviewed", "reviewRating", "author"),
    "VideoObject": ("name", "description", "thumbnailUrl", "uploadDate"),
    "HowTo": ("name", "step"),
    "Course": ("name", "description", "provider"),
}

# A page should not declare these twice — two of them almost always means two
# plugins are both emitting, producing conflicting entities.
SINGLETON_TYPES = {
    "Organization", "WebSite", "LocalBusiness", "BreadcrumbList", "WebPage",
}

# Product needs at least one of these to be eligible, beyond `name`.
PRODUCT_ONE_OF = ("offers", "review", "aggregateRating")


# Organization subtypes inherit organisation rich results (logo, knowledge
# panel), so they count as eligible. LocalBusiness has ~80 further subtypes
# (Plumber, Dentist, …) which are not enumerated — a site using one is rare
# enough to be worth reading in the output as "other" and judging by eye.
ORGANIZATION_SUBTYPES = {
    "Corporation", "OnlineBusiness", "OnlineStore", "NGO", "Consortium",
    "EducationalOrganization", "GovernmentOrganization", "MedicalOrganization",
    "NewsMediaOrganization", "PerformingGroup", "Project", "ResearchOrganization",
    "SportsOrganization", "WorkersUnion", "Airline", "LibrarySystem",
}


def classify(type_name: str) -> str:
    if type_name in INERT_TYPES:
        return "inert"
    if type_name in RICH_RESULT_TYPES or type_name in ORGANIZATION_SUBTYPES:
        return "rich-result"
    if type_name in SUPPORTING_TYPES:
        return "supporting"
    return "other"


# ---------- input ----------

def read_urls(path: Path) -> list[str]:
    urls = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def read_sitemap(client: httpx.Client, url: str, depth: int = 0) -> list[str]:
    """URLs from a sitemap, following one level of sitemap index."""
    if depth > 2:
        return []
    try:
        r = client.get(url)
        r.raise_for_status()
    except httpx.HTTPError as e:
        print(f"warning: could not fetch sitemap {url}: {e}", file=sys.stderr)
        return []
    locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", r.text, re.I | re.S)
    if "<sitemapindex" in r.text.lower():
        out: list[str] = []
        for sm in locs:
            out.extend(read_sitemap(client, sm, depth + 1))
        return out
    return locs


# ---------- per-page analysis ----------

def analyse(url: str, final_url: str, status: int, html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    types, formats = collect_structured_data(soup)
    nodes = jsonld_nodes(soup)

    issues: list[str] = []
    node_rows: list[dict] = []
    type_counts: collections.Counter = collections.Counter()

    for n in nodes:
        for t in node_types(n):
            type_counts[t] += 1
            missing = [p for p in REQUIRED_PROPS.get(t, ()) if not n.get(p)]
            if t == "Product" and not any(n.get(k) for k in PRODUCT_ONE_OF):
                missing.append("offers|review|aggregateRating")
            if missing:
                issues.append(f"{t} missing {'+'.join(missing)}")
            node_rows.append({
                "url": final_url, "type": t, "kind": classify(t),
                "node_id": str(n.get("@id", "")),
                "name": str(n.get("name", n.get("headline", "")))[:120],
                "missing_required": "|".join(missing),
            })

    for t, count in type_counts.items():
        if t in SINGLETON_TYPES and count > 1:
            issues.append(f"{t} declared {count}x (conflicting emitters?)")

    kinds = {classify(t) for t in types}
    if not types:
        issues.append("no structured data of any kind")
    elif "rich-result" not in kinds:
        issues.append("no rich-result-eligible type")

    return {
        "url": url,
        "final_url": final_url,
        "status": status,
        "formats": ", ".join(formats),
        "types": ", ".join(types),
        "rich_result_types": ", ".join(t for t in types if classify(t) == "rich-result"),
        "inert_only": "Y" if types and kinds <= {"inert"} else "N",
        "node_count": len(nodes),
        "issues": "; ".join(issues),
        "_nodes": node_rows,
        "_types": list(types),
    }


def fetch(client: httpx.Client, url: str) -> dict:
    try:
        r = client.get(url)
    except httpx.HTTPError as e:
        return {"url": url, "final_url": "", "status": 0, "formats": "",
                "types": "", "rich_result_types": "", "inert_only": "",
                "node_count": 0, "issues": f"fetch failed: {type(e).__name__}",
                "_nodes": [], "_types": []}
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype.lower():
        return {"url": url, "final_url": str(r.url), "status": r.status_code,
                "formats": "", "types": "", "rich_result_types": "",
                "inert_only": "", "node_count": 0,
                "issues": f"not HTML ({ctype.split(';')[0]})",
                "_nodes": [], "_types": []}
    return analyse(url, str(r.url), r.status_code, r.text)


# ---------- output ----------

PAGE_COLS = ["url", "final_url", "status", "formats", "types",
             "rich_result_types", "inert_only", "node_count", "issues"]


def emit_pages(results: list[dict]) -> None:
    w = csv.DictWriter(sys.stdout, fieldnames=PAGE_COLS, extrasaction="ignore")
    w.writeheader()
    for r in results:
        w.writerow(r)


def emit_nodes(results: list[dict]) -> None:
    w = csv.DictWriter(sys.stdout,
                       fieldnames=["url", "type", "kind", "node_id", "name",
                                   "missing_required"])
    w.writeheader()
    for r in results:
        for n in r["_nodes"]:
            w.writerow(n)


def emit_summary(results: list[dict]) -> None:
    pages = [r for r in results if r["status"] and r["status"] < 400]
    counts = collections.Counter(t for r in pages for t in r["_types"])
    w = csv.writer(sys.stdout)
    w.writerow(["type", "kind", "pages", "% of pages"])
    total = len(pages) or 1
    for t, n in counts.most_common():
        w.writerow([t, classify(t), n, f"{100 * n / total:.0f}%"])


def emit_report(results: list[dict]) -> None:
    pages = [r for r in results if r["status"] and r["status"] < 400]
    total = len(pages) or 1
    counts = collections.Counter(t for r in pages for t in r["_types"])
    no_schema = [r for r in pages if not r["_types"]]
    inert_only = [r for r in pages if r["inert_only"] == "Y"]
    no_rich = [r for r in pages
               if r["_types"] and not r["rich_result_types"]]
    fmts = collections.Counter(f for r in pages for f in r["formats"].split(", ") if f)

    out = sys.stdout.write
    out(f"\nStructured-data audit — {len(pages)} page(s)\n")
    out("=" * 58 + "\n\n")
    out(f"  syntaxes in use        {', '.join(f'{k} ({v})' for k, v in fmts.most_common()) or 'none'}\n")
    out(f"  no schema at all       {len(no_schema)} ({100 * len(no_schema) / total:.0f}%)\n")
    out(f"  navigation markup only {len(inert_only)} ({100 * len(inert_only) / total:.0f}%)\n")
    out(f"  no rich-result type    {len(no_rich)} ({100 * len(no_rich) / total:.0f}%)\n\n")

    out("  types published\n")
    for t, n in counts.most_common():
        out(f"    {n:>4}  {t:<28} {classify(t)}\n")

    problems = [r for r in pages if r["issues"]]
    if problems:
        out(f"\n  pages with issues ({len(problems)})\n")
        for r in problems[:40]:
            out(f"    {r['final_url']}\n      {r['issues']}\n")
        if len(problems) > 40:
            out(f"    … and {len(problems) - 40} more\n")
    out("\n")


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", type=Path, help="text file, one URL per line")
    src.add_argument("--sitemap", help="sitemap or sitemap-index URL")
    src.add_argument("--url", help="a single URL")
    p.add_argument("--format", choices=("csv", "nodes", "summary", "report"),
                   default="csv", help="output shape (default: csv)")
    p.add_argument("--require", default="",
                   help="comma-separated types that must appear somewhere; "
                        "exit 10 if any is missing")
    p.add_argument("--limit", type=int, default=0, help="stop after N URLs")
    p.add_argument("--timeout", type=float, default=30.0)
    p.add_argument("--user-agent", default="SEO-Crawler-SchemaAudit/1.0")
    args = p.parse_args()

    headers = {"User-Agent": args.user_agent}
    with httpx.Client(follow_redirects=True, timeout=args.timeout,
                      headers=headers) as client:
        if args.input:
            urls = read_urls(args.input)
        elif args.sitemap:
            urls = read_sitemap(client, args.sitemap)
        else:
            urls = [args.url]
        if args.limit:
            urls = urls[: args.limit]
        if not urls:
            print("no URLs to check", file=sys.stderr)
            return 1

        results = []
        for i, u in enumerate(urls, 1):
            print(f"\r[{i}/{len(urls)}] {u[:70]:<70}", end="", file=sys.stderr)
            results.append(fetch(client, u))
        print("\r" + " " * 84 + "\r", end="", file=sys.stderr)

    {"csv": emit_pages, "nodes": emit_nodes,
     "summary": emit_summary, "report": emit_report}[args.format](results)

    if args.require:
        found = {t for r in results for t in r["_types"]}
        missing = [t for t in (x.strip() for x in args.require.split(","))
                   if t and t not in found]
        if missing:
            print(f"REQUIRED types missing from every page: {', '.join(missing)}",
                  file=sys.stderr)
            return 10
    return 0


if __name__ == "__main__":
    sys.exit(main())
