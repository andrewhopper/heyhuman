"""Architecture and sequence diagrams for the bidirectional channel spike (SVG; render PNG with rsvg-convert).

Style: black ink on off-white, all-caps labels, one burnt-orange accent for what this feature adds.
  python3 diagrams.py && for f in *.svg; do rsvg-convert -z 2 "$f" -o "${f%.svg}.png"; done
"""
# File UUID: 3b8e5f20-5d33-4d1a-9c47-0e6b2a8f7d15
from html import escape
from pathlib import Path

INK, BG, OR, FILL, ACC = "#1a1a1a", "#f5f0e6", "#c85a00", "#fffdf7", "#fbe7d6"
FONT = "DejaVu Sans, Helvetica, Arial, sans-serif"
DATE, UID = "2026-12-03", "5d338d"
HERE = Path(__file__).parent


def text(x, y, s, size=13, weight=700, color=INK, anchor="middle"):
    return f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{escape(s)}</text>'


def box(x, y, w, h, lines, acc=False):
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{ACC if acc else FILL}" stroke="{OR if acc else INK}" stroke-width="2.5"/>']
    top = y + h / 2 - (len(lines) - 1) * 9 + 5
    for i, ln in enumerate(lines):
        out.append(text(x + w / 2, top + i * 18, ln, 14 if i == 0 else 11, 700 if i == 0 else 400))
    return "".join(out)


def arrow(x1, y1, x2, y2, label="", acc=False, dash=False, lx=None, ly=None, anchor="middle"):
    c = OR if acc else INK
    d = ' stroke-dasharray="7 5"' if dash else ""
    m = "a" if acc else "k"
    out = f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="2.2"{d} marker-end="url(#{m})"/>'
    if label:
        out += text(lx if lx is not None else (x1 + x2) / 2, ly if ly is not None else (y1 + y2) / 2 - 6, label, 11, 700, c, anchor)
    return out


def svg(w, h, body, title, version="v1"):
    defs = (f'<defs><marker id="k" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0,0 L10,5 L0,10 z" fill="{INK}"/></marker>'
            f'<marker id="a" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0,0 L10,5 L0,10 z" fill="{OR}"/></marker></defs>')
    stamp = text(w - 16, h - 14, f"{version} · {UID} · {DATE}", 11, 400, "#7a7466", "end")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{defs}'
            f'<rect width="{w}" height="{h}" fill="{BG}"/>{text(24, 38, title, 20, 800, INK, "start")}{body}{stamp}</svg>')


def architecture():
    b = []
    # columns: phone | human λ | stores | agent λ | agent side
    b.append(f'<rect x="20" y="70" width="290" height="420" rx="14" fill="none" stroke="{INK}" stroke-width="2" stroke-dasharray="4 4"/>')
    b.append(text(165, 92, "PHONE BROWSER", 13))
    b.append(box(40, 110, 250, 110, ["HOST PAGE (OUR ORIGIN)", "holds answer + events tokens", "TRY AGAIN · MORE LIKE THIS", "confirm bar · MQTT/WSS client"]))
    b.append(box(40, 300, 250, 120, ["SANDBOXED IFRAME", "agent HTML, opaque origin", "connect-src 'none'", "runs pushed JS/HTML"], True))
    b.append(arrow(130, 300, 130, 222, "", True))
    b.append(arrow(200, 222, 200, 300, "", True))
    b.append(text(60, 266, "EVENTS", 10, 700, OR, "start"))
    b.append(text(210, 266, "PAYLOADS", 10, 700, OR, "start"))
    b.append(text(165, 470, "postMessage only", 11, 400))

    b.append(box(390, 110, 220, 120, ["HUMAN URL λ", "public, token-gated", "/answer  /events", "/down-token  /down"]))
    b.append(box(390, 300, 220, 100, ["DOWN AUTHORIZER λ", "IoT custom authorizer", "hash check → policy for", "{id}/down: SUB + RECEIVE"], True))
    b.append(box(690, 110, 210, 100, ["DYNAMODB", "sessions (projection)", "events: session#{id} stream"]))
    b.append(box(690, 300, 210, 120, ["IOT CORE", "{id}/response", "{id}/up   (page events)", "{id}/down (payloads)"], True))
    b.append(box(980, 110, 200, 100, ["AGENT URL λ", "SigV4 · /sessions/{id}/events", "/sessions/{id}/down"]))
    b.append(box(1250, 90, 230, 100, ["MAIN AGENT", "heyhuman.py listen", "JSON lines on stdout"]))
    b.append(box(1250, 260, 230, 110, ["SONNET WORKER", "reads listen, generates", "heyhuman.py push --js/--html"], True))

    b.append(arrow(290, 150, 390, 150, "POST /events", True))
    b.append(arrow(290, 190, 390, 190, "POST /answer", False, ly=184))
    b.append(arrow(610, 160, 690, 160, "append", False))
    b.append(arrow(560, 230, 720, 300, "publish up", True, lx=670, ly=262))
    b.append(arrow(690, 360, 610, 360, "authorize", True))
    b.append(arrow(690, 400, 290, 400, "", True))
    b.append(text(490, 418, "MQTT OVER WSS: {id}/down (SUBSCRIBE ONLY)", 11, 700, OR))
    b.append(arrow(390, 250, 290, 250, "GET /down", True, lx=340, ly=243))
    b.append(arrow(980, 160, 900, 160, "PayloadPushed", True, ly=180))
    b.append(arrow(1060, 210, 880, 300, "publish down", True, lx=1000, ly=262))
    b.append(arrow(1250, 130, 1180, 130, "listen", False, ly=120))
    b.append(arrow(1250, 310, 1180, 190, "push", True, lx=1235, ly=245, anchor="end"))
    b.append(arrow(1365, 190, 1365, 258, "spawn", False, lx=1378, ly=230, anchor="start"))
    b.append(text(24, 512, "LOCAL MODE (serve --local): NO IOT CORE; THE HOST PAGE POLLS GET /f/{id}/down AND listen POLLS THE AGENT ROUTE.", 12, 400, INK, "start"))
    b.append(text(24, 530, "ORANGE = ADDED BY THIS SPIKE. AGENT JS ONLY EVER RUNS IN THE SANDBOX; THE HOST PAGE RELAYS IT AND NEVER EVALUATES IT.", 12, 700, INK, "start"))
    return svg(1500, 560, "".join(b), "HEYHUMAN LIVE CHANNEL: ARCHITECTURE")


def sequence():
    cols = ["HUMAN", "SANDBOX IFRAME", "HOST PAGE", "HUMAN λ", "EVENT STREAM", "IOT CORE", "AGENT λ", "MAIN AGENT", "SONNET WORKER"]
    acc_cols = {1, 8}
    x0, dx, top = 90, 165, 80
    msgs = [
        ("WRITE", None),
        (0, 1, "TYPES \"HEY\"", 0), (1, 2, "postMessage up {input}", 0), (2, 3, "POST /events (events token)", 1),
        (3, 4, "FormEvent seq n", 0), (3, 5, "publish {id}/up", 1), (5, 7, "wake (optional)", 0), (7, 6, "GET /sessions/{id}/events", 0),
        (6, 7, "JSON line: FormEvent", 0),
        ("REGENERATE LOOP", None),
        (0, 2, "TAPS TRY AGAIN", 0), (2, 3, "POST /events {action: regenerate}", 1), (3, 4, "FormEvent seq m", 0),
        (7, 8, "spawn (once) / listen", 1), (8, 8, "GENERATE JS (SONNET)", 1), (8, 6, "push --js --reply-to m", 1),
        (6, 4, "PayloadPushed (full body)", 0), (6, 5, "publish {id}/down", 1), (5, 2, "MQTT/WSS (authorizer) or GET /down", 1),
        (2, 1, "postMessage payload", 1), (1, 1, "RUN IN SANDBOX, REDRAW", 1), (1, 2, "applied → payload_applied event", 0),
        ("ANSWER", None),
        (1, 2, "decide(v) → CONFIRM BAR", 0), (2, 3, "POST /answer (answer token)", 0), (3, 4, "AnswerAccepted", 0),
        (6, 7, "JSON line: AnswerAccepted → listen exits 0", 0),
    ]
    step = 34
    h = top + 60 + step * len(msgs) + 60
    w = x0 + dx * (len(cols) - 1) + 100
    b = []
    for i, c in enumerate(cols):
        x = x0 + dx * i
        acc = i in acc_cols
        b.append(f'<rect x="{x - 72}" y="{top}" width="144" height="34" rx="8" fill="{ACC if acc else FILL}" stroke="{OR if acc else INK}" stroke-width="2.2"/>')
        b.append(text(x, top + 22, c, 11))
        b.append(f'<line x1="{x}" y1="{top + 34}" x2="{x}" y2="{h - 50}" stroke="#9b9384" stroke-width="1.4" stroke-dasharray="3 5"/>')
    y = top + 70
    for m in msgs:
        if m[1] is None:
            b.append(f'<rect x="14" y="{y - 16}" width="{w - 28}" height="22" fill="#ebe4d4"/>')
            b.append(text(24, y, m[0], 12, 800, INK, "start"))
            y += step
            continue
        a, c, label, acc = m
        xa, xc = x0 + dx * a, x0 + dx * c
        if a == c:
            col = OR if acc else INK
            b.append(f'<path d="M{xa},{y - 8} h34 v14 h-30" fill="none" stroke="{col}" stroke-width="2" marker-end="url(#{"a" if acc else "k"})"/>')
            last = a == len(cols) - 1
            b.append(text(xa - 10 if last else xa + 42, y + 2, label, 11, 700, col, "end" if last else "start"))
        else:
            reply = label.startswith(("JSON line", "applied"))
            end = xc - 6 if xc > xa else xc + 6
            b.append(arrow(xa, y, end, y, "", bool(acc), dash=reply))
            b.append(text((xa + xc) / 2, y - 6, label, 11, 700, OR if acc else INK))
        y += step
    b.append(text(24, h - 22, "ORANGE = ADDED BY THIS SPIKE. DASHED = REPLY. EVERY STEP IS AN EVENT IN session#{id}.", 12, 700, INK, "start"))
    return svg(w, h, "".join(b), "HEYHUMAN LIVE CHANNEL: WRITE + REGENERATE LOOP")


if __name__ == "__main__":
    (HERE / f"arch-{DATE}-{UID}-v1.svg").write_text(architecture())
    (HERE / f"seq-{DATE}-{UID}-v1.svg").write_text(sequence())
