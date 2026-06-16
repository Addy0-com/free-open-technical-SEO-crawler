"""Upstash QStash webhook handler + signature verification.

QStash (https://upstash.com/docs/qstash) is the host webapp's managed HTTP queue. Flow:

    Next.js  →  POST https://qstash.upstash.io/v2/publish/<our-worker-url>
                    body: { "brandProfileId": ..., "request": <AuditRequest> }

    QStash   →  retries + persistence + delivers to our webhook:
                POST https://our-worker/v1/webhook/qstash-audit
                     Upstash-Signature: <JWS>

    Python   →  verify signature, run the audit, ack with 200.

Why QStash over in-process asyncio:
  - Durability: audit survives Python service restart
  - Retry: QStash retries non-2xx responses with exponential backoff
  - Scale: horizontally scale Python workers without coordination

Signature verification uses HS256 JWS (same format QStash's SDKs use).
`QSTASH_CURRENT_SIGNING_KEY` and `QSTASH_NEXT_SIGNING_KEY` come from the
Upstash console. We check both to support key rotation.

Stdlib-only — no extra deps beyond what the service already ships.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Any, Optional
from urllib.parse import urlparse


logger = logging.getLogger(__name__)


# ---------- env ----------

CURRENT_SIGNING_KEY = os.getenv("QSTASH_CURRENT_SIGNING_KEY", "")
NEXT_SIGNING_KEY = os.getenv("QSTASH_NEXT_SIGNING_KEY", "")


# ---------- errors ----------

class QStashSignatureError(ValueError):
    """Raised on invalid QStash signatures."""


# ---------- JWS HS256 verification ----------

def _b64url_decode(data: str) -> bytes:
    """Decode base64url with missing padding."""
    pad = len(data) % 4
    if pad:
        data += "=" * (4 - pad)
    return base64.urlsafe_b64decode(data)


def _verify_jws(token: str, key: str) -> dict[str, Any]:
    """Verify an HS256 JWS and return the decoded payload."""
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
    except ValueError as exc:
        raise QStashSignatureError("malformed JWS") from exc

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        key.encode("utf-8"), signing_input, hashlib.sha256,
    ).digest()
    actual_sig = _b64url_decode(signature_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise QStashSignatureError("signature mismatch")

    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
    except (ValueError, UnicodeDecodeError) as exc:
        raise QStashSignatureError("invalid base64 segments") from exc

    if header.get("alg") != "HS256":
        raise QStashSignatureError(f"unexpected alg: {header.get('alg')!r}")
    return payload


def verify_qstash_signature(
    *,
    signature_header: Optional[str],
    body: bytes,
    url: str,
    clock_skew_s: int = 60,
) -> dict[str, Any]:
    """Verify a QStash `Upstash-Signature` header.

    Raises QStashSignatureError on any failure.

    Checks:
      1. Header present.
      2. JWS signature valid under current or next signing key.
      3. `iss = "Upstash"`.
      4. `sub = request URL` (so a webhook can't be replayed against another
         endpoint).
      5. `nbf <= now <= exp` with tolerance.
      6. `body` SHA-256 matches the `body` claim.
    """
    if not signature_header:
        raise QStashSignatureError("missing Upstash-Signature header")
    if not CURRENT_SIGNING_KEY:
        raise QStashSignatureError("QSTASH_CURRENT_SIGNING_KEY not set")

    # Try current key first, then next (rotation).
    payload = None
    for key in (CURRENT_SIGNING_KEY, NEXT_SIGNING_KEY):
        if not key:
            continue
        try:
            payload = _verify_jws(signature_header, key)
            break
        except QStashSignatureError:
            continue
    if payload is None:
        raise QStashSignatureError(
            "signature did not verify against current or next signing key",
        )

    if payload.get("iss") != "Upstash":
        raise QStashSignatureError(f"unexpected iss: {payload.get('iss')!r}")

    # Subject = the full URL QStash delivered to. Compare case-insensitively
    # on host and exactly on path.
    expected_sub_u = urlparse(url)
    actual_sub_u = urlparse(payload.get("sub") or "")
    if (expected_sub_u.hostname or "").lower() != (actual_sub_u.hostname or "").lower() \
       or expected_sub_u.path != actual_sub_u.path:
        raise QStashSignatureError(
            f"subject mismatch: expected {url} got {payload.get('sub')!r}",
        )

    now = int(time.time())
    nbf = int(payload.get("nbf", 0))
    exp = int(payload.get("exp", 0))
    if nbf and now + clock_skew_s < nbf:
        raise QStashSignatureError("token not yet valid")
    if exp and now - clock_skew_s > exp:
        raise QStashSignatureError("token expired")

    body_hash_claim = payload.get("body", "")
    expected_hash = base64.urlsafe_b64encode(
        hashlib.sha256(body).digest(),
    ).rstrip(b"=").decode("ascii")
    if body_hash_claim != expected_hash:
        raise QStashSignatureError("body hash mismatch")

    return payload
