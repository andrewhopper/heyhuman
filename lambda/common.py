"""Shared helpers for the hardened HeyHuman Lambdas.

EXPERIMENTAL CODE. Do not use in production.
"""
# File UUID: 2b7e4c19-5a83-4d6f-9e02-71c3a8f4d5b6

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{22}$")  # secrets.token_urlsafe(16)
MAX_HTML_BYTES = 64 * 1024
MAX_MESSAGE_CHARS = 500
MAX_DECISION_CHARS = 2000
DEFAULT_TTL_SECONDS = 600
MAX_TTL_SECONDS = 3600
RECORD_GRACE_SECONDS = 86400  # DynamoDB deletes the record a day after expiry

# Bidirectional channel (spike): up = page -> agent, down = agent -> page.
MAX_UP_EVENT_BYTES = 1024           # one FormEvent from the page
MAX_PAYLOAD_BYTES = 32 * 1024       # one agent payload (JS or HTML) pushed to the page
MAX_STREAM_EVENTS = 2000            # cap on a session stream; FormEvents and payloads stop at this seq
DOWN_CREDENTIAL_SECONDS = 900       # a down credential lives 15 minutes, never past the session
PAYLOAD_KINDS = ("js", "html")


def topic_for(session_id: str, channel: str = "response") -> str:
    """heyhuman/{id}/response (answer), heyhuman/{id}/up (page events), heyhuman/{id}/down (payloads)."""
    return f"{os.environ.get('TOPIC_PREFIX', 'heyhuman')}/{session_id}/{channel}"


def token_matches(token: object, expected_hash: object) -> bool:
    """Constant-time check of a clear token against a stored SHA-256 hash."""
    import hmac

    if not isinstance(token, str) or not token or not isinstance(expected_hash, str) or not expected_hash:
        return False
    return hmac.compare_digest(sha256(token), expected_hash)


def public_event(e: dict[str, Any]) -> dict[str, Any]:
    """An event as the agent may read it: stored hashes are removed."""
    data = {k: v for k, v in (e.get("data") or {}).items() if not k.endswith("_hash")}
    return {**e, "data": data}


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def now() -> int:
    return int(time.time())


def json_response(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        "body": json.dumps(body),
    }


def parse_body(event: dict[str, Any]) -> dict[str, Any] | None:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64

        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def query_param(event: dict[str, Any], name: str) -> str | None:
    params = event.get("queryStringParameters") or {}
    if name in params:
        return params[name]
    from urllib.parse import parse_qs

    got = parse_qs(event.get("rawQueryString") or "").get(name)
    return got[0] if got else None


def header(event: dict[str, Any], name: str) -> str | None:
    for k, v in (event.get("headers") or {}).items():
        if k.lower() == name.lower():
            return v
    return None


def method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    return method, event.get("rawPath", "/")
