# Security Audit — Pass 3: Secrets and Client Exposure

**Scope:** where credentials live, where they travel, and what of them ends up
somewhere a person other than the server can read — git history, `.env` handling,
the Expo bundle and iOS build inputs, vendor-key placement, S3 credentials, and
whether garment-crop URLs are presigned or guessable.
**Date:** 2026-09-03 · **Commit:** `9bee3cc1` · **Branch:** `chore/coach-loop-teardown`
**Read-only. Nothing was changed.** Two findings were confirmed by executing the
repo's own code against synthetic inputs; no production system was touched.

---

## 0. Remediation status

Remediated on branch `security/audit-secrets` (2026-09-04), off `origin/main`
`3de34d3c`. All five findings were re-verified as reproducing on that commit before
anything was written.

| # | Finding | Severity | Status |
|---|---|---|---|
| **K1** | `backend/.dockerignore` does not exclude `.env`, and it is the one that governs the production build context | 3 — Medium/High (conditional on deploy method) | **FIXED** — `.env`, `.env.*`, `.git/`, `.gitignore`, `.DS_Store` added, with `!.env.example` kept. Comment records why this file and not the root one governs. |
| **K2** | `voice_ticket=` is a live 30-minute bearer credential in a URL, and the redaction filter that scrubs the JWT beside it does not match it | 3 — Medium/High | **FIXED** — pattern added to `_PATTERNS`. Pinned by 6 tests in `tests/test_log_redaction_credentials.py`; verified failing against the pre-fix module. |
| **K3** | The log-redaction filter rewrites the log *message* but not the exception traceback, and Sentry captures the exception object independently of it | 4 — Medium | **FIXED** — `RedactingFormatter` wraps (not replaces) every handler's formatter so the traceback is covered; `before_send` scrubs Sentry events, which no formatter ever sees. Pinned by 10 tests; verified failing pre-fix. |
| **K4** | The voice ticket is handed to Hume as a query parameter, so a third party's request logs hold a credential that authenticates to `api.eura.style` | 4 — Medium | **OPEN — no code fix exists.** Hume requires the query parameter to forward it to the CLM. Needs the vendor question in §5, or a shorter `TICKET_TTL_MINUTES`. |
| **K5** | `/voice/hume-token` hands every authenticated user an account-scoped Hume token | 5 — Low (cost, not data) | **MITIGATED, NOT CLOSED.** Per-user limits added (20/min cached, 5/min `force_refresh`). This caps mint churn and hammering; it does **not** stop a user obtaining the account-scoped token, because one call is enough. Root fix needs the Hume scope answer in §5.3. |

**The headline of this pass is a negative, and it is the good kind.** No credential
has ever been committed to this repository. That is not an assumption — see §3.

**What remediation did not change.** K4 has no fix available to us and K5's exposure
is only mitigated, not closed — both are stated as such above rather than marked done.
The six §5 items are console and vendor work that no commit can discharge; three of
them (§5.2, §5.3, §5.4) still decide how severe K1, K3 and K5 actually are. Two
pre-existing test failures in `tests/test_hume_access_token.py` were fixed in passing
because they gated coverage of the route K5 touches — noted here so the diff's
test-only changes are not read as scope creep.

---

**Relationship to the prior passes.** `AUDIT_auth_and_tenancy.md` (F1–F6) and
`AUDIT_harness_llm_lifecycle.md` (H1–H6, S1–S4) are not re-audited here. Three
places overlap and each says what is *additionally* true:

- **F5** covered bearer tokens reaching the access log via `?token=`. **K2 is the
  same log line and a different credential** — the one F2's fix introduced, which
  the F5 containment does not match.
- **H3** covered utterance content in logs. **K3 is the same filter and a different
  gap** — `record.exc_info`, which the filter never touches.
- **S1** (pass 2) closed the S3 bucket-policy question as an inert path. §4 confirms
  the key-construction half from this side and adds what happens *if* S3 is ever
  turned on.

Prior conclusions I re-verified rather than re-derived: pass 2's "no secrets in the
app binary" was a source grep. §3 and §4 extend it to full git history, the iOS
build inputs, and the EAS configuration.

---

## 1. Entry point inventory — where a secret can leave

This pass's inventory is not routes; it is **egress surfaces for credential
material**. Each row is the question "can a secret get out this way", answered.

### 1a. Secrets the backend holds

Every secret-shaped environment variable read by first-party backend code
(`api/ services/ utils/ controller/ methods/ prompts/ scripts/ *_mcp/`), with the
vendor-side transport that determines whether it can appear in a URL or a log.

| Secret | Read at | Transport to vendor | Can appear in a URL? |
|---|---|---|---|
| `OPENAI_API_KEY` | [main.py:89](../../backend/api/main.py#L89), [model_router.py:42](../../backend/services/llm/model_router.py#L42) | SDK, `Authorization` header | No |
| `ANTHROPIC_API_KEY` | `services/llm/`, `services/reasoner/` | SDK, header | No |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | `services/research/`, visualization | SDK, `x-goog-api-key` header | No |
| `MISTRAL_API_KEY` | `services/llm/` | SDK, header | No |
| **`SERPAPI_KEY`** | [search_service.py:128](../../backend/services/mart/search_service.py#L128), [reverse_search.py:96](../../backend/methods/reverse_search.py#L96) | **`api_key` query parameter** | **Yes — see K3** |
| `TAVILY_API_KEY` | [tavily_search.py:80](../../backend/services/fashion/tavily_search.py#L80) | `TavilyClient` SDK, body/header | No |
| `HUME_API_KEY` + `HUME_SECRET_KEY` | [access_token.py:38,68](../../backend/services/hume/access_token.py#L38) | HTTP Basic on the OAuth2-CC mint | No |
| `CLM_API_KEY` | [hume.py:64](../../backend/api/routes/hume.py#L64) | inbound; accepted in header **or** body `model` | prior H2 |
| `JWT_SECRET_KEY` | [auth.py:28](../../backend/api/auth.py#L28) | never leaves | No |
| `DATABASE_URL` / `DB_PASSWORD` | [config.py:19,40](../../backend/utils/config.py#L19) | psycopg2 | No |
| `PINTEREST_APP_SECRET`, `PINTEREST_ACCESS_TOKEN` | [config.py:52,61](../../backend/utils/config.py#L52) | OAuth body / header | No |
| `APPLE_SIGN_IN_PRIVATE_KEY`, `APPLE_SIGN_IN_KEY_ID` | `services/apple/signin.py` | signs a client secret | No |
| `TWILIO_AUTH_TOKEN` | `services/visual_qa_service.py` | inbound HMAC verify | No |
| `SENDGRID_API_KEY`, `TOMORROW_IO_API_KEY`, `SHOPIFY_CATALOG_CLIENT_SECRET`, `GOOGLE_OAUTH_CLIENT_SECRET`/`_REFRESH_TOKEN`, `GOOGLE_SA_CREDENTIALS`, `AWS_SECRET_ACCESS_KEY`, `SENTRY_DSN` | various | header / SDK | No |

All 24 are `os.getenv(...)` with an empty-string default. **There is not one
hardcoded credential fallback in first-party code** — the only `getenv` calls with
a non-empty default are three integers ([auth.py:43-44](../../backend/api/auth.py#L43),
[scoring.py:128](../../backend/methods/generation/scoring.py#L128)).

### 1b. Credential egress surfaces

| # | Surface | Crossing point | What can cross | Contained? |
|---|---|---|---|---|
| E1 | git history | 3,705 commits / 24,488 blobs | any committed secret | **Yes — none found, §3** |
| E2 | Expo JS bundle | `EXPO_PUBLIC_*` inlined at build | 6 names, §4 | **Yes — none is a credential** |
| E3 | iOS build inputs | `GoogleService-Info.plist`, `eas.json`, `app.config.js` | client ids | **Yes — public identifiers only** |
| E4 | Docker image layer | [Dockerfile:29](../../backend/Dockerfile#L29) `COPY . .` | `backend/.env` | **No — K1** |
| E5 | uvicorn access log | URL query strings | `?token=`, `?voice_ticket=` | **Partial — K2** |
| E6 | application log tracebacks | `exc_info=True` × 130 sites | any exception carrying a URL | **No — K3** |
| E7 | Sentry | `sentry_sdk` 2.64.0 | log records + exception objects | **Partial — K3** |
| E8 | Hume (third party) | EVI WS URL query | our `voice_ticket` | **No — K4** |
| E9 | HTTP response body | [main.py:594](../../backend/api/main.py#L594) | exception text | **Yes — generic string, §4** |
| E10 | S3 object URL | [s3_storage.py:64](../../backend/services/storage/s3_storage.py#L64) | durable unsigned URL | **inert today, §4** |
| E11 | device storage | `expo-secure-store` | access + refresh JWT | **Yes — iOS Keychain, §4** |
| E12 | CI | `.github/workflows/` | `secrets.DATABASE_URL` | see §5.4 |

**Inventory is complete for credential egress.** What it does not cover: the
Railway and AWS consoles, EAS-stored environment values, and the Hume dashboard —
none of which is readable from this repository. Those are §5.

---

## 2. Findings

---

### K1 — The two `.dockerignore` files disagree about `.env`, and the one that governs the production build is the permissive one

**Severity: 3 — Medium/High, conditional on how the image is built**
[backend/.dockerignore](../../backend/.dockerignore) vs [.dockerignore](../../.dockerignore) · [backend/Dockerfile:29](../../backend/Dockerfile#L29)

The repository root's `.dockerignore` excludes `.env`, `.env.local`, `.env.*.local`,
`.git/` and `docs/`. `backend/.dockerignore` — 60 lines, recently extended for
audit H5 to exclude the MCP servers, `tests/`, `evals/` and `probes/` — **excludes
none of them.** It has no `.env` line at all.

The one that applies is `backend/.dockerignore`. Evidence: all three Railway
service definitions live in `backend/` and name the Dockerfile without a directory
prefix —

```json
// backend/railway.cron.json, railway.mart-cron.json, railway.cleanup-cron.json
"build": { "builder": "DOCKERFILE", "dockerfilePath": "Dockerfile" }
```

— which resolves only if Railway's root directory is `backend/`. Docker reads the
`.dockerignore` at the **build context root**, so `backend/.dockerignore` is the
filter and the root one is never consulted. `backend/Dockerfile:29` is `COPY . .`.

**What is in the context.** `backend/.env` exists on disk right now and is not
matched by any line in `backend/.dockerignore`:

```
$ git ls-files --others --ignored --exclude-standard --directory backend/
backend/.DS_Store
backend/.env          <-- 36 assignments
backend/.ruff_cache/
```

It carries `DATABASE_URL` (91 chars), `JWT_SECRET_KEY` (45), `OPENAI_API_KEY` (167),
`ANTHROPIC_API_KEY` (108), `SERPAPI_KEY` (64), `TAVILY_API_KEY` (58),
`HUME_API_KEY` (48), `SENDGRID_API_KEY` (69), `PINTEREST_APP_SECRET` (40),
`PINTEREST_ACCESS_TOKEN` (101), `GOOGLE_OAUTH_CLIENT_SECRET` (35),
`GOOGLE_OAUTH_REFRESH_TOKEN` (103), `GEMINI_API_KEY`, `MISTRAL_API_KEY`,
`FIREWORKS_API_KEY`, `TOMORROW_IO_API_KEY`, `DB_PASSWORD`, `MIRA_API_KEY`.
Essentially the whole credential set, plus the production database URL.

**Attack path — and the honest condition on it.**
1. **A Railway build sourced from GitHub is safe.** `backend/.env` is gitignored
   ([.gitignore:306](../../.gitignore#L306)) and untracked, so a git checkout has no
   `.env` to copy. This is the same reasoning pass 2 used for H5, and it holds.
2. **A build sourced from a laptop is not.** `railway up` uploads the local
   directory as the build context and applies `.dockerignore` — **not**
   `.gitignore`. So does a local `docker build`, which the repo's archived setup docs
   instructed at the time. Either one bakes
   `/app/.env` into an image layer that persists in Railway's registry and in the
   local Docker cache, readable by anything that can pull or `docker history` it,
   and by anyone who reaches a shell inside a running container.

**Blast radius.** Every vendor credential plus direct production database access,
frozen into an immutable image layer. Deleting the file in a later layer would not
remove it; only rebuilding without it does.

**Verification: VERIFIED by reading** both ignore files, the Dockerfile, and all
three `railway.*.json` build blocks, and by listing the ignored-but-present files in
the context. **NOT VERIFIED:** which build method Railway is actually configured for
— that setting lives in the Railway dashboard, not the repo (§5.3). I did not build
the image. This is why the severity is stated as conditional: the mechanism is
certain, the trigger is not.

**Fix direction.** Add `.env`, `.env.*`, `.git/` and `*.DS_Store` to
`backend/.dockerignore`. One-line-per-entry, no behaviour change. The deeper point
is that two `.dockerignore` files with different opinions is the defect — the root
one reads as protection that is not in force.

---

### K2 — `voice_ticket=` is a live 30-minute credential in a URL, and the filter that redacts the JWT next to it on the same log line does not match it

**Severity: 3 — Medium/High (session credential recoverable from logs)**
[api/log_redaction.py:28-34](../../backend/api/log_redaction.py#L28) · [useEuraSidecar.ts:165](../../frontend/src/hooks/useEuraSidecar.ts#L165) · [hume.py:1824,1915](../../backend/api/routes/hume.py#L1824)

F2's fix introduced voice tickets: opaque 32-byte tokens, DB-backed, that
authoritatively bind a Hume voice turn to a `user_id`. The phone appends one to
**both** sockets:

```ts
// useEuraSidecar.ts:165-166 — note the ORDER
if (ticket) params.push(`voice_ticket=${encodeURIComponent(ticket)}`);
if (token)  params.push(`token=${encodeURIComponent(token)}`);
```

`log_redaction.py` was written for F5 and has five patterns: `token=`, `clm_key=`,
`api_key=`, `access_token=`, and `Authorization: Bearer`. **None matches
`voice_ticket=`** — the substring inside it is `ticket=`, not `token=`, and the
`\b` boundary on the `token=` pattern does not help. So on every sidecar connect
uvicorn writes an access line in which the JWT is redacted and the voice ticket,
sitting immediately before it, is not.

**Verification: VERIFIED by execution** against the repo's own `redact()`:

```
LEAK  INFO: … - "WebSocket /ws/2b59fcd9?voice_ticket=VT_abcdef0123…6789&token=<redacted>" [accepted]
LEAK  INFO: … - "WebSocket /ws/2b59fcd9?voice_ticket=VT_abcdef0123…6789" [accepted]
LEAK  INFO: … - "POST /chat/completions?voice_ticket=VT_abcdef0123456789 HTTP/1.1" 200
```

The JWT on line 1 is redacted; the ticket beside it is not. Uvicorn's access
logging is on by default in the container ([Dockerfile:32](../../backend/Dockerfile#L32),
no `--no-access-log`), and the app additionally writes to a 250 MB
`RotatingFileHandler` on the container filesystem ([main.py:44](../../backend/api/main.py#L44)).

**What a stolen ticket does.** It is a bearer credential, not a hint:
- `resolve_voice_ticket` ([voice_ticket.py:63](../../backend/services/voice/voice_ticket.py#L63))
  is a single `SELECT user_id … WHERE ticket = %s AND expires_at > NOW()`.
- It is the **preferred** identity on the sidecar WebSocket
  ([hume.py:1915](../../backend/api/routes/hume.py#L1915)) and the **first** branch of the
  CLM turn resolver ([hume.py:1162](../../backend/api/routes/hume.py#L1162)), ahead of the JWT.
- Its own docstring records the two properties that matter here: *"Reusable until
  expiry, not single-use"* and *"30-min TTL"*
  ([voice_ticket.py:21-23](../../backend/services/voice/voice_ticket.py#L21)). There is no
  revocation path and no binding to a device, IP, or chat id.

So an attacker holding a logged ticket connects to the sidecar as the victim — which
is the F1 attack, re-opened through a credential F1's fix accepts — and has voice
turns processed and persisted under the victim's account. Ticket theft is *lower*
effort than the JWT theft F5 described, because the ticket is the value the
containment does not cover.

**Blast radius.** Anyone with read access to the Railway log stream, to any sink
those logs are shipped to, or to a container filesystem snapshot, greps
`voice_ticket=` and gets 30-minute session credentials for every voice user in the
retention window. Bounded by the TTL, unbounded within it.

**NOT VERIFIED:** I did not capture a live Railway log line, and I did not replay a
ticket against the running service. The construction, the logging, and the
redaction miss are each confirmed in code; the end-to-end replay is inference from
`resolve_voice_ticket`'s single query.

**Fix direction.** Add `(?i)\b(voice_ticket=)[^&\s"'#?]+` to `_PATTERNS` — that is
the containment and it is one line. The cure is the same one `log_redaction.py`
already names in its own docstring: stop putting credentials in URLs. Note the
ticket cannot simply move to a header on the Hume leg (K4).

---

### K3 — The redaction filter rewrites the log message and not the traceback, and Sentry captures the exception object independently of it

**Severity: 4 — Medium (mechanism verified; no live instance demonstrated)**
[api/log_redaction.py:47-58](../../backend/api/log_redaction.py#L47) · [api/main.py:597](../../backend/api/main.py#L597)

`RedactSecretsFilter.filter` operates on `record.getMessage()` and writes back
`record.msg`/`record.args`. It never touches `record.exc_info`. The traceback is
rendered later, by the `Formatter` at handler-emit time, from the untouched
`exc_info` — and the last line of a formatted traceback is the exception's `str()`.

For most vendors this is harmless: OpenAI, Anthropic, Gemini, Tavily, Hume and
Pinterest all carry their credential in a header or SDK body, so no exception
string contains it. **`SERPAPI_KEY` is the exception** — SerpAPI takes
`api_key` as a query parameter ([search_service.py:129](../../backend/services/mart/search_service.py#L129),
[:254](../../backend/services/mart/search_service.py#L254),
[reverse_search.py:215,466](../../backend/methods/reverse_search.py#L215)) — and
`requests`' `HTTPError` from `raise_for_status()` embeds the full request URL in
its message.

**Verification: VERIFIED by execution** against the repo's own `install()` and
filter, with the handler wiring `main.py` uses:

```
OK    ERROR shop_search_empty reason=request_error error=HTTPError: 429 … api_key=<redacted>&num=10
OK    ERROR Unhandled exception: 429 … api_key=<redacted>&num=10
LEAK  requests.exceptions.HTTPError: 429 Client Error: … api_key=SERPAPIKEY_0123…6789&num=10
```

The message is redacted in both cases. The traceback line the third case emitted
via `exc_info=True` is not.

**The Sentry half.** `sentry_sdk` 2.64.0 monkeypatches `logging.Logger.callHandlers`
(integrations/logging.py:157-192).
The patch calls `old_callhandlers(self, record)` first and does its own work in the
`finally`, so by the time Sentry reads the record our filter has already mutated
`record.msg` in place — **log messages reach Sentry redacted, which is a genuine
verified negative worth stating.** But Sentry builds its event from `record.exc_info`
via `event_from_exception`, which serialises the exception's own `str()` — a field
the filter has never seen. Separately, Starlette's `ServerErrorMiddleware` re-raises
after `@app.exception_handler(Exception)` runs, so an unhandled exception also
reaches Sentry's ASGI integration directly, with no logging record involved at all.

**Blast radius, stated conservatively.** A full SerpAPI key in `backend.log`, in the
Railway log stream, and — if `SENTRY_DSN` is set on the backend (§5.2) — in a
third-party error-tracking service, from a single SerpAPI 4xx/5xx. **I could not
demonstrate a live instance:** all five current SerpAPI call sites catch
`RequestException`/`Exception` and log message-only, so today the redacted path is
the one that runs. What is exposed is the *containment*, not a confirmed leak — and
`api/main.py:597` is a catch-all `exc_info=True` over every route, so the margin
between "no instance" and "an instance" is one uncaught call.

**Fix direction.** Redact at the formatter, not the filter — a `Formatter` subclass
that runs `redact()` over the fully formatted record covers message and traceback in
one place. For Sentry, add a `before_send` that runs the same `redact()` over
exception values. Neither changes what is logged, only what the logged text says.

---

### K4 — Our voice ticket is handed to Hume in a URL, so a third party's request logs hold a credential that authenticates to `api.eura.style`

**Severity: 4 — Medium (credential held by a vendor)**
[useHumeEVI.ts:702-709](../../frontend/src/hooks/useHumeEVI.ts#L702)

```ts
let wsUrl = `${HUME_EVI_WS_URL}?access_token=${accessToken}&config_id=${HUME_CONFIG_ID}…`;
…
wsUrl += `&voice_ticket=${encodeURIComponent(voiceTicket)}`;
```

This is deliberate and documented — Hume forwards the query parameter to the CLM,
which is the whole mechanism by which F2's fix identifies the speaker
([voice_ticket.py:11-16](../../backend/services/voice/voice_ticket.py#L11)). The
consequence is that a credential which authenticates against **our** API is
transmitted to, and processed by, **Hume's** infrastructure as a URL parameter, on
every voice connect and every reconnect.

Hume therefore holds — in whatever request logging they do, for whatever retention
they apply — a value that grants 30 minutes of authenticated voice-session access to
one of our users' accounts. We have no visibility into that store and no way to
revoke a ticket once it is in it.

**Blast radius.** Every voice user, continuously. Not exploitable by an outsider,
but it places a live credential inside a vendor boundary we do not control, and it
compounds pass 2's H4 (Hume already holds the conversation records).

**Verification: VERIFIED by code reading** on both ends — the client appends it, and
[hume.py:1824](../../backend/api/routes/hume.py#L1824) reads `voice_ticket` off the CLM
request's query params, which is only possible if Hume forwarded it. **NOT VERIFIED:**
Hume's actual request-log retention, and whether their CLM forwarding would accept
a header instead. That determines whether there is a fix or only a disclosure.

**Fix direction.** Ask Hume whether the CLM call can carry a custom header or a
`custom_session_id`-style field instead of a query parameter. If not, this is a
DPA/privacy-policy disclosure item rather than a code change — and shortening the
ticket TTL is the only lever we hold unilaterally.

---

### K5 — Every authenticated user is handed an account-scoped Hume token

**Severity: 5 — Low (cost, not user data)**
[api/routes/voice.py:44-80](../../backend/api/routes/voice.py#L44) · [services/hume/access_token.py:30-36](../../backend/services/hume/access_token.py#L30)

`GET /voice/hume-token` is correctly authenticated, and the S5 fix it implements —
minting a 30-minute OAuth2 client-credentials token server-side instead of shipping
`HUME_API_KEY` in the bundle — is a real improvement that this pass confirms worked
(§4). The residual is that the token it hands out is **account-scoped, not
user-scoped**, and the module says so plainly: *"The token is account-scoped, not
user-scoped, so one cached token serves every caller."*

So any registered user can take the token out of the app and use it directly against
`api.hume.ai` — other EVI configs, Octave TTS — on our account, for 30 minutes,
renewable by calling the endpoint again. Registration is open
([auth.py:66](../../backend/api/routes/auth.py#L66)).

**Blast radius.** Hume spend, not user data. Related to but distinct from pass 2's
H2, which concerned the CLM key and our own Anthropic/Tavily spend; this is the Hume
account, reached with a credential we deliberately hand to clients.

**Verification: VERIFIED by code reading** of the mint, the cache, and the response
shape. **NOT VERIFIED:** what Hume's client-credentials token is actually scoped to
on their side — I did not test it against a non-EVI Hume endpoint. If Hume scopes it
narrowly, this drops to a non-issue; the code cannot tell me.

**Fix direction.** Confirm the token's scope with Hume. If it is broad, the mitigation
is rate-limiting `/voice/hume-token` per user rather than trying to narrow the token.

---

### Verified negatives — stated because a secrets pass that only lists problems misreports the posture

Each was a hypothesis in the brief. Each was checked and could not be substantiated.

| Hypothesis | Result | Evidence |
|---|---|---|
| **A key is in git history** | **None. This is the pass's main result.** All 3,705 commits across every ref, 24,488 non-binary blobs (excluding `node_modules/`, `venv/`, images, lockfiles), scanned for 14 provider key formats — `sk-ant-api*`, `sk-proj-*`, `sk-[40+]`, `tvly-*`, `AKIA/ASIA`, `AIza*`, `ghp_*`, `github_pat_*`, `SG.*`, `xox[baprs]-*`, `hf_*`, PEM private keys — plus DB URLs carrying passwords. Three candidates, all benign: two `sk-` substrings inside a base64 image URL in a frozen SerpAPI fixture (`sandbox_frozen/search.json`), `AKIAIOSFODNN7EXAMPLE` (AWS's own documentation example, in a since-deleted `AWS_S3_SETUP.md`), and a P-256 key labelled *"Generated for this test file; not a credential"* ([test_apple_signin_revoke.py:29](../../backend/tests/test_apple_signin_revoke.py#L29)). | §3 method |
| A `.env` was committed and later removed | **No.** The only env files ever added in history are five `.env.example`s (`backend/`, `frontend/`, `hume/`, `livekit/`, `mira_mart/`), all placeholder-valued. | `git log --all --diff-filter=A --name-only` |
| A credential is inlined into the Expo bundle | **No.** Six `EXPO_PUBLIC_*` names exist in client source: `API_URL`, `HUME_CONFIG_ID`, `GOOGLE_IOS_CLIENT_ID`, `SENTRY_DSN`, `VOICE_PREPARE_POLICY`, and `HUME_API_KEY` — the last surviving **only in two comments and `.env.example`**, with no code reading it since [0f641fc1](https://github.com/) (2026-08-25). Expo inlines by replacing `process.env.EXPO_PUBLIC_X` occurrences, so an unreferenced name does not ship. None of the five live values is a credential. | [app.config.js:34](../../frontend/app.config.js#L34), [voice.service.ts:1-19](../../frontend/src/services/api/voice.service.ts#L1) |
| `eas.json` or `app.config.js` carries a secret | **No.** `eas.json` holds build profiles and `submit.production` identifiers (Apple ID, `ascAppId`, team id). `app.config.js` holds the EAS project id, the Google OAuth iOS client id, and the privacy manifest. All are public identifiers by design. | [eas.json](../../frontend/eas.json), [app.config.js](../../frontend/app.config.js) |
| `GoogleService-Info.plist` carries a Firebase API key | **No.** Four keys only — `CLIENT_ID`, `REVERSED_CLIENT_ID`, `PLIST_VERSION`, `BUNDLE_ID`. No `API_KEY` field. Gitignored ([.gitignore:316](../../.gitignore#L316)) and supplied to EAS as a file secret. | `plistlib` dump |
| `ios/sentry.properties` carries a Sentry auth token | **No.** It contains `defaults.url` and three comments deferring to `SENTRY_ORG`/`SENTRY_PROJECT`/`SENTRY_AUTH_TOKEN` env vars. `frontend/ios` and `frontend/android` are both gitignored ([frontend/.gitignore:40-41](../../frontend/.gitignore#L40)). | file read + `git check-ignore` |
| Auth tokens sit in AsyncStorage on the device | **No.** Access and refresh JWTs are in the iOS Keychain via `expo-secure-store`, with a one-time migration that copies any legacy AsyncStorage value across and **deletes the insecure copy**. AsyncStorage holds only the profile cache and onboarding flags. | [secureStorage.ts](../../frontend/src/services/api/secureStorage.ts), [client.ts:39-68](../../frontend/src/services/api/client.ts#L39) |
| The client logs a token | **No.** Five `console.error` sites mention tokens; every one logs the error object, never the value. | grep over `frontend/src` |
| A hardcoded credential literal in source | **No.** Every high-entropy (≥28-char) string literal in first-party backend and frontend source is an env-var name, a flag name, a function name, or the known `MOCK_CLOSET_USER_ID` UUID (prior pass). | `git grep -oE '"[A-Za-z0-9+/_-]{28,}"'` |
| CI leaks real credentials | **No.** `ci.yml` runs on `OPENAI_API_KEY: sk-test-fake-key`, `JWT_SECRET_KEY: test-secret-key-for-ci`, `SENTRY_DSN: ""` and a throwaway Postgres. Only `shopify-sync.yml` uses a real `secrets.DATABASE_URL` — see §5.4. | [ci.yml:154-170](../../.github/workflows/ci.yml#L154) |
| An error response returns a vendor key to the phone | **No.** `general_exception_handler` returns a fixed `"An unexpected error occurred"`; the validation handler returns formatted field errors; the HTTP handler returns `exc.detail`, which is author-written. The only vendor token in any response body is the intended Hume access token at [voice.py:74](../../backend/api/routes/voice.py#L74). | [main.py:552-600](../../backend/api/main.py#L552) |
| Log messages reach Sentry unredacted | **No.** `sentry_sdk` 2.64.0 runs its capture in the `finally` **after** `old_callhandlers`, so our filter has already rewritten `record.msg`. (The exception path is the gap — K3.) | integrations/logging.py:157-192 |
| Garment-crop URLs are guessable | **No.** The key is `closet/{user_id}/{item_id}/{variant}.jpg` where both ids are `uuid_generate_v4()` PKs ([schema.sql:45-46](../../backend/services/storage/schema.sql#L45), [closet_db.py:1866](../../backend/services/storage/closet_db.py#L1866)) and `variant` is allowlisted. No client-supplied string reaches a key. Enumeration is not feasible. | [s3_storage.py:92](../../backend/services/storage/s3_storage.py#L92) |
| Crop URLs leak to clients | **No.** No route returns `closet_items.image_url` for a real user. `/bridge/items/{id}/image` 302s to one, but only after asserting the item belongs to `MOCK_CLOSET_USER_ID` ([bridge.py:69](../../backend/api/routes/bridge.py#L69)). The `image_url` reads in `mart.py`, `conversation.py` and `hume.py` are product-card images, not closet crops. | grep over `api/routes/` |
| Reverse-search images are durable and public | **No.** That path presigns with an expiry (`generate_presigned_url(… ExpiresIn=expires_in)`), keys under `reverse-search/{user_id}/`, and deletes in a `finally`. It is the closet path that is durable and unsigned — §4. | [utils/s3_uploader.py:150](../../backend/utils/s3_uploader.py#L150) |
| Committed demo/reviewer account credentials | **None found.** No password-shaped assignment in `docs/`, `backend/scripts/`, or any markdown. The TestFlight release notes recorded the reviewer demo account as not yet existing. | `git grep` over docs and scripts |
| `git add -A` would sweep a secret into a commit | **No.** Every secret-shaped file on disk is ignored: `backend/.env`, `frontend/.env`, `.env.harness`, `livekit/.env`, `frontend/GoogleService-Info.plist`, `frontend/ios/`, `frontend/android/`, `frontend/.expo/`. Zero untracked non-ignored files match a secret name pattern. (The `git add -A` hazard in this repo remains the ~300 untracked eval artifacts, which is a different problem.) | `git status --porcelain -uall` + `git check-ignore` |

---

## 3. Method — how the history claim was established

Stated because "no secrets in git history" is only as good as the sweep behind it,
and because **two of my own earlier sweeps in this pass returned a false all-clear.**

**First error.** `git grep <pattern> $(git rev-list --all)` under `timeout(1)` returned
empty. It was not a clean result — `timeout` was interfering with the large argument
list. Caught by running a sanity probe for a string known to be present
(`JWT_SECRET_KEY`) and getting nothing back.

**Second error, and the one worth recording.** Rewritten as
`git cat-file --batch | grep -aInE …`, it again returned zero hits. The `-I` flag
means "ignore binary files" — and when the input is a *pipe*, grep treats the entire
stream as one file, so a single NUL byte anywhere in 24,488 concatenated blobs
suppresses **all** output. The same sanity probe caught it. Dropping `-I` and keeping
`-a` produced the four candidate hits that §2's negative table triages.

**The sweep that stands.**
```
git rev-list --objects --all                     # 3,705 commits, every ref
  | filter out node_modules/, venv/, Pods/, package-lock.json,
    and binary/report extensions (png jpg gif webp pdf zip mp3 ttf woff jsonl html)
  → 24,488 unique blobs
git cat-file --batch | grep -aoE '<14 provider key formats>'
git cat-file --batch | grep -aoE '<postgres/mysql/redis URLs with a password>'
```
Each surviving candidate was then located with `git log --all -S` and read in
context.

**What this sweep would still miss.** A credential with no recognisable prefix and
no `KEY=`-shaped assignment — a bare 32-hex Hume key or a 64-hex SerpAPI key pasted
into prose, for instance — is not distinguishable from a hash by pattern alone. A
secret inside one of the excluded binary or report artifacts. A secret in a blob
unreachable from any ref (dangling, e.g. in `git stash` or an abandoned commit) —
`--all` does not cover those. And anything in a *different* repository or in a
Railway/EAS/Hume console, which no repo scan can see.

---

## 4. Where the client-exposure story actually stands

Not findings. The reason the E2/E3/E10/E11 rows above read "yes, contained", written
out because the brief asked specifically about the bundle and about crop URLs.

**The bundle.** The one credential that was ever in it — `EXPO_PUBLIC_HUME_API_KEY`,
the raw Hume account key, additionally sent as a URL query parameter — was removed
by `0f641fc1` on **2026-08-25T22:58 MDT**, replaced by the server-minted token flow
([access_token.py](../../backend/services/hume/access_token.py), K5). `app.config.js:34`
now carries a standing instruction not to add it back, and a build-time preflight
that fails loudly on a missing required `EXPO_PUBLIC_*` rather than shipping `""`.

The timing matters for whether the key needs rotating, and the repo's evidence says
it does not: The TestFlight release notes recorded "Production or preview build ever
made: **No. Not one.**" and the first App Store Connect upload it documents is
`1.0.0 (2)` on **2026-08-28** — three days after the removal. So on the repo's own
record, no distributed binary ever carried the account key. §5.1 is the check that
closes this rather than assumes it.

**Crop URLs.** The brief's question — presigned or guessable — has a three-part
answer. They are **not guessable** (two v4 UUIDs in the key). They are **not
presigned**: `_object_url` returns a durable virtual-hosted URL whose own docstring
says *"Assumes the bucket policy grants the intended reader access … Bucket-access
posture is a deployment decision"*. And today they **do not exist**: pass 2's S1
established that Railway sets neither `S3_BUCKET_NAME` nor `AWS_S3_BUCKET` and holds
no AWS credentials, so [closet_db.py:1866](../../backend/services/storage/closet_db.py#L1866)
skips the S3 branch and every crop lands as a Postgres BYTEA blob. I did not re-audit
that; I confirmed the code path from this side and add one thing pass 2 did not say:
**the day S3 is switched on, these URLs are permanent and unrevocable by
construction**, and they will be written into `closet_items.image_url` and logged at
[s3_storage.py:106](../../backend/services/storage/s3_storage.py#L106). Whoever enables it
should presign, or front it with CloudFront, in the same change.

**Device storage.** Keychain, correctly (§2 table). One nuance: `expo-secure-store`
defaults to `WHEN_UNLOCKED` — `kSecAttrAccessibleWhenUnlocked`, not
`…ThisDeviceOnly` — so entries migrate to a new device on an encrypted backup
restore. Defensible for a session token; worth a deliberate decision rather than an
inherited default.

---

## 5. Suspected, needs manual check

**5.1 — Has `HUME_API_KEY` been rotated since 2026-08-25, and did any build predate
the fix?** `utils/config.py:147` still comments that this is *"the same account key
as `EXPO_PUBLIC_HUME_API_KEY` on the frontend"*, and a 48-character value for that
name is still sitting in `frontend/.env` on this machine. The repo's evidence says no
distributed build carried it (§4). Close it properly:
- App Store Connect → TestFlight → confirm no build exists with an upload date
  before **2026-08-25 22:58 MDT** (i.e. that `1.0.0 (1)` was never uploaded).
- `npx eas build:list --platform ios` — confirm no `preview`/`production` profile
  build predates it either.
- If both are clean, rotation is optional; delete the stale line from `frontend/.env`
  and from `frontend/.env.example` regardless. If either is not, rotate
  `HUME_API_KEY`/`HUME_SECRET_KEY` in the Hume dashboard and in Railway.

**5.2 — Is `SENTRY_DSN` set on the Railway backend?** It decides whether K3's second
sink is live. The backend reads it at [main.py:73](../../backend/api/main.py#L73); it is
absent from the local `.env`, and `ci.yml` sets it empty.
```
railway variables --service <backend> | grep -E 'SENTRY_DSN|SENTRY_TRACES_RATE'
```
The client side is separately confirmed inert — `App.tsx:45` gates `Sentry.init` on
`EXPO_PUBLIC_SENTRY_DSN`, which is set neither in `frontend/.env` nor in EAS, and
`app.config.js` records that setting it would also make the privacy manifest false.

**5.3 — How is the Railway backend image built?** This is the trigger condition on
K1 and I cannot read it from the repo. Railway dashboard → service → Settings →
Source. If it is the GitHub integration, K1 is latent and should be fixed as
hygiene. If anyone deploys with `railway up`, K1 is live and images already in the
registry should be checked:
```
docker history <image> | grep -i env      # or: docker run --rm <image> ls -la /app/.env
```

**5.4 — Is the production Postgres reachable from the public internet?**
`.github/workflows/shopify-sync.yml` runs `sync_shopify_products.py` on a
GitHub-hosted runner with `DATABASE_URL: ${{ secrets.DATABASE_URL }}`. For that to
work daily, the database must accept connections from arbitrary GitHub runner IPs
with password auth alone. Confirm, and if so decide whether the sync should run as a
Railway cron (the `backend/railway.cron.json` service already exists for exactly this
script) instead of from GitHub. Note also that `workflow_dispatch` is enabled, so
anyone with write access can trigger a run holding that secret.

**5.5 — Log retention.** Pass 2's S4 is still open and K2 raises its stakes: the
window is now the exposure window for live session credentials, not only for
transcript excerpts. Railway → Observability → retention, and whether any log drain
forwards off-platform.

**5.6 — Dead credentials in `backend/.env`.** `MIRA_API_KEY` (36 chars),
`FIREWORKS_API_KEY` (25), `PINTEREST_SANDBOX_TOKEN` (101) and `LIVEKIT_*` are read by
no first-party code. `livekit/.env` also still exists on disk for a stack CLAUDE.md
records as retired. Unused credentials are pure liability — revoke at the vendor,
then delete. Confirm the same names are not lingering in Railway.

---

## 6. Out of scope, noticed anyway

One line each, not chased.

- `frontend/.env.example` still advertises `EXPO_PUBLIC_HUME_API_KEY` and
  `EXPO_PUBLIC_LIVEKIT_URL` — the file is the first thing a new contributor copies,
  and it currently instructs them to put an account key in the bundle.
- `utils/config.py:147`'s comment about the frontend sharing the Hume account key is
  now false and reads as current documentation.
- `backend/.env.example` documents `PUBLIC_API_URL` defaulting to
  `http://203.0.113.10:8000` — plaintext, and the same EC2 host whose proxy was
  deleted as prior F3.
- `docs/reference/LOCAL_SETUP.md:183` publishes a real-looking LiveKit host
  (`wss://mira-rvhbkbvn.livekit.cloud`); harmless with the stack retired, and worth
  removing with it.
- `.env.harness` sits at the repo root, gitignored, and is covered by neither
  `.dockerignore` (it is outside the `backend/` context) — fine today, a trap if the
  context ever moves to the root.
- `expo-secure-store` runs at its `WHEN_UNLOCKED` default, so tokens migrate across
  devices on an encrypted backup restore (§4).
- `frontend/.gitignore` covers only `.env*.local`; `frontend/.env` is saved by the
  root `.gitignore:307`. A future `frontend/.env.production` would be caught by
  `.gitignore:168` — but only by that one line, at the root, two files away.
- `.claude/worktrees/security-auth-tenancy/backend/.env` is a second copy of the
  full production credential set, inside the repo tree, created by earlier audit
  work. Ignored and outside the build context; still a copy.
- `verify_clm_auth` compares the shared key with `==` rather than
  `secrets.compare_digest` — timing-attack surface is negligible over a network for
  a high-entropy key, noted only for completeness.

---

## 7. What this pass did **NOT** cover

**This is the section to read before trusting any of the above.**

**Deployment state, which decides three of five findings.** K1's severity depends on
Railway's build source; K3's second sink depends on `SENTRY_DSN`; K2's blast radius
depends on log retention; §4's crop-URL conclusion rests on pass 2's reading of
Railway's env vars, which I did not re-verify. **A repo-only audit cannot see the
half of the configuration that decides whether a flagged path is live.** Every such
dependency is named in §5 with the command that settles it — none was run.

**The shipped binary itself.** I read `frontend/src`, `app.config.js`, `eas.json` and
the prebuilt `frontend/ios` tree. **No `.ipa`, `.app` or `main.jsbundle` exists on
this machine, so I never grepped a compiled bundle** — the "no secrets in the bundle"
conclusion is derived from what the source references and how Expo's inlining works,
not from decompiling an artifact. The decisive test is
`unzip -p Eura.ipa … main.jsbundle | strings | grep -E '<key patterns>'` on a real
TestFlight build, and it was not done. EAS-stored environment values and file secrets
were likewise not enumerated (`eas env:list`, `eas secret:list`).

**Consoles and vendor surfaces.** Railway, AWS, App Store Connect, EAS, the Hume
dashboard, GitHub repository secrets, Google Cloud, Pinterest, Twilio, SendGrid. No
credential's *actual* validity, scope, age, or rotation history was checked anywhere —
§5.1 and K5 both turn on facts only a vendor console holds.

**Unreachable git objects.** `git rev-list --all` does not reach dangling commits,
`git stash` entries, or objects orphaned by a rebase. `git fsck --lost-found` would;
it was not run. Nor did I scan the excluded binary/report artifacts, or any other
repository.

**Runtime secret handling.** No process memory was inspected, no core dump, no
`/proc/<pid>/environ`. Whether the deployed container's environment matches
`backend/.env` is unknown. K2's ticket replay and K3's live traceback were both
demonstrated against the repo's own modules with synthetic values — **"verified"
throughout this document means "executed the repo's code" or "traced in source",
never "reproduced against production."**

**Classes not attempted.** Certificate pinning and TLS posture on the client
(there is none configured — `NSAppTransportSecurity` only sets
`NSAllowsLocalNetworking`). Jailbreak/root detection. Deep-link handling on the
`mira://` scheme and the Google reversed-client-id scheme. What the app caches to
disk beyond AsyncStorage. iOS pasteboard, screenshot, and backup exposure beyond the
Keychain note. Dependency CVEs — still not attempted, and pass 2's S3 remains the
statement of record: there is no lockfile, so the deployed version set is not
derivable from this repository. Secret *rotation* practice, key ages, and whether any
credential is shared across environments.

**Confidence.** K2 and K3 I executed against the repo's own `log_redaction` module
and stand behind as mechanisms. K1 is a reading of two ignore files and three build
manifests, with its trigger condition explicitly unresolved. K4 and K5 are code
readings whose blast radius depends on vendor behaviour I could not test. The §2
negatives table is the most load-bearing part of this document and rests on the §3
sweep — read §3's two false all-clears before trusting it, and re-run the sweep if
that matters to a decision. Nothing here should be read as a claim that a credential
is safe; only that this pass looked in the places listed and found what is written.
