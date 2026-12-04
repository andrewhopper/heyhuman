"""Local end-to-end (polling mode): page event -> listen -> push -> page receives.

Starts `serve --local` (SQLite, no broker) and drives it the way the host page and the agent do:
the page side over HTTP with the events and down tokens, the agent side through the real CLI.
"""
# File UUID: 4f7a1c92-5d33-4e06-b8d5-2c9e6a0f3b71
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLI = str(ROOT / "cli" / "heyhuman.py")


@pytest.fixture()
def server(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "HEYHUMAN_STORE": "sqlite", "HEYHUMAN_PUBLISH": "none"}
    env.pop("DOWN_AUTHORIZER", None)
    proc = subprocess.Popen([sys.executable, CLI, "serve", "--local", "--host", "127.0.0.1", "--port", str(port),
                             "--db", str(tmp_path / "h.db"), "--public-url", f"http://127.0.0.1:{port}"],
                            env=env, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/sessions/x", timeout=1)
        except urllib.error.HTTPError:
            break
        except OSError:
            time.sleep(0.1)
    cli_env = {k: v for k, v in env.items() if k not in ("HEYHUMAN_AGENT_KEY", "HEYHUMAN_MQTT_URL")}
    cli_env["HEYHUMAN_AGENT_URL"] = url
    yield url, cli_env
    proc.terminate()


def http(method: str, url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def start(env: dict) -> tuple[str, str, str, str]:
    out = subprocess.run([sys.executable, CLI, "start", "--template", "text", "--data", '{"title":"Name the project"}'],
                         env=env, capture_output=True, text=True, check=True)
    created = json.loads(out.stdout)
    base, frag = created["url"].split("#", 1)
    tokens = dict(p.split("=", 1) for p in frag.split("&"))
    return created["session"], base, tokens["t"], tokens["e"]


def read_line(proc: subprocess.Popen, want: str, timeout: float = 15) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        e = json.loads(line)
        if e["type"] == want:
            return e
    raise AssertionError(f"no {want} event from listen")


def test_page_event_listen_push_page_receives(server):
    url, env = server
    sid, page, t, e = start(env)
    listen = subprocess.Popen([sys.executable, CLI, "listen", sid, "--poll", "0.2", "--timeout", "30"],
                              env=env, stdout=subprocess.PIPE, text=True)
    try:
        # 1. The page streams a keystroke and a More like this press.
        assert http("POST", page + "/events", {"token": e, "event": {"source": "form", "kind": "input", "name": "t", "value": "Hey"}})[0] == 201
        assert http("POST", page + "/events", {"token": e, "event": {"source": "host", "kind": "action", "action": "more_like_this"}})[0] == 201
        # 2. The agent sees both, live, as JSON lines.
        assert read_line(listen, "FormEvent")["data"]["value"] == "Hey"
        action = read_line(listen, "FormEvent")
        assert action["data"]["action"] == "more_like_this"
        # 3. The agent (or its worker) pushes a payload in reply.
        js = "document.body.insertAdjacentHTML('beforeend','<button onclick=\"decide(1)\">1</button>')"
        out = subprocess.run([sys.executable, CLI, "push", sid, "--js", "-", "--reply-to", str(action["seq"])],
                             env=env, input=js, capture_output=True, text=True, check=True)
        pushed_seq = json.loads(out.stdout)["seq"]
        assert read_line(listen, "PayloadPushed")["data"]["body"] == js
        # 4. The page mints its down credential and polls; it receives exactly that payload.
        code, cred = http("POST", page + "/down-token", {"token": e})
        assert code == 201 and cred["mode"] == "poll"
        code, got = http("GET", page + "/down?after=0", headers={"X-HeyHuman-Down": cred["token"]})
        assert code == 200 and got["payloads"] == [{"seq": pushed_seq, "kind": "js", "body": js}]
        # 5. The answer ends listen with exit 0.
        assert http("POST", page + "/answer", {"token": t, "decision": "Heyday"})[0] == 200
        assert read_line(listen, "AnswerAccepted")["data"]["decision"] == "Heyday"
        assert listen.wait(timeout=10) == 0
    finally:
        listen.kill()


def test_worker_loop_answers_try_again_with_a_new_payload(server, tmp_path):
    url, env = server
    sid, page, t, e = start(env)
    gen = tmp_path / "gen.py"
    gen.write_text("import json,sys\nr=json.load(sys.stdin)\nprint('```js')\nprint('document.title=' + json.dumps(r['action']))\nprint('```')\n")
    worker = subprocess.Popen([sys.executable, str(ROOT / "examples" / "live-worker" / "worker.py"), sid,
                               "--generate", f"{sys.executable} {gen}", "--timeout", "30"], env=env, stderr=subprocess.DEVNULL)
    try:
        assert http("POST", page + "/events", {"token": e, "event": {"source": "host", "kind": "action", "action": "regenerate"}})[0] == 201
        _, cred = http("POST", page + "/down-token", {"token": e})
        payloads: list = []
        for _ in range(100):
            payloads = http("GET", page + "/down?after=0", headers={"X-HeyHuman-Down": cred["token"]})[1]["payloads"]
            if payloads:
                break
            time.sleep(0.2)
        assert payloads and payloads[0]["body"] == 'document.title="regenerate"'  # fences stripped
        assert http("POST", page + "/answer", {"token": t, "decision": "done"})[0] == 200
        assert worker.wait(timeout=15) == 0
    finally:
        worker.kill()
