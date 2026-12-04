"""Human-facing pages, behind a public Function URL.

GET  /f/{id}            host page: strict CSP, sandboxed iframe, host-rendered confirm bar
GET  /f/{id}/content    the agent's HTML, served with a CSP sandbox and no network access
POST /f/{id}/answer     one-time answer: token must match, session pending and unexpired

Bidirectional channel (spike), authorized by the events token minted with the answer token:
POST /f/{id}/events      one page event (pick, keystroke, Try again, More like this) -> FormEvent, up topic
POST /f/{id}/down-token  mint a short-lived, subscribe-only down credential for this session
GET  /f/{id}/down?after=N  payloads pushed by the agent (polling path; header X-HeyHuman-Down)

EXPERIMENTAL CODE. Do not use in production.
"""
# File UUID: 9c4e2a71-3d58-4b06-8f1e-5a7b3c9d2e60

from __future__ import annotations

import json
import os
import re
import secrets
from typing import Any

from common import (
    DOWN_CREDENTIAL_SECONDS,
    MAX_DECISION_CHARS,
    MAX_STREAM_EVENTS,
    MAX_UP_EVENT_BYTES,
    SESSION_RE,
    header,
    json_response,
    method_and_path,
    now,
    parse_body,
    query_param,
    sha256,
    token_matches,
    topic_for,
)
from store import load_session, publisher, session_stream, store
from page import content_page, host_page, status_page

CONTENT_CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)


def host_csp(nonce: str, extra_connect: str = "") -> str:
    connect = f"'self' {extra_connect}".strip()
    return (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
        f"frame-src 'self'; connect-src {connect}; img-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    )


_endpoint: str | None = None


def iot_endpoint() -> str:
    """IoT Core data endpoint for the page's MQTT-over-WebSocket connection (cached per container)."""
    global _endpoint
    if _endpoint is None:
        _endpoint = os.environ.get("IOT_ENDPOINT") or ""
        if not _endpoint:
            import boto3

            _endpoint = boto3.client("iot").describe_endpoint(endpointType="iot:Data-ATS")["endpointAddress"]
    return _endpoint


def down_mode() -> str:
    """mqtt when the stack has an IoT custom authorizer for the down topic, else poll (local mode)."""
    return "mqtt" if os.environ.get("DOWN_AUTHORIZER") else "poll"


def html_response(status: int, body: str, csp: str) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Content-Security-Policy": csp,
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
        "body": body,
    }


def load_open_session(session_id: str) -> tuple[dict[str, Any] | None, str]:
    """Return (item, state) where state is pending, answered, expired or missing."""
    if not SESSION_RE.match(session_id):
        return None, "missing"
    item = load_session(session_id)
    if not item:
        return None, "missing"
    if item["status"] != "pending":
        return item, str(item["status"])
    if int(item["expires_at"]) <= now():
        return item, "expired"
    return item, "pending"


def show_host(session_id: str) -> dict[str, Any]:
    nonce = secrets.token_urlsafe(16)
    item, state = load_open_session(session_id)
    if state != "pending" or item is None:
        return html_response(404 if state == "missing" else 410, status_page(state, nonce), host_csp(nonce))
    extra = f"wss://{iot_endpoint()}" if down_mode() == "mqtt" else ""
    return html_response(200, host_page(session_id, str(item.get("message", "")), nonce), host_csp(nonce, extra))


def show_content(session_id: str) -> dict[str, Any]:
    item, state = load_open_session(session_id)
    if state != "pending" or item is None:
        return html_response(404, "<!doctype html><p>Not available.</p>", CONTENT_CSP)
    return html_response(200, content_page(str(item["html"])), CONTENT_CSP)


def answer(session_id: str, event: dict[str, Any]) -> dict[str, Any]:
    body = parse_body(event)
    if body is None or not SESSION_RE.match(session_id):
        return json_response(400, {"error": "bad request"})
    token, decision = body.get("token"), body.get("decision")
    if not isinstance(token, str) or not isinstance(decision, str):
        return json_response(400, {"error": "token and decision are required"})
    if not decision or len(decision) > MAX_DECISION_CHARS:
        return json_response(400, {"error": f"decision must be 1 to {MAX_DECISION_CHARS} chars"})

    answered_at = now()
    if not store().answer(session_id, sha256(token), decision, answered_at):
        # Same answer for a wrong token, a reused link and an expired one.
        return json_response(409, {"error": "this link can no longer be answered"})

    # If publishing fails the answer is still stored; the agent's status poll gets it.
    published = publisher().publish(topic_for(session_id), json.dumps({"session": session_id, "decision": decision, "answered_at": answered_at}))
    store().append_next(session_stream(session_id), "AnswerPublished", {"published": published}, now())
    return json_response(200, {"status": "answered", "published": published})


KIND_RE = re.compile(r"^[a-z][a-z_]{0,31}$")
ACTIONS = ("regenerate", "more_like_this")
UP_KEYS = {"source", "kind", "action", "name", "value", "ref"}


def clean_up_event(raw: object) -> dict[str, Any] | None:
    """Validate one page event. Primitives only, known keys only, 1 KB at most."""
    if not isinstance(raw, dict) or not set(raw) <= UP_KEYS:
        return None
    if raw.get("source") not in ("form", "host") or not isinstance(raw.get("kind"), str) or not KIND_RE.match(raw["kind"]):
        return None
    if not all(isinstance(v, (str, int, float, bool)) or v is None for v in raw.values()):
        return None
    if raw["kind"] == "action" and (raw.get("source") != "host" or raw.get("action") not in ACTIONS):
        return None
    if "action" in raw and raw["kind"] != "action":
        return None
    if len(json.dumps(raw).encode()) > MAX_UP_EVENT_BYTES:
        return None
    return {k: v for k, v in raw.items() if v is not None}


def events_session(session_id: str, token: object) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(item, error response): the session must be pending and the events token must match."""
    item, state = load_open_session(session_id)
    if state != "pending" or item is None:
        return None, json_response(410 if state in ("answered", "expired") else 404, {"error": "session is not open"})
    if not token_matches(token, item.get("events_token_hash")):
        return None, json_response(403, {"error": "forbidden"})
    return item, None


def post_event(session_id: str, event: dict[str, Any]) -> dict[str, Any]:
    body = parse_body(event)
    if body is None:
        return json_response(400, {"error": "bad request"})
    _, err = events_session(session_id, body.get("token"))
    if err:
        return err
    data = clean_up_event(body.get("event"))
    if data is None:
        return json_response(413 if len(json.dumps(body.get("event")).encode()) > MAX_UP_EVENT_BYTES else 400,
                             {"error": f"event must be a small object (at most {MAX_UP_EVENT_BYTES} bytes) with source and kind"})
    at = now()
    seq = store().append_next(session_stream(session_id), "FormEvent", data, at, max_seq=MAX_STREAM_EVENTS)
    if seq is None:
        return json_response(429, {"error": "this session has reached its event limit"})
    published = publisher().publish(topic_for(session_id, "up"), json.dumps({"session": session_id, "seq": seq, "type": "FormEvent", "data": data, "at": at}))
    return json_response(201, {"seq": seq, "published": published})


def mint_down(session_id: str, event: dict[str, Any]) -> dict[str, Any]:
    body = parse_body(event)
    if body is None:
        return json_response(400, {"error": "bad request"})
    token = body.get("token")
    item, err = events_session(session_id, token)
    if err or item is None:
        return err or json_response(404, {"error": "not found"})
    at = now()
    down = secrets.token_urlsafe(32)
    down_exp = min(int(item["expires_at"]), at + DOWN_CREDENTIAL_SECONDS)
    if not store().set_down(session_id, sha256(str(token)), sha256(down), down_exp, at):
        return json_response(410, {"error": "session is not open"})
    out: dict[str, Any] = {"mode": down_mode(), "token": down, "expires_at": down_exp}
    if out["mode"] == "mqtt":
        prefix = os.environ.get("TOPIC_PREFIX", "heyhuman")
        out.update(endpoint=iot_endpoint(), authorizer=os.environ["DOWN_AUTHORIZER"], topic=topic_for(session_id, "down"),
                   username=session_id, client_id=f"{prefix}-down-{session_id}-{secrets.token_hex(4)}")
    return json_response(201, out)


def read_down(session_id: str, event: dict[str, Any]) -> dict[str, Any]:
    item, state = load_open_session(session_id)
    if state != "pending" or item is None:
        return json_response(410 if state in ("answered", "expired") else 404, {"error": "session is not open"})
    if not token_matches(header(event, "x-heyhuman-down"), item.get("down_hash")) or int(item.get("down_exp", 0)) <= now():
        return json_response(403, {"error": "forbidden"})
    try:
        after = max(0, int(query_param(event, "after") or 0))
    except ValueError:
        return json_response(400, {"error": "after must be an integer"})
    events = store().read(session_stream(session_id), after)
    payloads = [{"seq": e["seq"], "kind": e["data"]["kind"], "body": e["data"]["body"]} for e in events if e["type"] == "PayloadPushed"]
    return json_response(200, {"payloads": payloads, "last_seq": events[-1]["seq"] if events else after})


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    method, path = method_and_path(event)
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "f":
        session_id = parts[1]
        rest = parts[2:]
        if method == "GET" and not rest:
            return show_host(session_id)
        if method == "GET" and rest == ["content"]:
            return show_content(session_id)
        if method == "POST" and rest == ["answer"]:
            return answer(session_id, event)
        if method == "POST" and rest == ["events"]:
            return post_event(session_id, event)
        if method == "POST" and rest == ["down-token"]:
            return mint_down(session_id, event)
        if method == "GET" and rest == ["down"]:
            return read_down(session_id, event)
    return json_response(404, {"error": "not found"})
