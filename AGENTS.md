# Repository notes for agents

## What runs here

`wtp-operator` is a Python 3.12 package (`src/wtp_operator`). The web entry point in this
sandbox is the **remote desk hub** (`wtp_operator.remote.hub`) on port 3000, run from
`docker-compose.base44.yml` with `uvicorn --reload` over a bind mount of the checkout.

- Image: `Dockerfile.base44` installs the package editable plus `pytest`/`pytest-asyncio`.
  Rebuild only when `pyproject.toml` changes.
- Source edits reload automatically; `uvicorn` watches `/app/src`.
- Hub state (PIN hash, paired computers, command history) lives in the `remote-desk-data`
  volume at `/data/remote-desk.sqlite3`. Removing that volume resets the desk to first-run.
- `pywinauto`, `playwright` and the GUI are Windows-only; do not add them to the image.

## Non-obvious behaviour

- The desk has no env-var PIN. The first visit to `/` shows a claim screen and the operator
  picks the PIN there; it is stored PBKDF2-hashed in the database.
- There is no demo computer. The desk lists only computers that paired for real through
  **Pair a computer** (`/api/pairings` → `/api/agent/register`); a fresh desk lists none. A
  database that still holds the old "Studio PC (demo)" row loses it the next time a real
  computer pairs.
- The Skydive planner plans with OpenRouter or NVIDIA only: `WTP_SKYDIVE_PROVIDER`,
  or — unset — the first of those two whose key is in the environment
  (`OPENROUTER_API_KEY` → `openrouter:qwen/qwen2.5-vl-72b-instruct`, then
  `NVIDIA_API_KEY` → `nvidia:meta/llama-3.2-90b-vision-instruct`) through
  `wtp_operator.skydive_planner.configured_provider`. OpenAI, Anthropic, Gemini and
  Grok are refused: their keys are never picked and a spec naming one raises. NVIDIA NIM
  is OpenAI-compatible, so it runs through freefall's `openai-compatible` adapter at
  `https://integrate.api.nvidia.com/v1`. With no permitted key a phrase neither the
  grammar nor the router reads returns `needs_model`; the offline `fake:demo` provider is
  never chosen on its own.
- Remote requests are validated with the same `DesktopAction` schema the local runner uses,
  so the hub can never ask for anything `desktop_actions.run_action` would refuse.
- Shared SSH fleet control reads `computers.json` from `CUA_COMPUTERS_FILE` or `$CUA_DATA`
  (`~/.cua` by default), the computer-use / wtpn-cua registry. `wtp-operator fleet list|test|run`
  uses key-based BatchMode SSH; `fleet run` is approval-gated and audited. `hermes-contabo`
  and `vast-production` still try their existing SSH aliases first. The signed-in web desk
  lists the same fleet at `GET /api/fleet` and can probe or run a command through
  `POST /api/fleet/test` and `POST /api/fleet/run`. Serverless hosts, a missing registry,
  or a missing `ssh` binary return `available: false` instead of a 500. Live desktop and
  the SSH fleet need the persistent hub (`WTP_REMOTE_DESKTOP=1`) on a tailnet host.
- Agent tokens are per-computer bearer tokens (hashed at rest); the phone uses an
  HMAC-signed, HttpOnly session cookie.
- The dashboard's **Skydive** card posts to `/api/skydive/stream`, which runs the
  text through `wtp_operator.skydive` (one engine per computer, so "again"
  repeats that desk's last scroll) and streams `heard`, `tier`, `lines`, `done`
  as server-sent events; `/api/skydive` is the same pipeline in one JSON body.
  Both are always a dry run: the hub has no act backend. Each result carries a
  `spoken` sentence (`wtp_operator/skydive_voice.py`); the card shows it as
  Understood, reads it out with browser speech synthesis (toggle) and its Speak
  button uses the browser's speech recognition. Both Speak buttons (Skydive card,
  Control desktop) are continuous listening modes: one tap sets `continuous = true`,
  every final phrase runs, and `onend`/`onerror` re-arm the mic until the operator
  taps again. They pause while a request runs or the desk speaks (`skydiveSpeaking`)
  so the mic never hears its own reply, and they give up after repeated capture
  errors. The engine tries the instant grammar, then
  the router tier (`wtp_operator/router.py`: phrase templates with slots, e.g.
  "google best pizza in chicago", "scroll to the top"), and only what neither
  reads is planned. Planning uses `configured_provider()`: `WTP_SKYDIVE_PROVIDER`
  when set to a permitted spec, otherwise OpenRouter or NVIDIA from the keys in
  the environment. With no permitted provider the desk returns `needs_model`.
  The CLI `wtp-operator skydive` is different: it plans only when `--provider`
  or `WTP_SKYDIVE_PROVIDER` is set, and does not auto-pick a key.
- Preset info is stored once in the hub's `settings` table and fetched by an agent at
  session start (`GET /api/agent/profile`). `remote/intents.py` parses plain-language
  desktop steps; `remote/operator.py` executes them on any desktop adapter. A sentence
  that is not an intent raises `NotAnIntent`, which falls back to the existing command
  runner (Windows `DesktopCommands`, or the fixed catalog on Linux/macOS).
- Captcha OCR is optional: `read_captcha` needs Pillow, `pytesseract` and the Tesseract
  binary. Without them it returns nothing and the operator is told to dictate the
  characters; the Linux test image has no Pillow, so that path is not exercised there.
- The live desktop WebSocket needs three things. `WTP_REMOTE_DESKTOP=1` mounts the relay
  routes at all. A secure socket: `wss`, loopback, or `WTP_REMOTE_TRUST_PROXY=1` when a TLS
  proxy forwards plain `ws` (the Base44 preview proxy does not pass the TLS scheme). And, for
  the phone, an `Origin` equal to `https://Host` when the socket is `wss` or the proxy is
  trusted, otherwise `http://Host` — or to `WTP_REMOTE_PUBLIC_ORIGIN`, the exact public
  address, when a proxy rewrites `Host`. A malformed public origin is ignored. The sandbox
  compose sets the relay flags; without them **Control desktop** connects and then drops.

## Checking the app

```bash
# serve + health
curl -fsS http://localhost:3000/ >/dev/null && echo ok

# tests (inside the running container). The image's `python` has no
# dependencies: the app's venv is /opt/venv.
docker compose -f docker-compose.base44.yml exec -T remote-desk \
  /opt/venv/bin/python -m pytest src/wtp_operator/tests -q
```

`GET /api/session` is the quickest smoke test: `{"configured":false,"authenticated":false}`
on a fresh desk (no computers paired until one pairs for real).
