"""seo_crawler — library API for the SEO crawler.

Importable from another Python app (e.g. an AI orchestration webapp) without
the CLI. The CLI wrapper lives in ../crawler.py; legacy static-HTML crawling
also lives there and is still the default path.

The pieces in this package are additive capabilities layered on top of the
static-HTML crawl:

    render    Playwright-based second pass: rendered DOM + lab metrics
    jsseo     Raw-vs-rendered diff and 2026 JS-SEO checks
    scoring   Lighthouse 12-compatible scoring computed locally
    a11y      Accessibility checks on the rendered DOM
    report    Self-contained HTML audit report
    cigate    CI gate with exit code 10
    psi       Optional PageSpeed Insights / CrUX enrichment

Each module is independently callable; nothing here mutates global state.
"""

from __future__ import annotations

__version__ = "0.2.0"
