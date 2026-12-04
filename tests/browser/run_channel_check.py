"""Browser check for the bidirectional channel (polling mode), in a real Chrome.

Types in the sandboxed form, presses More like this, pushes JS and HTML payloads from the agent
side, checks they render inside the sandbox, that injected JS cannot reach the network, and that a
button the payload added still goes through the confirm bar. Saves desktop and mobile screenshots.

  python3 -I tests/browser/run_channel_check.py <out-dir> [name-prefix]

EXPERIMENTAL CODE. Do not use in production.
"""
# File UUID: 1a6e9f42-5d33-4c7b-9e08-7b2d4f1c6a95
import asyncio, json, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.async_api import async_playwright

PORT = 8791
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp")
PREFIX = sys.argv[2] if len(sys.argv) > 2 else "channel"
API = f"http://127.0.0.1:{PORT}"
srv = subprocess.Popen([sys.executable, str(Path(__file__).parent / "local_server.py"), str(PORT)])
time.sleep(3)


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, headers={"content-type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    return json.loads(urllib.request.urlopen(req).read())


FORM = ("<h2 style='font-family:sans-serif'>Name the project</h2>"
        "<input name='name' style='width:100%;font-size:18px;padding:8px'>"
        "<div id='ideas'><button style='min-height:48px' onclick=\"decide('Atlas')\">Atlas</button></div>")
s = call("POST", "/sessions", {"html": FORM, "message": "Pick a project name"})
sid = s["session"]


def events():
    return call("GET", f"/sessions/{sid}/events")["events"]


async def wait_for(pred, what, tries=60):
    for _ in range(tries):
        got = [e for e in events() if pred(e)]
        if got:
            return got
        await asyncio.sleep(0.25)
    raise AssertionError(f"timed out waiting for {what}")


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        errors = []
        pg = await b.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        await pg.goto(s["url"]); await pg.wait_for_timeout(800)
        assert "#t=" not in pg.url and "&e=" not in pg.url, "tokens should be stripped from the address bar"
        frame = pg.frame_locator("#form")

        # Up: keystrokes and the host's More like this button become FormEvents.
        await frame.locator("input[name='name']").type("Hey", delay=40)
        await wait_for(lambda e: e["type"] == "FormEvent" and e["data"].get("kind") == "input" and e["data"].get("value") == "Hey", "input event")
        await pg.click("#morelike")
        act = (await wait_for(lambda e: e["data"].get("action") == "more_like_this", "more_like_this"))[0]

        # Down: a JS payload adds buttons inside the sandbox.
        js = ("['Beacon','Cairn'].forEach(function(n){var b=document.createElement('button');b.textContent=n;"
              "b.style.minHeight='48px';b.onclick=function(){decide(n)};document.getElementById('ideas').appendChild(b)})")
        call("POST", f"/sessions/{sid}/down", {"kind": "js", "body": js, "reply_to": act["seq"]})
        await frame.locator("button", has_text="Cairn").wait_for(timeout=8000)
        await wait_for(lambda e: e["data"].get("kind") == "payload_applied" and e["data"].get("value") == "ok", "payload_applied")
        await pg.screenshot(path=str(OUT / f"{PREFIX}-mobile.png"))

        # Injected JS cannot reach the network (connect-src 'none'), and reports so through emit().
        probe = (f"fetch('{API}/sessions/{sid}').then(function(){{emit('net','reached')}},function(){{emit('net','blocked')}})")
        call("POST", f"/sessions/{sid}/down", {"kind": "js", "body": probe})
        net = (await wait_for(lambda e: e["data"].get("kind") == "net", "network probe"))[0]
        assert net["data"]["value"] == "blocked", net

        # Try again: an HTML payload replaces the form, and its buttons still go through the confirm bar.
        await pg.click("#again")
        await wait_for(lambda e: e["data"].get("action") == "regenerate", "regenerate")
        html = ("<h2 style='font-family:sans-serif'>Second round</h2><button id='z' style='min-height:48px'>Zephyr</button>"
                "<script>document.getElementById('z').onclick=function(){decide('Zephyr')}</script>")
        call("POST", f"/sessions/{sid}/down", {"kind": "html", "body": html})
        await frame.locator("#z").click(timeout=8000)
        await pg.wait_for_selector("#bar:not([hidden])")
        assert (await pg.text_content("#val")) == "Zephyr"

        await pg.set_viewport_size({"width": 1280, "height": 900})
        await pg.screenshot(path=str(OUT / f"{PREFIX}-desktop.png"))
        await pg.click("#send"); await pg.wait_for_timeout(800)
        status = call("GET", f"/sessions/{sid}")
        assert status["status"] == "answered" and status["decision"] == "Zephyr", status
        kinds = [e["type"] for e in events()]
        assert kinds.count("PayloadPushed") == 3 and kinds[-2:] == ["AnswerAccepted", "AnswerPublished"], kinds
        print("OK", status, "events:", len(kinds), "console errors:", [e for e in errors if "Content Security Policy" not in e and "Failed to fetch" not in e])
        await b.close()

try:
    asyncio.run(main())
finally:
    srv.terminate()
