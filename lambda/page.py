"""HTML for the human-facing pages.

The host page is ours: it shows the question, frames the agent's HTML in a sandbox, and
renders the confirm bar itself, so the human sees the exact value before it is sent.

EXPERIMENTAL CODE. Do not use in production.
"""
# File UUID: 4a8d1f63-7e29-4c5b-b3a0-8f6e2d1c9b74

from __future__ import annotations

from html import escape

BASE_CSS = """
*{box-sizing:border-box;margin:0}
body{font:16px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#f6f5f1;color:#1c1b19;min-height:100vh;display:flex;flex-direction:column;align-items:center;padding:16px}
.wrap{width:100%;max-width:480px;display:flex;flex-direction:column;gap:12px}
.tag{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:#7a7466}
h1{font-size:20px}
iframe{width:100%;height:60vh;border:1px solid #d9d3c4;border-radius:12px;background:#fff}
.bar{position:sticky;bottom:0;background:#fff;border:2px solid #1c1b19;border-radius:12px;padding:12px;display:flex;flex-direction:column;gap:8px}
.val{font-family:ui-monospace,Menlo,monospace;background:#f6f5f1;padding:8px;border-radius:8px;word-break:break-word}
.row{display:flex;gap:8px}
button{flex:1;min-height:48px;font:600 16px/1 inherit;border-radius:10px;border:0;cursor:pointer}
.send{background:#c2410c;color:#fff}.cancel{background:#e7e3d8;color:#1c1b19}
.note{font-size:13px;color:#7a7466}
.more{background:#fff;color:#1c1b19;border:2px solid #d9d3c4;min-height:44px;font-size:15px}
[hidden]{display:none!important}
"""

HOST_JS = """
const SID = document.body.dataset.sid;
const key = 'heyhuman:' + SID;
const ekey = 'heyhuman-e:' + SID;
const hp = new URLSearchParams(location.hash.slice(1));
if (hp.get('t')) { sessionStorage.setItem(key, hp.get('t')); if (hp.get('e')) sessionStorage.setItem(ekey, hp.get('e')); history.replaceState(null, '', location.pathname); }
const token = sessionStorage.getItem(key);
const etoken = sessionStorage.getItem(ekey);
const base = location.pathname.replace(/\\/$/, '');
const frame = document.getElementById('form');
const bar = document.getElementById('bar');
const val = document.getElementById('val');
const msg = document.getElementById('msg');
let pending = null;
let open = true;
if (!token) { msg.textContent = 'This link is missing its answer token. Open the original link.'; }

// ---- up channel: page events -> POST /f/{id}/events (events token; never the answer token) ----
const upQueue = []; let upBusy = false; let upWindow = Date.now(); let upCount = 0;
function up(ev) {
  if (!etoken || !open) return;
  const now = Date.now();
  if (now - upWindow > 1000) { upWindow = now; upCount = 0; }
  if (++upCount > 10 || upQueue.length > 50) return;  // the sandboxed form cannot flood the agent
  upQueue.push(ev); drainUp();
}
async function drainUp() {
  if (upBusy) return; upBusy = true;
  while (upQueue.length && open) {
    const ev = upQueue.shift();
    try {
      const r = await fetch(base + '/events', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: etoken, event: ev }) });
      if (r.status === 410) open = false;
    } catch (err) { /* best effort: the answer path does not depend on it */ }
  }
  upBusy = false;
}
function formEvent(u) {
  if (!u || typeof u !== 'object') return null;
  const ev = { source: 'form', kind: String(u.kind || '').slice(0, 32) };
  if (u.name !== undefined) ev.name = String(u.name).slice(0, 128);
  if (u.value !== undefined) ev.value = String(u.value).slice(0, 500);
  if (typeof u.ref === 'number') ev.ref = u.ref;
  return ev;
}

// ---- down channel: payloads from the agent -> postMessage into the sandboxed iframe ----
let lastSeq = 0; let pollTimer = null;
function deliver(p) {
  if (!p || typeof p.seq !== 'number' || p.seq <= lastSeq) return;
  if ((p.kind !== 'js' && p.kind !== 'html') || typeof p.body !== 'string' || p.body.length > 32768) return;
  lastSeq = p.seq;
  // '*' because the sandboxed frame has an opaque origin; the payload only ever goes into the sandbox.
  frame.contentWindow && frame.contentWindow.postMessage({ heyhuman: 1, payload: { seq: p.seq, kind: p.kind, body: p.body } }, '*');
}
async function pollDown(cred) {
  if (!open) return;
  try {
    const r = await fetch(base + '/down?after=' + lastSeq, { headers: { 'X-HeyHuman-Down': cred.token } });
    if (r.status === 410) { open = false; return; }
    if (r.status === 403) { return startDown(); }
    if (r.ok) { const j = await r.json(); j.payloads.forEach(deliver); }
  } catch (err) { /* retry on the next tick */ }
  pollTimer = setTimeout(() => pollDown(cred), 1500);
}
function mqttDown(cred, onFail) {
  // Minimal MQTT 3.1.1 over WebSocket: CONNECT (custom authorizer), SUBSCRIBE QoS 1, PUBLISH in, PUBACK, PINGREQ.
  const enc = new TextEncoder();
  const str = (s) => { const b = enc.encode(s); return [b.length >> 8, b.length & 255, ...b]; };
  const len = (n) => { const o = []; do { let d = n % 128; n = Math.floor(n / 128); if (n > 0) d |= 128; o.push(d); } while (n > 0); return o; };
  const pkt = (h, body) => new Uint8Array([h, ...len(body.length), ...body]);
  const ws = new WebSocket('wss://' + cred.endpoint + '/mqtt?x-amz-customauthorizer-name=' + encodeURIComponent(cred.authorizer), ['mqtt']);
  ws.binaryType = 'arraybuffer';
  let buf = new Uint8Array(0); let ping = null; let ok = false;
  ws.onopen = () => {
    const vh = [...str('MQTT'), 4, 0xC2, 0, 60];
    ws.send(pkt(0x10, [...vh, ...str(cred.client_id), ...str(cred.username + '?x-amz-customauthorizer-name=' + cred.authorizer), ...str(cred.token)]));
  };
  ws.onmessage = (m) => {
    const add = new Uint8Array(m.data); const nb = new Uint8Array(buf.length + add.length); nb.set(buf); nb.set(add, buf.length); buf = nb;
    for (;;) {
      if (buf.length < 2) return;
      let mult = 1, rl = 0, i = 1, d;
      do { if (i >= buf.length) return; d = buf[i++]; rl += (d & 127) * mult; mult *= 128; } while (d & 128);
      if (buf.length < i + rl) return;
      const type = buf[0] >> 4, qos = (buf[0] >> 1) & 3, body = buf.slice(i, i + rl); buf = buf.slice(i + rl);
      if (type === 2) {  // CONNACK
        if (body[1] !== 0) { ws.close(); return; }
        ok = true;
        ws.send(pkt(0x82, [0, 1, ...str(cred.topic), 1]));
        ping = setInterval(() => ws.send(new Uint8Array([0xC0, 0])), 30000);
        pollOnce(cred);  // catch up on anything pushed before the subscription
      } else if (type === 3) {  // PUBLISH
        const tl = (body[0] << 8) | body[1]; let o = 2 + tl;
        if (qos > 0) { ws.send(new Uint8Array([0x40, 2, body[o], body[o + 1]])); o += 2; }
        try { deliver(JSON.parse(new TextDecoder().decode(body.slice(o)))); } catch (err) { /* ignore */ }
      }
    }
  };
  ws.onclose = () => { clearInterval(ping); if (open) onFail(ok); };
  ws.onerror = () => { /* onclose follows */ };
}
async function pollOnce(cred) {
  try {
    const r = await fetch(base + '/down?after=' + lastSeq, { headers: { 'X-HeyHuman-Down': cred.token } });
    if (r.ok) { (await r.json()).payloads.forEach(deliver); }
  } catch (err) { /* ignore */ }
}
async function startDown() {
  if (!etoken || !open) return;
  try {
    const r = await fetch(base + '/down-token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: etoken }) });
    if (!r.ok) { if (r.status === 410) open = false; return; }
    const cred = await r.json();
    // Expiry renews itself: IoT Core disconnects at the credential's end (onclose mints a new one), and
    // the polling path gets 403 and mints a new one.
    if (cred.mode === 'mqtt') {
      mqttDown(cred, (wasUp) => { if (wasUp) setTimeout(startDown, 1000); else pollDown(cred); });
    } else {
      clearTimeout(pollTimer); pollDown(cred);
    }
  } catch (err) { setTimeout(startDown, 5000); }
}
// Start after the sandboxed form has loaded, so its shim is listening before the first payload.
frame.addEventListener('load', startDown, { once: true });

document.getElementById('again').addEventListener('click', () => up({ source: 'host', kind: 'action', action: 'regenerate' }));
document.getElementById('morelike').addEventListener('click', () => up({ source: 'host', kind: 'action', action: 'more_like_this' }));

addEventListener('message', (e) => {
  if (e.source !== frame.contentWindow) return;
  const d = e.data;
  if (!d || d.heyhuman !== 1) return;
  if (d.up !== undefined) { const ev = formEvent(d.up); if (ev && ev.kind) up(ev); return; }
  if (d.applied !== undefined) { up({ source: 'form', kind: 'payload_applied', ref: Number(d.applied.seq) || 0, value: d.applied.ok ? 'ok' : String(d.applied.error || 'error').slice(0, 200) }); return; }
  if (d.decision === undefined) return;
  pending = String(d.decision).slice(0, 2000);
  up({ source: 'form', kind: 'pick', value: pending.slice(0, 500) });
  val.textContent = pending;
  bar.hidden = false;
});
document.getElementById('cancel').addEventListener('click', () => { pending = null; bar.hidden = true; });
document.getElementById('send').addEventListener('click', async () => {
  if (pending === null || !token) return;
  bar.hidden = true;
  msg.textContent = 'Sending...';
  try {
    const r = await fetch(location.pathname.replace(/\\/$/, '') + '/answer', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token, decision: pending }),
    });
    if (r.ok) { open = false; clearTimeout(pollTimer); sessionStorage.removeItem(key); sessionStorage.removeItem(ekey); frame.remove(); document.getElementById('more').remove(); msg.textContent = 'Sent: ' + pending; }
    else { msg.textContent = 'Not sent: this link was already used or has expired.'; }
  } catch (err) { msg.textContent = 'Not sent: network error. Try again.'; bar.hidden = false; }
});
"""

SHIM = """<script>
function decide(v){parent.postMessage({heyhuman:1,decision:String(v)},'*')}
function submitRadio(){var s=document.querySelector('input[name="choice"]:checked');if(s)decide(s.value)}
function submitCheckbox(){var c=[].slice.call(document.querySelectorAll('input[name="choice"]:checked')).map(function(x){return x.value});if(c.length)decide(c.join(','))}
function emit(kind,value,name){parent.postMessage({heyhuman:1,up:{kind:String(kind),value:value===undefined?undefined:String(value),name:name===undefined?undefined:String(name)}},'*')}
(function(){
  function field(t){return t&&t.tagName&&/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)&&t.type!=='password'}
  function val(t){return t.type==='checkbox'||t.type==='radio'?(t.checked?t.value:''):t.value}
  var timers={};
  document.addEventListener('input',function(e){var t=e.target;if(!field(t))return;var k=t.name||t.id||'';
    clearTimeout(timers[k]);timers[k]=setTimeout(function(){emit('input',val(t),k)},250)},true);
  document.addEventListener('change',function(e){var t=e.target;if(field(t))emit('change',val(t),t.name||t.id||'')},true);
  // Agent payloads arrive from the host page only. They run here, in the sandbox: no network, no host origin.
  addEventListener('message',function(e){
    if(e.source!==parent)return;var d=e.data;if(!d||d.heyhuman!==1||!d.payload)return;var p=d.payload;
    try{
      if(p.kind==='html'){document.body.innerHTML=p.body;
        [].slice.call(document.body.querySelectorAll('script')).forEach(function(old){var s=document.createElement('script');s.textContent=old.textContent;old.replaceWith(s)})}
      else if(p.kind==='js'){var s=document.createElement('script');s.textContent=p.body;document.body.appendChild(s);s.remove()}
      parent.postMessage({heyhuman:1,applied:{seq:p.seq,ok:true}},'*')
    }catch(err){parent.postMessage({heyhuman:1,applied:{seq:p.seq,ok:false,error:String(err)}},'*')}
  });
})();
</script>"""

# New user-visible strings for the bidirectional channel; provenance in
# docs/feature/2026-12-03-bidirectional-channel-5d338d/copy.yml (labels are the owner's words).
STRINGS = {"try_again": "Try again", "more_like_this": "More like this"}


def host_page(session_id: str, message: str, nonce: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Your agent has a question</title>
<style nonce="{nonce}">{BASE_CSS}</style></head>
<body data-sid="{escape(session_id)}"><div class="wrap">
<p class="tag">Experimental · HeyHuman</p>
<h1>{escape(message)}</h1>
<iframe id="form" src="/f/{escape(session_id)}/content" sandbox="allow-scripts" title="Question from your agent"></iframe>
<div class="row" id="more"><button class="more" id="again" type="button">{escape(STRINGS["try_again"])}</button>
<button class="more" id="morelike" type="button">{escape(STRINGS["more_like_this"])}</button></div>
<div class="bar" id="bar" hidden>
<p class="note">Your agent will receive exactly this value:</p>
<p class="val" id="val"></p>
<div class="row"><button class="cancel" id="cancel" type="button">Change</button>
<button class="send" id="send" type="button">Send answer</button></div></div>
<p class="note" id="msg" role="status"></p>
<p class="note">The form above was written by an agent. Check the value before you send it.</p>
</div><script nonce="{nonce}">{HOST_JS}</script></body></html>"""


def content_page(agent_html: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{SHIM}</head>
<body>{agent_html}</body></html>"""


def status_page(state: str, nonce: str) -> str:
    text = {
        "answered": "This question has already been answered.",
        "expired": "This question has expired.",
    }.get(state, "This link is not valid.")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HeyHuman</title><style nonce="{nonce}">{BASE_CSS}</style></head>
<body><div class="wrap"><p class="tag">Experimental · HeyHuman</p><h1>{escape(text)}</h1></div></body></html>"""
