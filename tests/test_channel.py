"""Bidirectional channel (spike): up events, down credentials, payload push, authorizer scoping.

Runs against DynamoDB (moto) and SQLite through the `aws` fixture.
"""
# File UUID: 6b1e8d34-5d33-4c8d-a2f7-9e0c4b7a5d38
import base64
import json
import os
from typing import Any

import agent_handler
import common
import down_authorizer
import human_handler
import store


def ev(method: str, path: str, body: Any = None, query: str = "", headers: dict | None = None) -> dict:
    e: dict = {"rawPath": path, "rawQueryString": query, "headers": headers or {}, "requestContext": {"http": {"method": method}}}
    if body is not None:
        e["body"] = json.dumps(body)
    return e


def create(ttl: int = 600) -> tuple[str, str, str]:
    r = agent_handler.handler(ev("POST", "/sessions", {"html": "<input name='q'>", "ttl_seconds": ttl}), None)
    assert r["statusCode"] == 201, r
    b = json.loads(r["body"])
    frag = dict(p.split("=", 1) for p in b["url"].split("#", 1)[1].split("&"))
    return b["session"], frag["t"], frag["e"]


def up(sid: str, token: str, event: dict) -> dict:
    return human_handler.handler(ev("POST", f"/f/{sid}/events", {"token": token, "event": event}), None)


def mint(sid: str, token: str) -> dict:
    return human_handler.handler(ev("POST", f"/f/{sid}/down-token", {"token": token}), None)


def down(sid: str, cred: str, after: int = 0) -> dict:
    return human_handler.handler(ev("GET", f"/f/{sid}/down", query=f"after={after}", headers={"X-HeyHuman-Down": cred}), None)


def push(sid: str, kind: str = "js", body: str = "document.body.append('more')", **extra: Any) -> dict:
    return agent_handler.handler(ev("POST", f"/sessions/{sid}/down", {"kind": kind, "body": body, **extra}), None)


def events(sid: str, after: int = 0) -> list[dict]:
    r = agent_handler.handler(ev("GET", f"/sessions/{sid}/events", query=f"after={after}"), None)
    assert r["statusCode"] == 200, r
    return json.loads(r["body"])["events"]


def answer(sid: str, token: str) -> dict:
    return human_handler.handler(ev("POST", f"/f/{sid}/answer", {"token": token, "decision": "yes"}), None)


def test_link_carries_separate_events_token_stored_only_as_hash(aws):
    sid, t, e = create()
    assert t != e and len(e) >= 43
    item = store.store().get(sid)
    assert e not in json.dumps(item, default=str) and item["events_token_hash"] == common.sha256(e)


def test_form_event_is_recorded_published_and_streamed(aws):
    sid, _, e = create()
    r = up(sid, e, {"source": "form", "kind": "input", "name": "q", "value": "hel"})
    assert r["statusCode"] == 201
    seq = json.loads(r["body"])["seq"]
    assert aws.published[-1]["topic"] == f"heyhuman/{sid}/up"
    assert json.loads(aws.published[-1]["payload"])["data"]["value"] == "hel"
    got = events(sid)
    assert [x["type"] for x in got] == ["SessionCreated", "FormEvent"] and got[-1]["seq"] == seq
    assert not any(k.endswith("_hash") for x in got for k in x["data"])  # hashes never leave the server
    assert [x["type"] for x in events(sid, after=1)] == ["FormEvent"]


def test_host_actions_try_again_and_more_like_this(aws):
    sid, _, e = create()
    assert up(sid, e, {"source": "host", "kind": "action", "action": "regenerate"})["statusCode"] == 201
    assert up(sid, e, {"source": "host", "kind": "action", "action": "more_like_this"})["statusCode"] == 201
    assert up(sid, e, {"source": "host", "kind": "action", "action": "delete_everything"})["statusCode"] == 400
    assert up(sid, e, {"source": "form", "kind": "action", "action": "regenerate"})["statusCode"] == 400  # only the host's buttons
    assert [x["data"].get("action") for x in events(sid)[1:]] == ["regenerate", "more_like_this"]


def test_events_token_cannot_answer_and_does_not_consume_answer_token(aws):
    sid, t, e = create()
    assert up(sid, e, {"source": "form", "kind": "pick", "value": "yes"})["statusCode"] == 201
    assert answer(sid, e)["statusCode"] == 409  # events token is not an answer token
    assert answer(sid, t)["statusCode"] == 200  # the answer token still works after events
    assert up(sid, e, {"source": "form", "kind": "input", "value": "late"})["statusCode"] == 410  # closed after the answer
    kinds = [x["type"] for x in events(sid)]
    assert kinds == ["SessionCreated", "FormEvent", "AnswerAccepted", "AnswerPublished"]


def test_answer_token_and_wrong_token_cannot_post_events_or_mint(aws):
    sid, t, _ = create()
    assert up(sid, t, {"source": "form", "kind": "input"})["statusCode"] == 403
    assert up(sid, "nope", {"source": "form", "kind": "input"})["statusCode"] == 403
    assert mint(sid, t)["statusCode"] == 403
    other, _, e2 = create()
    assert up(sid, e2, {"source": "form", "kind": "input"})["statusCode"] == 403  # another session's events token


def test_up_event_validation_and_size_limit(aws):
    sid, _, e = create()
    big = {"source": "form", "kind": "input", "value": "x" * (common.MAX_UP_EVENT_BYTES + 1)}
    assert up(sid, e, big)["statusCode"] == 413
    assert up(sid, e, {"source": "form", "kind": "input", "extra": 1})["statusCode"] == 400
    assert up(sid, e, {"source": "form", "kind": "input", "value": {"nested": 1}})["statusCode"] == 400
    assert up(sid, e, {"source": "evil", "kind": "input"})["statusCode"] == 400
    assert up(sid, e, {"source": "form", "kind": "Bad Kind"})["statusCode"] == 400


def test_stream_cap_returns_429(aws, monkeypatch):
    monkeypatch.setattr(human_handler, "MAX_STREAM_EVENTS", 3)
    monkeypatch.setattr(agent_handler, "MAX_STREAM_EVENTS", 3)
    sid, _, e = create()
    assert up(sid, e, {"source": "form", "kind": "input"})["statusCode"] == 201  # seq 2
    assert up(sid, e, {"source": "form", "kind": "input"})["statusCode"] == 201  # seq 3
    assert up(sid, e, {"source": "form", "kind": "input"})["statusCode"] == 429
    assert push(sid)["statusCode"] == 429


def test_push_records_payload_publishes_down_and_page_polls_it(aws):
    sid, _, e = create()
    r = mint(sid, e)
    assert r["statusCode"] == 201
    cred = json.loads(r["body"])
    assert cred["mode"] == "poll" and cred["expires_at"] <= common.now() + common.DOWN_CREDENTIAL_SECONDS
    p = push(sid, "js", "document.body.append('more')", reply_to=1)
    assert p["statusCode"] == 201
    seq = json.loads(p["body"])["seq"]
    assert aws.published[-1]["topic"] == f"heyhuman/{sid}/down"
    got = json.loads(down(sid, cred["token"])["body"])
    assert got["payloads"] == [{"seq": seq, "kind": "js", "body": "document.body.append('more')"}]
    assert json.loads(down(sid, cred["token"], after=seq)["body"])["payloads"] == []
    pushed = [x for x in events(sid) if x["type"] == "PayloadPushed"][0]["data"]
    assert pushed["body"] == "document.body.append('more')" and pushed["reply_to"] == 1 and pushed["sha256"]
    assert "DownCredentialIssued" in [x["type"] for x in events(sid)]


def test_push_size_kind_and_closed_session(aws):
    sid, t, _ = create()
    assert push(sid, "js", "x" * (common.MAX_PAYLOAD_BYTES + 1))["statusCode"] == 413
    assert push(sid, "css", "body{}")["statusCode"] == 400
    assert push(sid, "html", "")["statusCode"] == 400
    assert push("B" * 22)["statusCode"] == 404
    assert answer(sid, t)["statusCode"] == 200
    assert push(sid)["statusCode"] == 410


def test_down_credential_is_read_only_and_session_bound(aws):
    sid, t, e = create()
    cred = json.loads(mint(sid, e)["body"])["token"]
    assert up(sid, cred, {"source": "form", "kind": "input"})["statusCode"] == 403  # cannot publish up
    assert answer(sid, cred)["statusCode"] == 409  # cannot answer
    assert mint(sid, cred)["statusCode"] == 403  # cannot mint more
    other, _, e2 = create()
    json.loads(mint(other, e2)["body"])
    assert down(other, cred)["statusCode"] == 403  # cannot read another session
    assert down(sid, "wrong")["statusCode"] == 403
    newer = json.loads(mint(sid, e)["body"])["token"]
    assert down(sid, cred)["statusCode"] == 403 and down(sid, newer)["statusCode"] == 200  # newest credential only
    assert answer(sid, t)["statusCode"] == 200
    assert down(sid, newer)["statusCode"] == 410


def test_down_credential_expires(aws, monkeypatch):
    sid, _, e = create(ttl=3600)  # session outlives the 15-minute credential
    cred = json.loads(mint(sid, e)["body"])
    assert cred["expires_at"] <= common.now() + common.DOWN_CREDENTIAL_SECONDS
    real = common.now()
    monkeypatch.setattr(human_handler, "now", lambda: real + common.DOWN_CREDENTIAL_SECONDS + 1)
    monkeypatch.setattr(down_authorizer, "now", lambda: real + common.DOWN_CREDENTIAL_SECONDS + 1)
    monkeypatch.setenv("IOT_ARN_PREFIX", "arn:aws:iot:us-east-1:111111111111")
    assert down(sid, cred["token"])["statusCode"] == 403  # session still open, credential expired
    assert down_authorizer.handler(auth_event(sid, cred["token"]), None) == {"isAuthenticated": False}
    assert mint(sid, e)["statusCode"] == 201  # the page mints a fresh one


def test_session_rehydrates_with_down_credential(aws):
    sid, _, e = create()
    cred = json.loads(mint(sid, e)["body"])["token"]
    s = store.store()
    if hasattr(s, "client"):
        s.client.delete_item(TableName=s.name, Key={"session_id": {"S": sid}})
    else:
        s.db.execute("DELETE FROM sessions WHERE session_id = ?", (sid,)); s.db.commit()
    assert down(sid, cred)["statusCode"] == 200  # projection rebuilt from DownCredentialIssued


def test_mqtt_mode_returns_scoped_connection_details_and_csp(aws, monkeypatch):
    monkeypatch.setenv("DOWN_AUTHORIZER", "heyhuman-down")
    monkeypatch.setenv("IOT_ENDPOINT", "abc-ats.iot.us-east-1.amazonaws.com")
    monkeypatch.setattr(human_handler, "_endpoint", None)
    sid, _, e = create()
    cred = json.loads(mint(sid, e)["body"])
    assert cred["mode"] == "mqtt" and cred["topic"] == f"heyhuman/{sid}/down" and cred["username"] == sid
    assert cred["client_id"].startswith(f"heyhuman-down-{sid}-") and cred["authorizer"] == "heyhuman-down"
    csp = human_handler.handler(ev("GET", f"/f/{sid}"), None)["headers"]["Content-Security-Policy"]
    assert "connect-src 'self' wss://abc-ats.iot.us-east-1.amazonaws.com;" in csp


def auth_event(username: str, password: str) -> dict:
    return {"protocolData": {"mqtt": {"username": username + "?x-amz-customauthorizer-name=heyhuman-down",
                                      "password": base64.b64encode(password.encode()).decode(), "clientId": "x"}}}


def test_authorizer_allows_only_subscribe_and_receive_on_own_down_topic(aws, monkeypatch):
    monkeypatch.setenv("IOT_ARN_PREFIX", "arn:aws:iot:us-east-1:111111111111")
    sid, t, e = create()
    cred = json.loads(mint(sid, e)["body"])["token"]
    r = down_authorizer.handler(auth_event(sid, cred), None)
    assert r["isAuthenticated"] is True and 300 <= r["disconnectAfterInSeconds"] <= common.DOWN_CREDENTIAL_SECONDS
    stmts = json.loads(r["policyDocuments"][0])["Statement"]
    assert sorted(s["Action"] for s in stmts) == ["iot:Connect", "iot:Receive", "iot:Subscribe"]  # no iot:Publish
    resources = [s["Resource"] for s in stmts]
    assert all(sid in res for res in resources) and not any(res.endswith("/*") for res in resources)
    assert f"topic/heyhuman/{sid}/down" in resources[2] and f"topicfilter/heyhuman/{sid}/down" in resources[1]
    # Wrong credential, other session, wildcard injection, events or answer token, closed session: denied.
    other, _, e2 = create()
    assert down_authorizer.handler(auth_event(other, cred), None) == {"isAuthenticated": False}
    assert down_authorizer.handler(auth_event(sid, e), None) == {"isAuthenticated": False}
    assert down_authorizer.handler(auth_event(sid, t), None) == {"isAuthenticated": False}
    assert down_authorizer.handler(auth_event("+/#", cred), None) == {"isAuthenticated": False}
    assert down_authorizer.handler({"protocolData": {}}, None) == {"isAuthenticated": False}
    assert answer(sid, t)["statusCode"] == 200
    assert down_authorizer.handler(auth_event(sid, cred), None) == {"isAuthenticated": False}


def test_host_page_has_buttons_and_never_runs_agent_js_in_host_origin(aws):
    sid, _, _ = create()
    r = human_handler.handler(ev("GET", f"/f/{sid}"), None)
    body, csp = r["body"], r["headers"]["Content-Security-Policy"]
    assert ">Try again<" in body and ">More like this<" in body
    assert 'sandbox="allow-scripts"' in body and "allow-same-origin" not in body
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    host_js = body.split("<script nonce=")[1]
    assert "eval(" not in host_js and "new Function" not in host_js and "innerHTML" not in host_js
    content = human_handler.handler(ev("GET", f"/f/{sid}/content"), None)
    assert "connect-src 'none'" in content["headers"]["Content-Security-Policy"]
    assert "unsafe-eval" not in content["headers"]["Content-Security-Policy"]
    assert "e.source!==parent" in content["body"]  # payloads only from the host page


def test_concurrent_writers_get_distinct_seqs(aws):
    sid, t, e = create()
    s = store.store()
    # Simulate a FormEvent landing between the answer's seq read and its write: the answer retries.
    if hasattr(s, "client"):
        real = s.last_seq
        calls = {"n": 0}

        def stale(stream: str) -> int:
            calls["n"] += 1
            if calls["n"] == 1:
                n = real(stream)
                s.append(stream, n + 1, "FormEvent", {"source": "form", "kind": "input"}, common.now())
                return n
            return real(stream)

        s.last_seq = stale
        try:
            assert answer(sid, t)["statusCode"] == 200
        finally:
            del s.last_seq
        seqs = [x["seq"] for x in events(sid)]
        assert seqs == sorted(set(seqs))
        assert [x["type"] for x in events(sid)][:3] == ["SessionCreated", "FormEvent", "AnswerAccepted"]
    else:
        assert answer(sid, t)["statusCode"] == 200
