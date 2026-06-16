"""CrawlAuth → HTTP headers.

Translates the per-request `CrawlAuth` wire model (see schemas.py) into a
dict of request headers that the crawler applies to every fetch during an
audit. Stateless, pure function — the worker never stores credentials.

Security:
  - Header names for `custom_headers` validated in the schema against RFC
    7230 token chars; this module treats them as trusted after validation.
  - `basic` builds the Authorization header via stdlib base64 — no shelling
    out, no external deps.
  - `shopify_rfc9421` parses the `expires=` timestamp inside signature_input
    and raises `CrawlAuthExpired` when past expiry. Callers translate that
    into a clean UI warning ("rotate the signature in Shopify admin").
  - Never logs credential values — only emits auth-type labels.
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime, timezone
from typing import Union

from .schemas import (
    CrawlAuthBasic,
    CrawlAuthBearer,
    CrawlAuthCustomHeaders,
    CrawlAuthNone,
    CrawlAuthShopifyRfc9421,
)


logger = logging.getLogger(__name__)

# Shopify expires=... pattern. Accepts optional surrounding whitespace + any
# non-digit separator pair in the signature_input structured field.
_SHOPIFY_EXPIRES_RE = re.compile(r"expires=(\d+)")


CrawlAuthLike = Union[
    CrawlAuthNone,
    CrawlAuthBasic,
    CrawlAuthBearer,
    CrawlAuthShopifyRfc9421,
    CrawlAuthCustomHeaders,
]


class CrawlAuthExpired(RuntimeError):
    """Raised for shopify_rfc9421 when the signature has passed expiry."""

    def __init__(self, expires_at: datetime):
        super().__init__(
            f"Shopify signature expired at {expires_at.isoformat()}; "
            f"regenerate in Shopify admin → Crawler Access.",
        )
        self.expires_at = expires_at


def resolve_headers(auth: CrawlAuthLike) -> dict[str, str]:
    """Return the headers to inject into every crawl request.

    Does not set User-Agent, Accept, Accept-Language — those are crawler
    defaults applied separately.
    """
    if isinstance(auth, CrawlAuthNone):
        return {}

    if isinstance(auth, CrawlAuthBasic):
        token = base64.b64encode(
            f"{auth.username}:{auth.password}".encode("utf-8"),
        ).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    if isinstance(auth, CrawlAuthBearer):
        return {"Authorization": f"{auth.scheme} {auth.token}"}

    if isinstance(auth, CrawlAuthShopifyRfc9421):
        exp = _parse_shopify_expiry(auth.signature_input)
        if exp is not None and exp <= datetime.now(tz=timezone.utc):
            raise CrawlAuthExpired(exp)
        sig_agent = auth.signature_agent.strip()
        if not (sig_agent.startswith('"') and sig_agent.endswith('"')):
            sig_agent = f'"{sig_agent}"'
        return {
            "Signature": auth.signature,
            "Signature-Input": auth.signature_input,
            "Signature-Agent": sig_agent,
        }

    if isinstance(auth, CrawlAuthCustomHeaders):
        # Schema validator already rejected unsafe names + control chars.
        return dict(auth.headers)

    raise ValueError(f"unhandled CrawlAuth variant: {type(auth).__name__}")


def shopify_expires_at(auth: CrawlAuthShopifyRfc9421) -> datetime | None:
    """Public helper for the UI — surfaces signature expiry without
    triggering a crawl."""
    return _parse_shopify_expiry(auth.signature_input)


def _parse_shopify_expiry(signature_input: str) -> datetime | None:
    m = _SHOPIFY_EXPIRES_RE.search(signature_input)
    if not m:
        return None
    try:
        return datetime.fromtimestamp(int(m.group(1)), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def describe_auth(auth: CrawlAuthLike) -> str:
    """Short log-safe description. Never reveals credential values."""
    if isinstance(auth, CrawlAuthNone):
        return "none"
    if isinstance(auth, CrawlAuthBasic):
        return f"basic (user={auth.username!r})"
    if isinstance(auth, CrawlAuthBearer):
        return f"bearer (scheme={auth.scheme!r})"
    if isinstance(auth, CrawlAuthShopifyRfc9421):
        exp = shopify_expires_at(auth)
        return (f"shopify_rfc9421 (expires={exp.isoformat()})"
                if exp else "shopify_rfc9421 (no expiry in input)")
    if isinstance(auth, CrawlAuthCustomHeaders):
        return f"custom_headers ({len(auth.headers)} header(s))"
    return "unknown"
