<!-- File UUID: 2e8f4a16-7c93-4b50-a1d7-6f0c9e3b8d42 -->
# Security notes (experimental)

**Experimental code. Do not use in production.**

## What this version fixes, compared with the prototype

| Prototype problem | This version |
|---|---|
| 8-hex session ID was the only credential | 128-bit session ID, plus a 256-bit one-time answer token that travels in the URL fragment and is stored only as a SHA-256 hash |
| Anyone could create a form (`/setup` was public) | Creating questions and reading answers need SigV4 (Function URL with `AWS_IAM` auth) and the stack's managed policy |
| Answer links could be reused | A conditional DynamoDB write accepts one answer per session, only while pending and unexpired |
| Agent HTML ran with full page rights | It is served from its own path with a `sandbox` CSP and `connect-src 'none'`, framed with `sandbox="allow-scripts"`, so it cannot read the token, call the network or answer by itself |
| A form could label a button "Cancel" and send `approved` | The host page shows the exact value in its own confirm bar before anything is sent |
| Listener race: an answer sent before `--wait` subscribed was lost | Answers are stored; the CLI polls stored status as well as listening on MQTT |
| A crashed agent or lost record lost the run | Event-sourced state: records rebuild from their stream; `resume --run` reattaches the agent |
| 180-day form records | Links expire in 10 minutes by default (max 1 hour); records are deleted a day later |
| Wildcard CORS, broad IAM | No CORS; per-action IAM on one table and one topic prefix |

## Known gaps

1. Anyone who holds the link (session ID plus token) can answer. There is no human identity yet; that is the auth-broker work.
2. Any principal with the agent policy can read every session's answers and subscribe to every topic under the prefix.
3. The public Function URL has no WAF or rate limit beyond Lambda's account concurrency. A budget alert is created only when you pass `EMAIL=`.
4. An agent can still write a misleading question. The confirm bar shows the value, not its meaning.
5. Not load-tested, not pen-tested, no failure injection.

## Local mode (`serve --local`, Docker Compose)

1. Links are plain HTTP unless you put the server behind Tailscale or a tunnel that adds TLS. On a shared network, someone sniffing traffic could read the token.
2. Agent routes trust any loopback caller. In Docker the agent is not on loopback, so Compose requires `HEYHUMAN_AGENT_KEY`.
3. Mosquitto allows anonymous clients; Compose publishes it on 127.0.0.1 only.

## Event log

1. `SessionCreated` holds the form HTML and the token hash, the same data as the session record, for 7 days.
2. Run streams hold whatever the agent writes (8 KB per event). Any principal with the agent policy can read every run.

## Bidirectional channel (spike, `feat/bidirectional-channel`)

The page streams events to the agent while the human works, and the agent pushes JS or HTML back
into the form. New attack surface and what limits it:

| Surface | Risk | Mitigation |
|---|---|---|
| `POST /f/{id}/events` (public) | Anyone could inject fake page events, or flood the stream | Needs the **events token**: a second 256-bit token minted with the answer token, in the same URL fragment, stored only as a hash. It cannot answer (different hash) and does not consume the answer token. Events are validated: known keys, primitives only, 1 KB each; `action` only `regenerate` / `more_like_this` with `source: host`. A session stream stops at 2,000 events (429). The host page also drops events past 10 per second. |
| Keystrokes leave the device as they are typed | Text the human types and deletes still reaches the agent and the event log (7 days) | Inputs of `type=password` are never captured. Input events are debounced (250 ms). **Do not put secrets in forms**, as before. The host labels events `source: form` or `source: host`, but this is a label, not proof: both come from the same page. |
| `POST /f/{id}/down-token` | Minting credentials for a session | Needs the events token and an open session. The credential is random (256-bit), stored as a hash, lives at most 15 minutes and never past the session. Minting a new one replaces the old one. Recorded as `DownCredentialIssued` (hash only). |
| Down credential (`GET /f/{id}/down`, IoT custom authorizer) | Reading or writing other sessions' traffic | Read-only and session-bound. Over HTTP it reads only this session's `PayloadPushed` events. In IoT Core the authorizer returns a policy for exactly `iot:Connect` on `client/{prefix}-down-{id}-*`, and `iot:Subscribe` / `iot:Receive` on `{prefix}/{id}/down`. There is no `iot:Publish` and no wildcard; the session ID is checked against a strict pattern before it goes into an ARN. It cannot answer, post events or mint. Once the session is answered or expired, the authorizer denies new connections. |
| IoT authorizer with token signing disabled | Anyone can make IoT Core invoke the authorizer Lambda (cost, noise) | The check is a hash compare against one `GetItem`, and the role can only `dynamodb:GetItem` on the sessions table. Set `-c authorizerConcurrency=N` to cap it with reserved concurrency (not the default: new accounts may not have spare concurrency). Signing would only pre-filter junk; see open items. |
| Existing MQTT connections after the session closes | An open connection keeps receiving for a while | IoT Core re-runs the authorizer every 5 minutes (`refreshAfterInSeconds`) and disconnects at the credential's end, so the window is at most about 5 minutes. Payloads after the answer are refused anyway (`POST /sessions/{id}/down` returns 410). |
| `POST /sessions/{id}/down` (agent, SigV4) | Arbitrary code into the human's page | Agent JS runs **only inside the sandboxed iframe** (`sandbox="allow-scripts"`, no `allow-same-origin`, CSP `connect-src 'none'`, no `unsafe-eval`). The host page passes payloads by `postMessage` and never evaluates them. Injected JS can redraw the form, but it cannot read the tokens, reach the network (tested in Chrome) or answer without the host's confirm bar. Kind `js` or `html` only, 32 KB at most. Every payload is recorded in full in the session stream (`PayloadPushed`, with sha256) before it is published. |
| Host page connects to IoT Core | Wider host CSP | `connect-src` adds only `wss://<this account's IoT endpoint>`, and only when the stack has the authorizer. |
| `GET /sessions/{id}/events` (agent) | Reading the stream | Same trust as before: any principal with the agent policy (known gap 2). Stored hashes are removed from the response. |

Still open for the channel:

1. Not run against real IoT Core. The authorizer event shape (MQTT username with the `?x-amz-customauthorizer-name=` suffix, base64 password) and the browser's MQTT-over-WebSocket connect follow the AWS docs. They are tested with a fake event and a fake WebSocket only.
2. Agent JS inside the sandbox can still navigate its own frame to another URL (CSP has no `navigate-to`), which could leak what the form shows. This is the same as for agent HTML today. The confirm bar, the tokens and the host page are not affected.
3. The worker passes page events (including typed text) to a generator such as `claude -p`. Treat that text as untrusted input to the model.

