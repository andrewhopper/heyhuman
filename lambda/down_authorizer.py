"""IoT Core custom authorizer for the page's down channel (spike).

The host page connects to IoT Core over MQTT-over-WebSocket with
  username = <session id>   (plus ?x-amz-customauthorizer-name=... when sent in the username)
  password = <down credential>  minted by POST /f/{id}/down-token
This function checks the credential against the hash on the session record (and that the session
is still pending and the credential unexpired), then returns a policy that allows exactly:
  iot:Connect    client/{prefix}-down-{session}-*
  iot:Subscribe  topicfilter/{prefix}/{session}/down
  iot:Receive    topic/{prefix}/{session}/down
No iot:Publish, no other session, no wildcards from the caller (the session id must match SESSION_RE).

EXPERIMENTAL CODE. Do not use in production.
"""
# File UUID: 2c9f5d71-8a46-4e3b-9b17-6d0e4a8c5f23

from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import Any

from common import SESSION_RE, now, token_matches

MIN_DISCONNECT_SECONDS = 300  # IoT Core lower bound for disconnectAfterInSeconds


def deny() -> dict[str, Any]:
    return {"isAuthenticated": False}


def credentials(event: dict[str, Any]) -> tuple[str, str]:
    mqtt = (event.get("protocolData") or {}).get("mqtt") or {}
    username = str(mqtt.get("username") or "").split("?", 1)[0]
    raw = mqtt.get("password") or ""
    try:
        password = base64.b64decode(raw).decode() if raw else ""
    except (ValueError, UnicodeDecodeError):
        password = ""
    return username, password


def policy(session_id: str) -> str:
    arn = os.environ["IOT_ARN_PREFIX"]  # arn:aws:iot:{region}:{account}
    prefix = os.environ.get("TOPIC_PREFIX", "heyhuman")
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "iot:Connect", "Resource": f"{arn}:client/{prefix}-down-{session_id}-*"},
            {"Effect": "Allow", "Action": "iot:Subscribe", "Resource": f"{arn}:topicfilter/{prefix}/{session_id}/down"},
            {"Effect": "Allow", "Action": "iot:Receive", "Resource": f"{arn}:topic/{prefix}/{session_id}/down"},
        ],
    })


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    from store import store  # read-only: no projection rebuild here

    session_id, password = credentials(event)
    if not SESSION_RE.match(session_id) or not password:
        return deny()
    item = store().get(session_id)
    t = now()
    if not item or item.get("status") != "pending" or int(item.get("expires_at", 0)) <= t:
        return deny()
    if not token_matches(password, item.get("down_hash")) or int(item.get("down_exp", 0)) <= t:
        return deny()
    return {
        "isAuthenticated": True,
        "principalId": hashlib.sha256(session_id.encode()).hexdigest()[:32],
        "disconnectAfterInSeconds": max(MIN_DISCONNECT_SECONDS, int(item["down_exp"]) - t),
        "refreshAfterInSeconds": MIN_DISCONNECT_SECONDS,
        "policyDocuments": [policy(session_id)],
    }
