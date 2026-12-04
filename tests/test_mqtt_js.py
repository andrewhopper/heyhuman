"""Byte-level check of the host page's minimal MQTT 3.1.1 client, run in Node with a fake WebSocket.

Checks the CONNECT packet (custom-authorizer username, credential as password), SUBSCRIBE to the
session's down topic at QoS 1, PUBACK for a QoS 1 PUBLISH split across two frames, and delivery.
Not a substitute for a run against IoT Core (see SECURITY.md, open items).
"""
# File UUID: 7c3d0e58-5d33-4a91-b6f2-8e1a5c9d4b06
import json
import shutil
import subprocess

import pytest

import page

NODE = shutil.which("node")

HARNESS = r"""
const sent = []; let sock;
class WebSocket { constructor(url, proto) { this.url = url; this.proto = proto; sock = this; setTimeout(() => this.onopen(), 0); }
  send(b) { sent.push(Array.from(b)); } close() {} }
const delivered = []; function deliver(p) { delivered.push(p); }
function pollOnce() {} const setInterval = () => 0, clearInterval = () => 0;
let open = true;
__FN__
const cred = { endpoint: 'abc-ats.iot.us-east-1.amazonaws.com', authorizer: 'heyhuman-down', client_id: 'heyhuman-down-S-1',
               username: 'S', token: 'TOKEN', topic: 'heyhuman/S/down' };
mqttDown(cred, () => {});
const frame = (arr) => sock.onmessage({ data: new Uint8Array(arr).buffer });
setTimeout(() => {
  frame([0x20, 2, 0, 0]);                                        // CONNACK accepted
  const topic = Array.from(new TextEncoder().encode('heyhuman/S/down'));
  const payload = Array.from(new TextEncoder().encode(JSON.stringify({ seq: 5, kind: 'js', body: 'x()' })));
  const body = [0, topic.length, ...topic, 0, 7, ...payload];
  const pkt = [0x32, body.length, ...body];                     // PUBLISH QoS 1, packet id 7
  frame(pkt.slice(0, 10)); frame(pkt.slice(10));                // split across frames
  console.log(JSON.stringify({ url: sock.url, proto: sock.proto, sent, delivered }));
}, 5);
"""


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_mqtt_client_bytes(tmp_path):
    js = page.HOST_JS
    start = js.index("function mqttDown(")
    end = js.index("async function pollOnce(")
    script = tmp_path / "h.js"
    script.write_text(HARNESS.replace("__FN__", js[start:end]))
    out = json.loads(subprocess.run([NODE, str(script)], capture_output=True, text=True, check=True).stdout)
    assert out["url"] == "wss://abc-ats.iot.us-east-1.amazonaws.com/mqtt?x-amz-customauthorizer-name=heyhuman-down"
    assert out["proto"] == ["mqtt"]
    connect, subscribe, puback = out["sent"]
    raw = bytes(connect)
    assert connect[0] == 0x10 and raw[2:8] == b"\x00\x04MQTT" and raw[8] == 4 and raw[9] == 0xC2
    assert b"heyhuman-down-S-1" in raw and b"S?x-amz-customauthorizer-name=heyhuman-down" in raw and raw.endswith(b"\x00\x05TOKEN")
    assert subscribe[0] == 0x82 and bytes(subscribe).endswith(b"\x00\x0fheyhuman/S/down\x01")
    assert puback == [0x40, 2, 0, 7]
    assert out["delivered"] == [{"seq": 5, "kind": "js", "body": "x()"}]
