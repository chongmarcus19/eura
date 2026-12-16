# Security Audit — Pass: Auth and Tenancy

**Scope:** who can call what, what authenticates them, and whether the resource
returned is scoped to the caller or merely to whatever id they passed in.
**Date:** 2026-09-02 · **Commit:** `a4cecfaf` · **Branch:** `docs-qwen-eval-kickoff`
**Method:** full route enumeration, then handler-body reads, then live verification
against the app under `fastapi.testclient`.

---

## 0. Remediation status

Re-verified against `origin/main` (`e9e8f299`) before any fix was written — all six
findings reproduced there unchanged.

| # | Finding | Status |
|---|---|---|
| F1 | Unauthenticated sidecar WebSocket | **FIXED** — auth required before `accept()`; pinned by `tests/test_clm_identity_resolution.py` |
| F2 | Voice turn attributed to the wrong user (borrow / shared `test-user`) | **FIXED** — voice tickets bind each Hume session to a user_id; borrow + dev fallback deleted; 401 on unresolved; pinned by `tests/test_voice_ticket.py` (10 tests) |
| F3 | EC2 proxy forwards tokens + selfies over plaintext | **DELETED** — `ec2_proxy.py` and `person_detector.py` removed; the middleware, its mount, and the Detectron2 `PersonSegmentor` are gone. The four routes it intercepted still exist independently (color analysis uses `selfie_grader`, not Detectron2) but nothing forwards them off-box. |
| F4 | SSRF via unvalidated redirect in `/mart/image-proxy` | **FIXED** — `allow_redirects=False` |
| F5 | JWTs written to the access log via `?token=` | **PARTIAL** — sidecar now prefers voice ticket over JWT (F2 fix); the `/bridge/items` query-param token still to do |
| F6 | `/health` publishes commit + retrieval flags | **FIXED** — diagnostic block gated behind authentication |

Regression tests for F4 and F6 live in `backend/tests/test_security_auth_tenancy.py` (F3 had no test to keep — the code was deleted);
F1's live next to the identity-resolution tests they belong with. Each of them was
confirmed to FAIL against the unfixed code before being accepted.

---

## 1. Entry point inventory

Every HTTP route, WebSocket handler, and pre-router middleware mounted into
`api/main.py`. `auth` column = what actually authenticates the caller, read from
the handler body, not from the presence of a dependency.

### Middleware (runs BEFORE the router — no auth dependency executes)

| Entry point | file:line | Auth |
|---|---|---|
| ~~`EC2ProxyMiddleware.dispatch`~~ | ~~ec2_proxy.py~~ | **DELETED** — proxy and `PersonSegmentor` removed; see F3. |
| `add_rate_limit_headers` | [main.py:521](../../backend/api/main.py#L521) | n/a |
| `log_requests` | [main.py:535](../../backend/api/main.py#L535) | n/a |
| `CORSMiddleware` | [main.py:511](../../backend/api/main.py#L511) | `allow_credentials=False`, origins from env |

### Unauthenticated routes

| Route | file:line | Guard |
|---|---|---|
| `POST /auth/register` | [auth.py:66](../../backend/api/routes/auth.py#L66) | rate limit |
| `POST /auth/login` | [auth.py:133](../../backend/api/routes/auth.py#L133) | rate limit |
| `POST /auth/refresh` | [auth.py:196](../../backend/api/routes/auth.py#L196) | refresh JWT + DB row |
| `POST /auth/forgot-password` | [auth.py:282](../../backend/api/routes/auth.py#L282) | rate limit 3/min, no enumeration |
| `POST /auth/reset-password` | [auth.py:324](../../backend/api/routes/auth.py#L324) | 32-byte reset token; **no rate limit** |
| `POST /auth/google` | [auth.py:403](../../backend/api/routes/auth.py#L403) | Google id_token, audience-bound |
| `POST /auth/apple` | [auth.py:538](../../backend/api/routes/auth.py#L538) | Apple JWKS + audience |
| `POST /waitlist` | [waitlist.py:50](../../backend/api/routes/waitlist.py#L50) | per-IP rate limit |
| `GET /onboarding/audio/{audio_key}` | [onboarding.py:217](../../backend/api/routes/onboarding.py#L217) | key allowlisted, not path-joined |
| `GET /color-analysis/capture-guidance` | [color_analysis.py:64](../../backend/api/routes/color_analysis.py#L64) | static content |
| `POST /api/visual-qa/ingest` | [visual_qa.py:60](../../backend/api/routes/visual_qa.py#L60) | Twilio HMAC + founder allowlist + flag |
| `POST /chat/completions` (Hume CLM) | [hume.py:1599](../../backend/api/routes/hume.py#L1599) | shared `CLM_API_KEY`, fails closed in prod |
| **`WS /ws/{session_id}` (sidecar)** | [hume.py:1696](../../backend/api/routes/hume.py#L1696) | **NONE — see F1** |
| `GET /health` | [main.py:624](../../backend/api/main.py#L624) | none — see F5 |
| `GET /` | [main.py:696](../../backend/api/main.py#L696) | none |

### Custom-auth route

| Route | file:line | Guard |
|---|---|---|
| `GET /bridge/items/{item_id}/image` | [bridge.py:33](../../backend/api/routes/bridge.py#L33) | hand-rolled: JWT from `?token=` **or** header; then hard-pinned to `MOCK_CLOSET_USER_ID` ([bridge.py:69](../../backend/api/routes/bridge.py#L69)) |

### `Depends(get_current_user)` routes — tenancy verdict

All 46 read `user_id` from the token ([auth.py:170](../../backend/api/auth.py#L170)) and
never from client input. Scoping was confirmed by reading each body.

| Route | file:line | Scoped by |
|---|---|---|
| `GET/PUT /user/profile`, `/stats`, `/style-profile`, `/style-summary`, `/onboarding-status`×2, `DELETE /user/account` | [user.py:43–443](../../backend/api/routes/user.py#L43) | token `user_id` |
| `POST /auth/logout` | [auth.py:262](../../backend/api/routes/auth.py#L262) | token `user_id` |
| `POST /conversation/start`, `GET /history` | [conversation.py:247,328](../../backend/api/routes/conversation.py#L247) | token `user_id` |
| `POST /conversation/{id}/message` | [conversation.py:350](../../backend/api/routes/conversation.py#L350) | **explicit owner check** [:386](../../backend/api/routes/conversation.py#L386) |
| `GET /conversation/{id}` | [conversation.py:642](../../backend/api/routes/conversation.py#L642) | **explicit owner check** [:651](../../backend/api/routes/conversation.py#L651) |
| `DELETE /conversation/{id}` | [conversation.py:658](../../backend/api/routes/conversation.py#L658) | **explicit owner check** [:667](../../backend/api/routes/conversation.py#L667) |
| `GET/POST /style/signals`, `GET /style/profile` | [style_signals.py:37,69,175](../../backend/api/routes/style_signals.py#L37) | token `user_id` |
| `DELETE /style/signals/{signal_id}` | [style_signals.py:151](../../backend/api/routes/style_signals.py#L151) | `delete_signal(user_id, signal_id)` [:164](../../backend/api/routes/style_signals.py#L164) |
| `POST /tracking/mart/events/batch`, `/outfits/generations` | [tracking.py:39,105](../../backend/api/routes/tracking.py#L39) | token `user_id` |
| `PATCH /tracking/outfits/generations/{id}` | [tracking.py:175](../../backend/api/routes/tracking.py#L175) | `WHERE id=%s AND user_id=%s` [:204,:222](../../backend/api/routes/tracking.py#L204) |
| `POST /tracking/outfits/{id}/wear` | [tracking.py:253](../../backend/api/routes/tracking.py#L253) | `WHERE id=%s AND user_id=%s` [:274](../../backend/api/routes/tracking.py#L274) |
| `GET /mart/feed`, `POST /signal,/feedback,/drop,/foreground,/view` | [mart.py:175–839](../../backend/api/routes/mart.py#L175) | token `user_id` |
| `POST/DELETE/GET /mart/bookmarks*` (5) | [mart.py:839–904](../../backend/api/routes/mart.py#L839) | `db.*_mart_bookmark(user_id, …)` |
| `GET /mart/image-proxy` | [mart.py:997](../../backend/api/routes/mart.py#L997) | auth only — **see F4** |
| `GET /onboarding/manifest,/state`, `POST /finalize` | [onboarding.py:208,247,280](../../backend/api/routes/onboarding.py#L208) | token `user_id` |
| `POST /onboarding/turn` | [onboarding.py:311](../../backend/api/routes/onboarding.py#L311) | `store.get_run(run_id, user_id)` [:349](../../backend/api/routes/onboarding.py#L349) |
| `GET/PUT /profile/color-palette`, `/weather-location`, `/weather-location/search` | [profile.py:74–239](../../backend/api/routes/profile.py#L74) | token `user_id` |
| `POST /api/v1/photo-grading/grade` | [photo_grading.py:144](../../backend/api/routes/photo_grading.py#L144) | auth only, stateless |
| `POST /color-analysis/analyze` | [color_analysis.py:74](../../backend/api/routes/color_analysis.py#L74) | token `user_id` + rate limit |
| `GET /voice/hume-token`, `POST /voice/prepare` | [voice.py:40,74](../../backend/api/routes/voice.py#L40) | token `user_id` |
| `POST /bridge/tts` | [bridge.py:113](../../backend/api/routes/bridge.py#L113) | token `user_id` + rate limit |
| `GET /pinterest/status,/boards`, `POST /connect,/onboard,/create-board,/sync`, `DELETE /disconnect` | [pinterest.py:232–598](../../backend/api/routes/pinterest.py#L232) | token `user_id` |
| `GET /pinterest/callback` | [pinterest.py:309](../../backend/api/routes/pinterest.py#L309) | HMAC-signed state ([:129](../../backend/api/routes/pinterest.py#L129)), key = `JWT_SECRET_KEY` |

### Background task entry points reachable from a request

| Entry point | file:line | Identity it runs as |
|---|---|---|
| `spawn_closet_ingest` (WS binary `0x01`/`0x02`) | [hume.py:335,340](../../backend/api/routes/hume.py#L335) → [closet_ingest.py:160](../../backend/controller/closet_ingest.py#L160) | `session.user_id` |
| `spawn_invocation_frame` (WS binary `0x03`) | [hume.py:347](../../backend/api/routes/hume.py#L347) → [closet_ingest.py:185](../../backend/controller/closet_ingest.py#L185) | `session.user_id` |
| `_finalize_session_end` (WS disconnect) | [hume.py:1762](../../backend/api/routes/hume.py#L1762) | `session.user_id` |
| `_finalize_quietly` (onboarding) | [onboarding.py:276](../../backend/api/routes/onboarding.py#L276) | token `user_id` |
| `visual_qa_service.process_inbound_mms` | [visual_qa.py:101](../../backend/api/routes/visual_qa.py#L101) | founder allowlist |

### Trust boundaries

| Boundary | file:line | Notes |
|---|---|---|
| Client → server (HTTP) | all routes above | JWT bearer, HS256 pinned, no `iss`/`aud` |
| Client → server (WS) | [hume.py:1696](../../backend/api/routes/hume.py#L1696) | **unauthenticated** |
| Hume → server (CLM) | [hume.py:1599](../../backend/api/routes/hume.py#L1599) | shared key in `Authorization` **or** body `model` |
| ~~Server → EC2~~ | ~~ec2_proxy.py~~ | **DELETED** — proxy removed; see F3. |
| Server → Hume TTS/EVI | [voice.py:40](../../backend/api/routes/voice.py#L40) | account-scoped token |
| Third party → server | [visual_qa.py:60](../../backend/api/routes/visual_qa.py#L60), [pinterest.py:309](../../backend/api/routes/pinterest.py#L309) | Twilio HMAC; HMAC state |
| Attacker-controlled URL → server | [mart.py:1036](../../backend/api/routes/mart.py#L1036) | fetched server-side |

**Inventory is complete for HTTP + WS + request-triggered background tasks.**
Cron/worker entry points outside the FastAPI app were not enumerated — see §5.

---

## 2. Findings

---

### F1 — The voice sidecar WebSocket requires no authentication, and an anonymous socket inherits the identity already on the session

**Severity: 1 — Critical (cross-user data access)**
[api/routes/hume.py:1696–1727](../../backend/api/routes/hume.py#L1696)

`websocket_endpoint` calls `await websocket.accept()` at line 1698 — before any
credential is examined. The token is optional (`websocket.query_params.get("token")`,
line 1708) and a decode failure is swallowed at lines 1723–1725, which
**"keep whatever identity the session already has."** There is no `else` that
rejects a socket with no token at all.

**Attack path**
1. Attacker learns a live `session_id`. This is Hume's `chat_id`, handed to
   `connectSidecar(chatId)` at [LiveScreen.tsx:390](../../frontend/src/screens/LiveScreen.tsx#L390).
2. Attacker opens `wss://api.eura.style/ws/<session_id>` with **no token and no headers**.
3. `sessions.get_or_create` (line 1699) returns the victim's *existing* `Session`
   object, still carrying `user_id = <victim>`.
4. Line 1700, `session.websocket = websocket`, **overwrites the victim's socket
   with the attacker's**. Every later `session.send(...)` / `send_binary(...)`
   ([hume.py:171,183](../../backend/api/routes/hume.py#L171)) is delivered to the attacker.
5. Attacker sends frames. `handle_inbound` ([hume.py:279](../../backend/api/routes/hume.py#L279))
   and `handle_binary` ([hume.py:322](../../backend/api/routes/hume.py#L322)) act on
   `session.user_id` — the victim. Binary `0x01`/`0x02`/`0x03` reach
   `spawn_closet_ingest(session, payload)`, which reads `session.user_id`
   ([closet_ingest.py:166](../../backend/controller/closet_ingest.py#L166)) and writes the
   attacker's uploaded image into the **victim's** closet.
6. On attacker disconnect, lines 1758–1763 run `sessions.remove()` and
   `_finalize_session_end(<victim>, …)` — the attacker force-ends the victim's
   session and triggers their distillation.

**Blast radius:** the victim's live coaching session. Everything Eura pushes to
that phone — `reference_cards`, shop cards, camera-invoke prompts, outfit payloads,
the `agent_ready`/verdict stream — is redirected to the attacker mid-conversation.
The attacker writes arbitrary images into the victim's `closet_items` under their
`user_id`, and can terminate the victim's session at will. The victim's phone goes
silent (its socket is orphaned) but the session keeps running as them.

**Verification: VERIFIED.** The repo's own test
[tests/test_clm_identity_resolution.py:321](../../backend/tests/test_clm_identity_resolution.py#L321)
asserts the bad-token case as intended behaviour, and passes. I additionally drove
the no-token case against the real router:

```
BEFORE: user_id=victim-user-uuid-1111  websocket_is_victims=True
ATTACKER CONNECTED. first frame from server: {'type': 'agent_ready'}
AFTER:  user_id=victim-user-uuid-1111  websocket_is_victims=False
attacker now owns the socket: True
INFO:api.routes.hume:[victim-chat-id] Mic muted        <- attacker's frame, handled as victim
INFO:api.routes.hume:Session removed: victim-chat-id   <- attacker's disconnect
WARNING:[PIPELINE] stage=session_end | user=victim-user-uuid-1111
```

**Caveat, stated plainly:** this requires the attacker to know the Hume `chat_id`.
It is a Hume-minted UUID, so it is not enumerable from outside. That makes this
*hard to target*, not *defended* — there is no authentication here at all, and any
leak of a chat id (client logs, a crash report, Hume's own surface) converts
directly into session takeover.

**Fix direction:** require a valid JWT before `accept()`; close 1008 if absent or
if `payload.sub != session.user_id` on an already-stamped session.

---

### F2 — An unresolved voice turn is attributed to a *different live user*, or pooled into one shared `test-user` identity that shares a EuraController

**Severity: 1 — Critical (cross-user data access)**
[api/routes/hume.py:1074–1100](../../backend/api/routes/hume.py#L1074), consumed at
[hume.py:1212](../../backend/api/routes/hume.py#L1212)

The shipping app sends no JWT on the CLM URL — confirmed at
[useHumeEVI.ts:504–524](../../frontend/src/hooks/useHumeEVI.ts#L504), which appends only
`access_token`, `config_id`, `lat`/`lon`, `first_session`. So every voice turn's
identity comes from `custom_session_id` matching a live sidecar, or from the two
fallbacks below.

**Path A — the borrow (lines 1083–1090).** If exactly one distinct user has a live
sidecar, an unresolved turn is attributed to them.

1. Attacker registers a normal account (TestFlight, or any account on the deployment).
2. Attacker keeps one sidecar open with their own valid JWT. They are now a member
   of `live_users`.
3. A victim's turn arrives unresolved. Per the code's own comment at line 1075,
   this is *routine*: "Hume mints a fresh chatId on reconnect before the sidecar
   re-registers." During the victim's reconnect their sidecar is momentarily down —
   which is precisely the window where `live_users == {attacker}`.
4. `_resolve_turn_user_id` returns the **attacker's** id with `source="borrow"`.
5. That id is passed to `_acquire_live_controller` ([hume.py:819](../../backend/api/routes/hume.py#L819)),
   which caches on `_controllers[user_id]` (lines 828, 844, 848).

   *Correction, 2026-09-03:* the first draft of this finding named
   `_get_or_create_controller` (hume.py:796). That function is **dead** — PR #706 moved the
   live path onto `_acquire_live_controller` and left the old door defined with zero call
   sites and a docstring still claiming both doors use it (see board #215). The finding is
   unaffected: the surviving door keys `_controllers` by `user_id` exactly as the old one did,
   so two humans resolving to the same id still share one controller and one history.
   The victim's spoken words are processed against the attacker's profile, and
   heard-item extraction plus session distillation — which the docstring at line
   1041 confirms "run on every turn and WRITE under this user_id" — persist the
   victim's utterance under the attacker's account.

**Path B — the shared bucket (lines 1098–1100).** With 2+ distinct live users the
borrow correctly refuses, and falls to `os.getenv("DEV_USER_ID") or "test-user"`.
**There is no production guard on this line.** `_controllers` is keyed by `user_id`
([hume.py:558](../../backend/api/routes/hume.py#L558), [:804](../../backend/api/routes/hume.py#L804)),
so every unresolved turn from every user collapses onto **one shared EuraController
instance** holding one conversation state. User A's transcript is in the context
window when user B's turn is answered.

**Blast radius:** Path A — the victim's private utterances become the attacker's
persisted heard-items and distilled session, readable through the attacker's own
authenticated `/user/style-summary` and `/style/profile`; and the victim receives
coaching computed from the attacker's taste profile. Path B — with several
TestFlight users live, unresolved turns from different humans share one controller
and one conversation history, which is direct cross-user transcript disclosure in
Eura's own replies.

**Verification: VERIFIED** for the resolution logic:

```
[SEC1] CLM turn unresolved (custom_session_id=victim-fresh-chatid-from-hume)
       — borrowing the only live sidecar user attacker-user-uuid-9999
victim turn resolved to: attacker-user-uuid-9999 | source: borrow
CONTAMINATED: True
with 2 live users -> test-user | source: fallback
```

**NOT VERIFIED:** the downstream write itself (I did not execute
`generate_live_response` against a database), and the real-world frequency of the
unresolved window in production. The code path and the identity it carries are
confirmed; the write is asserted by the module's own docstring, not by my test.

**Fix (PR #2, 2026-09-02):**

The voice-ticket mechanism replaces the borrow and dev-fallback paths entirely.

1. **`voice_tickets` table** (migration 068): `ticket VARCHAR(64) PRIMARY KEY`,
   `user_id UUID NOT NULL`, 30-minute TTL via `expires_at`.
2. **Minting** (`services/voice/voice_ticket.py:mint_voice_ticket`): the
   `/voice/hume-token` endpoint mints a ticket alongside the Hume access token.
   Both travel in the same response, so the phone always has one.
3. **Resolution** (`_resolve_turn_user_id_with_source` in `hume.py`): ticket →
   JWT → session match → **401**. The borrow path and `DEV_USER_ID`/`"test-user"`
   fallback are deleted. An unresolved turn is refused, not attributed.
4. **Frontend wiring**: the phone appends `&voice_ticket=` to both the Hume EVI
   WebSocket URL and the sidecar WebSocket URL. Both sockets accept either
   ticket or JWT, so old app versions continue working during rollout.
5. **Tests**: `tests/test_voice_ticket.py` — 10 cases covering mint, resolve,
   expiry, cascade priority, 401 on unresolved, and the borrow-is-gone assertion.

---

### F3 — ~~The EC2 proxy forwards bearer tokens and raw selfies over plain HTTP~~ — RESOLVED by deletion

**Original severity: 2/3 — High** | **Status: DELETED**

The proxy middleware (`ec2_proxy.py`), its mount in `main.py`, and the Detectron2-based
`PersonSegmentor` (`person_detector.py`) have been removed from the codebase. The
middleware forwarded `Authorization` headers and raw selfie bodies to an `EC2_ML_HOST`
whose documented example was `http://203.0.113.10:8000` — plaintext over the public
internet. It intercepted four routes before `include_router`, so `Depends(get_current_user)`
never ran on those requests locally.

The four routes it intercepted (`/color-analysis/analyze`, `/api/v1/photo-grading/grade`,
`/pinterest/onboard`, `/style/signals`) still exist as independent endpoints with their
own auth — color analysis uses `selfie_grader` (not Detectron2), and the photo grading
route gracefully degrades when `PersonSegmentor` is unavailable. Nothing forwards
requests off-box anymore.

`EC2_ML_HOST` was unset in Railway (confirmed with the founders, 2026-09-02) and
`detectron2` was already commented out of `requirements.txt`, so this was dead code.
Deletion eliminates both the exposure and the risk of accidental reactivation.

---

### F4 — `/mart/image-proxy` validates the URL you give it, then follows redirects to one it never validates

**Severity: 4 — Medium**
[api/routes/mart.py:941–971](../../backend/api/routes/mart.py#L941) and [:1036](../../backend/api/routes/mart.py#L1036)

`_is_safe_url` resolves the hostname and rejects private, loopback, link-local and
reserved addresses (lines 962–969). It is called once, on the caller-supplied URL,
at line 1010. The fetch at line 1036 is `http_requests.get(url, timeout=8, stream=True, …)`
— `requests` follows redirects by default and **`_is_safe_url` is never re-applied
to the redirect target.**

**Attack path**
1. Any authenticated user calls `GET /mart/image-proxy?url=https://attacker.tld/a.jpg`.
2. `attacker.tld` passes `_is_safe_url` — it is a real public host.
3. It answers `302 Location: http://169.254.169.254/latest/meta-data/…` or any
   address inside Railway's network.
4. `requests` follows. The response is returned to the caller if its `Content-Type`
   is in `ALLOWED_CONTENT_TYPES` and it is under `MAX_IMAGE_BYTES`; otherwise the
   distinct 400/413/502 codes still leak whether the internal address answered.

The same function is also TOCTOU-vulnerable to DNS rebinding: the address checked at
line 963 and the address connected to at line 1036 are two independent resolutions.

**Blast radius:** internal-service probing from inside Railway's network and
retrieval of any internal endpoint that returns an image content type. Not a direct
route to user data on its own — the constrained response is what holds this at
Medium rather than higher.

**Verification: VERIFIED by code reading** (no `allow_redirects=False` anywhere in
[mart.py](../../backend/api/routes/mart.py), `requests` defaults to `True`). I did **not**
stand up a redirecting host to execute it.

**Fix direction:** `allow_redirects=False` on line 1036 — one line.

---

### F5 — Bearer tokens are written to the application log on every sidecar connection and every bridge image fetch

**Severity: 3 — Medium/High (secrets recoverable)**
[useEuraSidecar.ts:162](../../frontend/src/hooks/useEuraSidecar.ts#L162), [bridge.py:36](../../backend/api/routes/bridge.py#L36)

The sidecar URL is built as `${base}/ws/${sessionId}?token=${jwt}`, and
`/bridge/items/{item_id}/image` accepts `token: str = Query(None)`. Uvicorn's access
log writes the **full path including the query string** in both cases:

- HTTP: `h11_impl.py:486` → `get_path_with_query_string(self.scope)`
- WebSocket accept: `websockets_impl.py:270–273` → `'%s - "WebSocket %s" [accepted]'`, same helper

The container starts uvicorn with no `--no-access-log`
([backend/Dockerfile:32](../../backend/Dockerfile#L32)), so access logging is on by default.

**Attack path:** anyone with read access to the Railway log stream — or to any
destination those logs are shipped to, or a support/contractor account, or a future
log-aggregation integration — greps `?token=` and gets live 30-minute access tokens.
Replay them against any `Depends(get_current_user)` route; `get_current_user` checks
the signature and expiry only ([auth.py:147](../../backend/api/auth.py#L147)), never
revocation, so a logged-out user's token still works until it expires.

**Blast radius:** full account takeover for every user whose session appears in a
retained log window.

**Verification: VERIFIED** by reading the installed uvicorn's formatter (paths
above); the JWT-in-URL construction is verified in both source files. I did not
capture a live Railway log line.

**Fix direction:** move the sidecar token to a `Sec-WebSocket-Protocol` header or a
short-lived single-use ticket, and drop the `?token=` channel on the bridge route.

---

### F6 — `/health` publishes the deployed commit and the retrieval feature-flag map to anyone

**Severity: 5 — Low**
[api/main.py:624–691](../../backend/api/main.py#L624)

Unauthenticated. Returns `commit` (the Railway git SHA), `reasoner_models`
(the exact model identifiers in production), and `retrieval` — eleven internal
feature flags including `catalog_tier2_ungated`, `shop_openweb_primary`,
`mart_storefront_depth`. Secrets are deliberately excluded and the comment says so.

**Blast radius:** an attacker learns exactly which commit is deployed — which, against
a public repo or a leaked one, tells them precisely which bugs are live. No user data.

**Fix direction:** gate the `commit`/`reasoner_models`/`retrieval` blocks behind a
header the load balancer strips, or behind auth; keep `status`/`database` public for
Railway's poller.

---

## 3. Suspected, needs manual check

1. ~~**Is `EC2_ML_HOST` set in Railway?**~~ **RESOLVED** — confirmed unset with the
   founders (2026-09-02), and the proxy code has since been deleted. No longer relevant.

2. **Does anything ship Railway logs off-platform?** Determines F5's real blast radius.
   Railway dashboard → Observability → log drains.

3. **Does `handle_binary`'s closet write actually land for a hijacked session?**
   `CLOSET_INGEST_ENABLED` gates it ([closet_ingest.py:164](../../backend/controller/closet_ingest.py#L164))
   and lives only in Railway. If it is off, F1 step 5 is inert — but steps 3, 4 and 6
   (socket theft, acting as the victim, forced session-end) are not gated by anything.

4. **Apple email linking without `email_verified`.** [auth.py:608–613](../../backend/api/routes/auth.py#L608)
   links an Apple identity to an existing account by email with no verification claim,
   deliberately, with the reasoning written out at [auth.py:471–479](../../backend/api/routes/auth.py#L471).
   The Google side refuses this exact pattern. I could not establish whether Apple's
   "Sign in with Apple at Work" can assert an arbitrary address to a consumer client id.
   Settle it against Apple's current docs before external TestFlight.

5. **`/auth/reset-password` has no rate limit** ([auth.py:324](../../backend/api/routes/auth.py#L324)),
   unlike `/forgot-password`. Tokens are `secrets.token_urlsafe(32)`
   ([api/models.py:1027](../../backend/api/models.py#L1027)), so brute force is infeasible and
   I am **not** promoting this to a finding. Add a limit anyway when convenient.

6. **`/api/v1/photo-grading/grade` has no rate limit and no image size cap**
   ([photo_grading.py:144](../../backend/api/routes/photo_grading.py#L144)) while running
   `PersonSegmentor` on caller-supplied base64. Any one authenticated user can pin CPU.
   Not a tenancy issue; confirm whether `DETECTOR_AVAILABLE` is even true in prod
   (it is False locally — `No module named 'detectron2'`).

---

## 4. Out of scope, noticed anyway

- `get_current_user` never checks that the user still exists or that the token was not
  revoked ([auth.py:147–180](../../backend/api/auth.py#L147)) — `POST /auth/logout` and
  `DELETE /user/account` leave access tokens working for up to 30 minutes.
- `photo_grading`'s `config_overrides` does `setattr(config, key, value)` for any
  existing attribute ([photo_grading.py:180–184](../../backend/api/routes/photo_grading.py#L180)) — bounded, revalidated, but it is client-driven attribute assignment.
- The waitlist rate limit keys on `req.client.host` ([waitlist.py:52](../../backend/api/routes/waitlist.py#L52)),
  which behind Railway's proxy is the proxy — making 10/min a *global* cap one attacker can exhaust.
- `CLM_API_KEY` is accepted in the request body as `model` ([hume.py:124](../../backend/api/routes/hume.py#L124));
  the docstring acknowledges this puts a shared credential into logs.
- Prior audit markers (`SEC-1`, `S5`, `F5`, `F6`) appear throughout, so parts of this
  repo *have* been security-reviewed before, contrary to the brief's assumption.

---

## 5. What this pass did NOT cover

**This is the section to read before trusting any of the above.**

**Files I did not open at all.** `controller/handlers/` (~4,917 lines, 6 mixins) —
this is where a coaching turn actually reads and writes user data, and I traced only
the `user_id` *into* it, never what it does with that id. `services/storage/closet_db.py`
(2,506 lines): I confirmed call sites pass `user_id` but **did not verify a single one
of the DB methods actually filters on it** — `db.get_mart_bookmarks(user_id)`,
`db.remove_mart_bookmark(user_id, product_id)`, `delete_signal(user_id, signal_id)`,
`store.get_run(run_id, user_id)` are all assumed correct from their signatures. If any
of those ignores its `user_id` argument, there is an IDOR under it that this pass would
not have seen. `api/models.py` beyond `create_reset_token`. `services/mart/*`,
`services/fashion/*`, `services/closet/extract.py`, `services/visual_qa_service.py`.
The remaining ~1,500 lines of `hume.py` outside the four functions I read.
`eura_controller.py` and `prompts/` were out of scope by instruction and I did not read them.

**Paths I could not trace.**
- Everything downstream of `_resolve_turn_user_id` — F2's *write* is asserted from the
  module's docstring, not executed.
- Whether S3 object keys are scoped per user. `s3_storage.user_prefix(user_id)` exists
  ([user.py:484](../../backend/api/routes/user.py#L484)) but I never opened `s3_storage`, so
  **"can user A read user B's garment crops from S3" is an open question this pass did
  not answer** — and given the stakes, it should be the next pass.
- Whether S3 crop URLs are presigned, time-boxed, or public. `bridge.py` 302-redirects
  to a raw `s3_url` ([bridge.py:81](../../backend/api/routes/bridge.py#L81)) without any
  signing step visible, which is a thread worth pulling.
- The Railway edge: whether anything sits in front of the app, what it strips, and
  whether `/ws/` is even exposed. I assumed direct exposure.
- Whether the deployed commit matches this working tree — the branch has ~300 untracked
  files and one modified file.

**Vulnerability classes this pass structurally cannot find.**
Anything requiring a live production environment: real Railway env-var values (which
gates F3 entirely and F1 step 5 partially), actual TLS termination, real log retention.
Anything requiring a database: I ran no query, so SQL-level tenancy — row-level
security, whether a `user_id` column is even `NOT NULL`, whether `test-user` collides
with a real row — is untested. Race conditions and TOCTOU beyond the one I noticed in
F4. Anything in the iOS binary: I read frontend *source*, not the shipped bundle, so
secrets baked in at build time (`HUME_CONFIG_ID`, `API_BASE_URL`, anything in
`app.config.js` or EAS secrets) were not examined — **that is severity-3 territory in
your ranking and this pass did not touch it.** Denial of service and cost-amplification
were noted only incidentally. Dependency vulnerabilities: not scanned.

**Confidence.** F1 and F2 I executed against the real router and stand behind. F5 I
verified by reading the installed uvicorn source. F4 is a code-reading conclusion about
a well-known library default. F3 is real code whose trigger condition I could not check.
F6 is trivially confirmable. Nothing else in this document should be read as a claim
that the code beneath it is clean — only that this pass did not look.
