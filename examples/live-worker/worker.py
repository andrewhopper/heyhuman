#!/usr/bin/env python3
"""Worker loop for the HeyHuman bidirectional channel (spike). EXPERIMENTAL CODE.

Reads `heyhuman.py listen <session>` and, for every Try again (action=regenerate) or More like this
(action=more_like_this) event, runs a generator command and pushes its output to the page with
`heyhuman.py push`. The generator gets a JSON request on stdin and must print only the payload
(JavaScript by default, or an HTML body with --kind html). Any harness with a shell can run it:

  python3 examples/live-worker/worker.py <session> --generate "claude -p --model sonnet"
  python3 examples/live-worker/worker.py <session> --generate "./my-generator.sh" --kind html

The request on stdin: {"session", "action", "event", "form_html", "recent_events", "last_payload",
"instructions"}. Exit code follows listen: 0 once the human answered, 2 on expiry.
"""
# File UUID: 9d4c2a17-5d33-4b8e-8f61-3a7e0c5d9b42

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections import deque

CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "cli", "heyhuman.py")
ACTIONS = ("regenerate", "more_like_this")
INSTRUCTIONS = {
    "js": ("Write JavaScript that runs inside the form's sandboxed iframe and changes the page in place. "
           "There is no network access. Call decide(value) for answers, emit(kind, value) for custom events. "
           "Print only the code."),
    "html": ("Write the full HTML body that replaces the form. Inline <script> is allowed, with no network access. "
             "Buttons call decide(value). Print only the HTML."),
}


def strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session")
    ap.add_argument("--generate", required=True, help="command that reads the request JSON on stdin and prints the payload")
    ap.add_argument("--kind", choices=("js", "html"), default="js")
    ap.add_argument("--cli", default=CLI)
    ap.add_argument("--timeout", type=int, default=3600)
    a = ap.parse_args(argv)

    listen = subprocess.Popen([sys.executable, a.cli, "listen", a.session, "--timeout", str(a.timeout)],
                              stdout=subprocess.PIPE, text=True)
    recent: deque[dict] = deque(maxlen=30)
    form_html, last_payload = "", None
    assert listen.stdout is not None
    for line in listen.stdout:
        e = json.loads(line)
        recent.append(e)
        if e["type"] == "SessionCreated":
            form_html = e["data"].get("html", "")
        if e["type"] == "PayloadPushed":
            last_payload = e["data"].get("body")
        if e["type"] != "FormEvent" or e["data"].get("action") not in ACTIONS:
            continue
        request = {"session": a.session, "action": e["data"]["action"], "event": e, "form_html": form_html,
                   "recent_events": list(recent), "last_payload": last_payload, "instructions": INSTRUCTIONS[a.kind]}
        gen = subprocess.run(shlex.split(a.generate), input=json.dumps(request), capture_output=True, text=True, timeout=300)
        payload = strip_fences(gen.stdout)
        if gen.returncode != 0 or not payload:
            print(f"[worker] generator failed for seq {e['seq']}: {gen.stderr.strip()[:200]}", file=sys.stderr)
            continue
        pushed = subprocess.run([sys.executable, a.cli, "push", a.session, f"--{a.kind}", "-", "--reply-to", str(e["seq"])],
                                input=payload, capture_output=True, text=True)
        print(f"[worker] seq {e['seq']} {e['data']['action']} -> {pushed.stdout.strip() or pushed.stderr.strip()}", file=sys.stderr)
    return listen.wait()


if __name__ == "__main__":
    sys.exit(main())
