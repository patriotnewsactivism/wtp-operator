# WTP Operator

**Local-first Windows computer-use app for We The People News studio.**

A standalone Windows application for studio automation with OBS WebSocket v5 integration, browser automation, Windows UI automation, and a Tkinter GUI companion.

## Features

- **OBS Studio Control**: Read Program/Preview, set Preview (Studio Mode only), undo preview changes
- **Fixed Studio Commands**: "What is on Program?", "Preview Hank's solo shot", "Restore previous preview", "Preview Marcus" — bypass AI planner entirely
- **Browser Automation**: Playwright with dedicated profile, local fixture site for testing
- **Windows UI Automation**: pywinauto (UIA backend) with Notepad fixture for testing
- **Deterministic Mock Planner**: Rule-based, no AI model required for core commands
- **OpenAI-Compatible Planner**: Swappable interface for Hermes/Contabo or local llama.cpp
- **Tkinter GUI**: Typed command box, push-to-talk, current target, proposed action, result, Undo, Stop
- **Benchmark Suite**: 20 reproducible tasks with success metrics
- **Safety First**: Dry-run by default, no Program changes, no unauthorized side effects

## Skydive Mode (freefall engine)

WTP Operator embeds [freefall](https://github.com/walidboulanouar/freefall)
(MIT, vendored under `src/freefall`), the open-source engine behind OpenAI
Skydive, so it can behave like Skydive: a spoken or typed request is answered
by an instant no-model command, a router template, or handed to the planner,
and the actions run one line at a time as they are produced.

```bash
# Instant commands run with no model and no network (dry-run by default)
wtp-operator skydive "scroll down"
wtp-operator skydive "type hello world"
wtp-operator skydive --interactive

# Router templates read one phrase that carries a slot — a search, a site, an
# address, a page edge — with no model either.
wtp-operator skydive "google best pizza in chicago"
wtp-operator skydive "scroll to the top"
wtp-operator skydive "go to news.ycombinator.com"

# What neither tier recognises goes to the planner. With --provider a model
# writes the freefall command lines; without one the request is only reported
# as needing a model.
wtp-operator skydive "summarize my inbox"                    # -> needs model
wtp-operator skydive --provider fake:demo "summarize my inbox"   # planned offline
wtp-operator skydive --provider openai-compatible:qwen3.5-4b "summarize my inbox"

# Live execution injects real mouse/keyboard (Windows/macOS + the skydive extra)
pip install -e ".[skydive]"
wtp-operator skydive --live "scroll down"
```

What is wired today:

- **Instant commands** (`wtp_operator/skydive.py`) — `scroll`, `type`, `open`,
  `press`, `zoom`, `click`, and the `again` / `a little more` repeat window,
  matched in about a millisecond with no model (`SkydiveEngine`).
- **Router tier** (`wtp_operator/router.py`) — the middle between the grammar
  and the planner: a table of phrase templates that fills slots, so "google
  best pizza in chicago", "search youtube for lo-fi", "go to
  news.ycombinator.com", "scroll to the top" or "close this tab" compile to
  validated command lines with no model. A multi-part or ambiguous phrase is
  never force-matched; it falls through to the planner.
- **Streaming execution** — multi-line plans run one command per line as they
  arrive; an interrupt (Esc twice, or touching mouse/keyboard) stops the run
  between commands, never mid-action (`StreamRunner`).
- **Live executor** — freefall's act pipeline with the Esc-twice killswitch and
  held-key release (`FreefallActExecutor`). Dry-run on any OS; injects input on
  Windows (`WindowsBackend`) and macOS (`QuartzBackend`).
- **Change-gated screen capture** (`wtp_operator/skydive_capture.py`) — freefall's
  capture stack; a still screen produces no new frame, so the planner is only
  invoked when something changed (`ScreenCapture`). Needs the `skydive` extra.
- **Model planner** (`wtp_operator/skydive_planner.py`) — completes the
  `needs_model` path: freefall's own planner prompt is sent to OpenRouter or
  NVIDIA (`openrouter:<model>`, `nvidia:<model>`), and the command lines it
  writes are validated by freefall's line parser before they run
  (`ModelPlanner`). OpenAI, Anthropic, Google Gemini and xAI (Grok) are refused:
  a spec naming one raises, and their keys are never picked, so a desk can only
  spend an OpenRouter or NVIDIA key. A local llama.cpp/vLLM server
  (`openai-compatible:<model>`) and the offline `fake:demo` provider still work
  when named explicitly. Keys come from the environment the way freefall reads
  them (`OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, ...); nothing is passed in code.
- **Skydive session** (`SkydiveSession`) — ties capture + instant commands +
  streaming + executor + planner into one loop for the `needs_model` path.
- **Phone desk card** — the remote desk's dashboard has a **Skydive** card:
  say or type a request and `POST /api/skydive/stream` runs it through the same engine
  (grammar, then router, then planner) and shows the command lines. It is a
  dry run — the desk has no act backend, so nothing is sent to a computer. Set
  `WTP_SKYDIVE_PROVIDER` (e.g. `openrouter:<model>` with
  `OPENROUTER_API_KEY`, or `fake:demo` for an offline rehearsal) to plan what
  neither tier recognises there too. Left unset, the desk plans with OpenRouter
  or NVIDIA — whichever key is in its environment, OpenRouter first
  (`OPENROUTER_API_KEY` → `openrouter:qwen/qwen2.5-vl-72b-instruct`,
  `NVIDIA_API_KEY` → `nvidia:meta/llama-3.2-90b-vision-instruct`). OpenAI,
  Anthropic, Gemini and Grok keys are ignored and their specs refused; with no
  permitted key those phrases come back as needing a model — the offline demo
  model is never chosen for a desk on its own.

  The CLI is stricter: `wtp-operator skydive` plans a `needs_model` phrase only
  when `--provider` or `WTP_SKYDIVE_PROVIDER` is set. A key in the environment
  alone does not start a planner on the CLI.

  The stream is server-sent events — `heard`, `tier`, `lines`, `done` — so the
  card fills in as soon as the grammar or router resolves instead of waiting for
  a planner. Every result carries one spoken sentence
  (`wtp_operator/skydive_voice.py`, e.g. "Searching Google for best pizza in
  chicago."), shown as **Understood** and read out with the browser's speech
  synthesis; the **Voice replies** toggle silences it and the **Speak** button
  starts a listening mode — tap it once and it keeps listening, running each
  phrase as soon as you stop talking and re-arming when the reply ends. Tap it
  again to stop.

Still to wire for full Skydive parity: freefall's own `audio/` stack (on-device
STT — the desk card uses the browser's speech recognition instead) and
on-screen annotations (`freefall.draw`).

## Quick Start (Windows)

### Option 1: Batch Launcher (Easiest)
```cmd
# Clone or download the project
git clone <repo> wtp-operator
cd wtp-operator

# Run the launcher
scripts\launch_wtp_operator.bat
```
This creates a virtual environment, installs dependencies, installs Playwright Chromium, and shows a menu.

### Option 2: PowerShell Launcher (More Control)
```powershell
# Run with defaults
.\scripts\launch_wtp_operator.ps1

# Or with options
.\scripts\launch_wtp_operator.ps1 -InstallDir "C:\WTP_Operator" -DevInstall -RunMode gui
```

### Option 3: Manual Install (For Development)
```cmd
# Requires Python 3.12+ in PATH
python -m venv .venv
.venv\Scripts\activate
pip install --upgrade pip setuptools wheel
pip install -e ".[dev]"
playwright install chromium

# Copy config template
copy config\config.yaml.example config\config.yaml
# Edit config\config.yaml with your OBS settings

# Run
wtp-operator run --interactive
wtp-demo
wtp-benchmark
python -m wtp_operator.gui
```

## Configuration

Copy `config/config.yaml.example` to `config/config.yaml` and adjust:

```yaml
obs:
  host: "localhost"          # OBS WebSocket host
  port: 4455                 # OBS WebSocket port
  password: ""               # Set via WTP_OBS_PASSWORD env var

scene_mapping:               # Map friendly names to OBS scene names
  "Marcus Live Desk": "MARCUS_INTRO_LIVEDESK"
  "Hank Solo Shot": "HANK_SOLO_SHOT"
  # ... add your scenes

planner:
  provider: "mock"           # "mock" or "openai-compatible"
  # endpoint: "http://localhost:8080/v1"  # For llama.cpp
  # model: "ggml-org/Qwen3.5-4B-GGUF"

app:
  dry_run: true              # Simulate actions
  demo_mode: true            # Use mock adapters
```

**Secrets**: Never put passwords in config. Copy `.env.example` and set
environment variables (the process environment; this file is documentation,
not auto-loaded):
- `WTP_OBS_PASSWORD` — OBS WebSocket password
- `WTP_OBS_REHEARSAL_PASSWORD` — Rehearsal OBS password
- `WTP_PLANNER_API_KEY` — Planner API key
- `WTP_SKYDIVE_PROVIDER` — optional Skydive planner spec (see Skydive Mode)
- `OPENROUTER_API_KEY` / `NVIDIA_API_KEY` — desk planner keys when the spec is unset

## Usage

### CLI Commands
```bash
# Interactive mode (recommended for testing)
wtp-operator run --interactive

# Single commands
wtp-operator run "what is on program"
wtp-operator run "preview hank solo"
wtp-operator run "preview marcus"
wtp-operator run "restore previous preview"

# Fixed command shortcuts
wtp-operator status
wtp-operator preview-hank
wtp-operator preview-marcus
wtp-operator restore

# Configuration
wtp-operator config-show
wtp-operator discover-scenes
```

### Interactive Mode Commands
```
what on program          - Show Program/Preview/Studio Mode
preview hank solo        - Set Preview to Hank Solo Shot
preview marcus           - Set Preview to Marcus Live Desk
restore preview          - Undo last preview change
help                     - Show help
history                  - Show action history
undo                     - Undo last preview change
quit                     - Exit
```

### GUI (Windows Only)
```bash
python -m wtp_operator.gui
```
- Typed command entry with Enter to send
- Push-to-talk: Ctrl+Shift+Space (disabled in demo)
- Current Target / Proposed Action / Result cards
- Undo button (enabled when preview can be restored)
- Stop button (cancels running command)
- Activity log with color-coded output

### Demo Mode
```bash
wtp-demo
```
Runs a full demonstration sequence against mock adapters:
1. Query Program/Preview
2. Preview Hank Solo Shot
3. Verify preview changed
4. Preview Marcus
5. Restore previous preview
6. Full pipeline commands
7. Browser fixture interaction
8. UIA fixture interaction

### Benchmarks
```bash
wtp-benchmark
```
Runs 20 tasks × 3 iterations each, measuring:
- End-to-end success rate
- Median and p95 latency
- Wrong actions, human interventions, recovered failures
- Peak RAM usage
- Zero Program changes verification
- Zero unauthorized side effects verification

**Task Categories:**
- OBS Rehearsal Cues (5 tasks)
- Browser Automation (5 tasks)
- UIA Automation (5 tasks)
- Stress Scenarios (5 tasks): DPI change, moved window, modal dialog, wrong foreground, network loss, failed postcondition

## Rehearsal Testing

Test against a separate OBS profile before going live:

1. **Configure rehearsal OBS** on different port (e.g., 4456):
   ```yaml
   obs:
     rehearsal_host: "localhost"
     rehearsal_port: 4456
     rehearsal_password: ""  # Via WTP_OBS_REHEARSAL_PASSWORD
   ```

2. **Run in rehearsal mode**:
   ```bash
   # Set environment variable to use rehearsal
   $env:WTP_OBS_HOST = "localhost"
   $env:WTP_OBS_PORT = "4456"
   wtp-operator run --interactive
   ```

3. **Verify**:
   - Program scene never changes
   - Preview changes only when Studio Mode enabled
   - Undo works correctly
   - No streaming/recording controls exposed

## Rollback

To completely remove WTP Operator:

```cmd
# Remove virtual environment
rmdir /s /q .venv

# Remove install directory (if used launcher)
rmdir /s /q %USERPROFILE%\WTP_Operator

# Remove config (optional)
rmdir /s /q %LOCALAPPDATA%\WTP_Operator

# Uninstall Python packages (if installed globally)
pip uninstall wtp-operator
```

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
                      WTPOperator (Coordinator)
├─────────────┬─────────────┬─────────────┬───────────────────┤
│    OBS      │  Browser    │    UIA      │     Planner       │
│  Adapter    │  Adapter    │  Adapter    │  (Mock / OpenAI)  │
├─────────────┼─────────────┼─────────────┼───────────────────┤
│ MockOBS     │ MockBrowser │ MockUIA     │ MockPlanner       │
│ OBSAdapter  │ BrowserAdapter│ UIAAdapter  │ OpenAIPlanner    │
└─────────────┴─────────────┴─────────────┴───────────────────┘
                            │
                   ┌────────▼────────┐
                   │  Policy Gate    │
                   │ (Preconditions, │
                   │  Scope Checks)  │
                   └────────┬────────┘
                            │
                   ┌────────▼────────┐
                   │  Action Executor│
                   │ (Validate → Act │
                   │  → Read Back)   │
                   └────────┬────────┘
                            │
                   ┌────────▼────────┐
                   │  Audit Logger   │
                   │ (Redacted JSONL)│
                   └─────────────────┘
```

### Action Flow
1. **Observe** → Get current state (OBS, browser, UIA)
2. **Plan** → MockPlanner matches command to fixed action, or OpenAIPlanner proposes JSON action
3. **Validate** → Check preconditions (connected, Studio Mode, scene exists, window foreground)
4. **Act** → Execute single action via appropriate adapter
5. **Read Back** → Verify expected result matches observed state
6. **Report** → Success only if expected change observed; audit log entry written

### Safety Guarantees
- **No Program Changes**: v1 adapter never exposes `SetCurrentProgramScene`
- **Studio Mode Required**: `SetCurrentPreviewScene` only works when Studio Mode enabled
- **Undo Protection**: Refuses undo if Preview changed externally
- **Scope Enforcement**: Browser limited to allowed origins, UIA to allowed processes
- **Dry-Run Default**: No real actions unless explicitly disabled
- **No Secrets in Logs**: Audit log redacted, config uses env vars

## Remote Desk (control your computers from your phone)

### Windows desktop control

Run `python -m wtp_operator.gui --desktop` on Windows for typed commands and
push-to-talk. Review the transcript in the command box and press Enter. Select
**Type into previous app** to send the text as dictation. The Windows recognizer
needs the English (United States) speech language. Install Playwright Chromium
with `python -m playwright install chromium` to enable verified web navigation.

On a private Remote Desk, pair a Windows agent and select **Control desktop**.
Tap or drag on the Windows display, switch displays from the menu, or focus the
display to use a physical keyboard. On a phone, use the keyboard microphone in
the command box. Choose **Type into Windows** to dictate into the focused app.

Try `open Notepad`, `switch to Notepad then maximize it`,
`navigate to https://example.com`, or `OBS status`. Use **Stop** to cancel an
active command and take over with the live controls. OBS preview actions use the
agent's local OBS configuration (`WTP_CONFIG_PATH` or `WTP_OBS_PASSWORD`). The
computer must be awake and signed in. Elevated prompts and Windows sign-in
require local interaction.

#### Voice driving, preset info and captchas

Every paired desktop (Windows, Linux Mint X11 and Mac mini) accepts the same
plain-language steps. Tap **Speak** in the phone's command box once and keep
talking: each phrase runs when you stop talking, the mic closes while the command
runs, and it opens again for the next one. Tap **Speak** again to stop listening.
Examples:

- `click 640 360`, `click 50% 30%`, `click center`, `double click`, `right click 100 200`
- `type hello there`, `press enter`, `press ctrl+s`, `scroll down 3`
- `fill my email` or `fill my details`
- `solve the captcha`
- Chain steps with `then`: `click 640 360 then type my email then press enter`

Coordinates are pixels on the primary display, or percentages of it. Preset info
is saved once under **Preset info** on the desk and delivered only to paired
computers when a fill command runs. `fill my details` types the saved values in
form order separated by Tab, so focus the first field first. Captcha solving uses
local OCR (Pillow, `pytesseract` and the Tesseract binary) for simple text
captchas; when OCR is unavailable or unsure, the desk asks you to say the
characters instead. Voice input uses the phone browser's speech recognition; type
the same words when the browser has no microphone support. Unrecognised requests
fall back to the existing command runner for that computer.

#### Studio audio

While a live session is open the agent sends the computer's own sound to the
phone, so you hear the program mix (or the call on screen) instead of only
seeing it. The sound button in the top bar switches the phone speaker on or off,
and the level meter beside it keeps moving even when the phone is muted. Both
stay pinned to the top of the live screen in portrait, so no feature on this
screen needs the phone turned sideways.

Audio is captured from the default speakers through a WASAPI loopback input and
streamed as 16 kHz mono while the session lasts; nothing is written to disk.
This needs Windows 10 2004 or newer and `sounddevice` 0.5.5+, which the Windows
agent installs with the package. An agent installed before this feature needs
`python -m pip install -e .` once. If Windows exposes no loopback input, the
live screen says so and the rest of the session keeps working.

### Private deployment

For an always-on desk, set `WTP_REMOTE_SETUP_LOGIN` to the owner's Tailscale login.
On a host with Tailscale HTTPS available, start the persistent hub and proxy:

```sh
docker compose -p wtp-remote-desk -f docker-compose.remote.yml up -d --build
sudo tailscale serve --bg --https=8443 http://127.0.0.1:18743
```

Open the private HTTPS address to claim the desk and pair the interactive
Windows agent. The production Compose file binds the hub to localhost and
stores pairing and activity in a dedicated volume. Use one hub process for
live sessions. Screen frames, studio audio and literal input remain transient.

Behind a proxy that terminates TLS and rewrites `Host` (a load balancer, the Base44 preview),
set `WTP_REMOTE_PUBLIC_ORIGIN` to the exact address you open the desk at and
`WTP_REMOTE_TRUST_PROXY=1` so the live desktop socket is accepted, and keep
`WTP_REMOTE_DESKTOP=1` so the live relay is mounted. Direct and `tailscale serve` addresses
need none of them.

The Vercel desk (`wtp-operator-chi.vercel.app`) is serverless: it can show the
PIN-protected UI, but it cannot mount the live desktop relay or open SSH
sessions to the Tailscale fleet. **Control desktop** and **SSH Fleet** stay
visible there with a short note that those features need the persistent hub.

#### Persistent tailnet hub (`contabo`)

Run the hub on a Linux host that is already on the tailnet, such as `contabo`
(`vmi3632978.tail343457.ts.net`, user `hermes`). That process can keep
`WTP_REMOTE_DESKTOP=1`, read `computers.json`, and SSH to `macbook`, `contabo`,
`wtpnews`, and `motog`.

```sh
# from a reviewed checkout on contabo
sudo WTP_HUB_USER=hermes ./scripts/install_tailnet_hub.sh
```

The helper installs a venv under `/opt/wtp-operator`, copies
`deploy/wtp-remote-hub.service`, and writes `/etc/wtp-remote-hub.env` from
`deploy/wtp-remote-hub.env.example` when that file is missing. Custom
`WTP_REMOTE_DATA_DIR` and `CUA_DATA` values are written into a newly created
env file. The installer refuses to start the hub or enable Tailscale Serve
until `WTP_REMOTE_SETUP_LOGIN` is set, so only the owner can claim the desk.
Then:

1. Put the live registry at `/var/lib/wtp-remote/cua/computers.json`
   (see `deploy/computers.tailnet.example.json` for the Tailscale names,
   the Windows user `matthew reardon`, and Termux port `8022`).
2. Place the fleet private key at `/var/lib/wtp-remote/cua/id_ed25519`
   (mode 600) and `known_hosts` beside it.
3. Edit `/etc/wtp-remote-hub.env`:
   - `WTP_REMOTE_DESKTOP=1`
   - `WTP_REMOTE_TRUST_PROXY=1`
   - `WTP_REMOTE_PUBLIC_ORIGIN` set to the exact `https://…ts.net` address
   - `CUA_COMPUTERS_FILE` and `WTP_SSH_KEY`
   - `WTP_REMOTE_SETUP_LOGIN` for the owner Tailscale login
4. Re-run the installer, or `sudo systemctl restart wtp-remote-hub` after
   Serve is already enabled, and open the serve URL to claim the desk.

The signed-in web desk then lists **SSH Fleet**, can **Test** a host, and can
**Open Terminal** to run commands. Hub routes: `GET /api/fleet`,
`POST /api/fleet/test`, `POST /api/fleet/run`.

### Computer-use comparison

Run the browser fixture with
`python -m wtp_operator.benchmarks.computer_use --iterations 3`.
The benchmark checks the resulting field value, submitted form, and dialog.
Each run reports verified completion, elapsed time, actions, approvals, and
token use. In WTP, for example, use
`fill "Headline:" with "Studio rehearsal" then click "Save" and verify "Saved"`.

With `ANTHROPIC_API_KEY` set, add `--claude-model <model-id>` to run the same
cases through Claude Computer Use. Each case starts in a fresh browser context.
Claude receives screenshots of the synthetic fixture. The fixture comparison
requires WTP to complete every run Claude completes and either verify an
additional run or have a median duration more than 10% lower on shared
successes. Windows app and studio workflows need their own state checks before
making a broader performance claim.

### Standard agent and launch actions

`wtp-remote` is a small web desk you open on your phone. Each computer runs
`wtp-remote-agent`, which polls the desk and carries out the action you tapped — through the
same validated runner (`desktop_actions.run_action`) the local CLI already uses.

```bash
# 1. Run the desk on the machine that stays online (or the studio server)
wtp-remote                                  # http://<that-machine>:3000

# 2. On your phone: open the address, claim the desk with a PIN you choose,
#    then tap "Pair a computer" for a one-time code.

# 3. On the computer you want to steer
wtp-remote-agent --hub https://desk.example.com --code ABCD-2345 --name "Studio PC"
```

On Windows the same thing is one command from the repo, which sets up the venv and the agent
for you: `.\scripts\pair_remote_agent.ps1 -Hub https://desk.example.com -Code ABCD-2345`

To keep it running in the background, install it once as a logon task:

```powershell
.\scripts\install_remote_agent.ps1 -Hub https://desk.example.com -Code ABCD-2345
```

That bundles the agent into `%LOCALAPPDATA%\WTP_RemoteAgent`, installs it into its own virtual
environment, and registers the "WTP Remote Agent" scheduled task: it starts at every logon, runs
without a console window, and appends to `agent.log` in that folder. `-Status` shows the task,
the pairing and the last log lines; `-Uninstall [-Purge]` removes it. It runs in your desktop
session rather than as a Windows service because the actions use Windows UI Automation, which a
service in session 0 cannot reach.

The computer type you pick while pairing decides what it accepts (the same table as the
Atlas handoff below): servers only report `system.status`; the Windows PC can open the draft
list, a single draft by post ID, and DaVinci Resolve; the Mac mini can also open Final Cut
Pro. The agent saves its pairing to `~/.wtp-remote/agent.json`; `--once` runs a single poll.

**Safety:** outside an opted-in live desktop session the desk can only request actions
from that fixed catalog; live input is limited to the validated pointer, key, text,
preset-fill and captcha steps. Every computer holds its own revocable token (stored
hashed), the phone unlocks with a PIN stored PBKDF2-hashed, and each catalog request
shows up in the desk's activity log.

**Before you expose it to the internet:** put it behind HTTPS (reverse proxy or Tailscale),
claim it right after the first start, and use a long PIN.

## Development

### Atlas device handoff

`python -m wtp_operator.desktop_actions` accepts one JSON action on standard input and returns one JSON result. The Atlas integration should send local app actions to the selected computer's runner. No listener is started by this command.

| Target | Available actions |
| --- | --- |
| `windows` | `system.status`, `news.drafts.open`, `news.draft.open`, `editor.resolve.open` |
| `mac-mini` | `system.status`, `news.drafts.open`, `news.draft.open`, `editor.resolve.open`, `editor.final_cut.open` |
| `hermes-contabo` | `system.status` over the existing SSH alias, then the shared fleet registry if that alias is missing |
| `vast-production` | `system.status` verifies assigned instance `61836213` and its RTX 4090 |

### Shared SSH fleet

`wtp-operator fleet` reads the same `computers.json` registry as computer-use / wtpn-cua (`CUA_DATA`, or `CUA_COMPUTERS_FILE`). Hosts may be `mac`, `windows`, `linux`, or `android` / Termux (default port 8022). Authentication is key-based (`BatchMode=yes`); Unix clients reuse a connection with `ControlMaster=auto` and `ControlPersist=15m`.

```bash
wtp-operator fleet list
wtp-operator fleet test "Studio Mac"
wtp-operator fleet run "Mint Box" --approve -- uname -a
```

`fleet run` asks `approval.py` for confirmation and writes `core/audit.py`. Pass `--approve` for a non-interactive confirmation. The existing `hermes-contabo` and `vast-production` SSH aliases stay the first path for those Atlas targets.

The web desk reuses the same registry and multiplexed SSH transport. After you
unlock the desk, **SSH Fleet** lists each computer (OS, host, user, port) and
**SSH / Terminal** runs a command and shows stdout, stderr, exit code, and
timing. Windows hosts wrap the command in PowerShell; Termux uses bash on port
8022. When the hub is serverless or the registry / `ssh` binary is missing,
`GET /api/fleet` returns `available: false` with a reason instead of a 500.

Example request: `{"target":"windows","action":"news.draft.open","draft_id":42}`. The draft ID comes from WordPress. `launch_requested` means the operating system accepted the launch, which can still lead to a login screen. The runner exposes no purchase, publish, or render command. The live Atlas Desk tab still needs an authenticated integration that routes these actions to each device.

### Run Tests
```bash
pytest src/wtp_operator/tests -v
```

### Code Quality
```bash
ruff check src/wtp_operator
ruff format src/wtp_operator
mypy src/wtp_operator
```

### Project Structure
```
wtp-operator/
├── config/
│   └── config.yaml.example
├── scripts/
│   ├── launch_wtp_operator.ps1
│   └── launch_wtp_operator.bat
├── src/
│   └── wtp_operator/
│       ├── __init__.py
│       ├── cli.py              # CLI entry point
│       ├── gui.py              # Tkinter GUI
│       ├── demo.py             # Demo script
│       ├── core/
│       │   ├── models.py       # Pydantic models (strict schemas)
│       │   ├── config.py       # Config loader
│       │   ├── audit.py        # Audit logger
│       │   └── operator.py     # Main coordinator
│       ├── obs/
│       │   └── adapter.py      # OBS WebSocket v5 (Mock + Real)
│       ├── browser/
│       │   ├── adapter.py      # Playwright (Mock + Real + Fixture)
│       │   └── fixtures/
│       │       └── browser_fixture.html
│       ├── uia/
│       │   └── adapter.py      # pywinauto (Mock + Real + Fixture)
│       ├── planner/
│       │   └── __init__.py     # MockPlanner + OpenAICompatiblePlanner
│       ├── benchmarks/
│       │   └── runner.py       # 20 tasks × 3 iterations
│       └── tests/
│           └── test_core.py    # Unit + integration tests
└── pyproject.toml
```

## Requirements

- **Windows 10/11** (for GUI and UIA)
- **Python 3.12+**
- **OBS Studio 30+** with WebSocket v5 plugin (for live use)
- **Playwright Chromium** (auto-installed)
- **Optional**: llama.cpp or Hermes endpoint for AI planner

## License

MIT License — See LICENSE file for details.

## Support

- **Issues**: GitHub Issues
- **Documentation**: This README + inline code docs
- **Contact**: WTP News Team

---

**WTP News — Holding Power Accountable**

### Pair Linux Mint or a Mac for desktop control

This path uses the existing authenticated HTTPS desk and outbound agent connection.
It does not open a remote-desktop port on the computer. Use an owner-controlled
persistent hub with desktop support enabled (`WTP_REMOTE_DESKTOP=1`). Never paste
the desk PIN, integration token, or one-time pairing code into chat.

1. On the private WTP Operator desk, choose **Pair a computer**. Pick **Linux
   Mint (X11)** or **Mac mini**, give it a distinct name, and create a one-time code.
2. In a virtual environment in the intended, signed-in desktop session, install
   the reviewed WTP Operator build with `python -m pip install '.[desktop]'`.
3. From that desktop, run
   `wtp-remote-agent --hub https://YOUR-PRIVATE-DESK --prompt-code --enable-desktop`.
   Enter the code only on that computer. Linux requires a local unlocked
   Cinnamon X11 session; it does not use a separate RDP or Wayland session. On Mac,
   grant the launching app **Screen Recording** and **Accessibility** in macOS
   System Settings, then restart the agent if prompted. Do not bypass the prompts.
   Subsequent launches reuse the saved pairing without the code.
4. Select the paired device in Atlas Desk or Copilot via the same Newsroom hub.
   Test a picture, pointer, keystroke, then **Release control**, in a blank local
   document. Verify a separate session cannot take control at the same time.

Linux/macOS support manual screen, mouse, and keyboard. Voice/text requests use
the same natural-language operator as Windows for click, type, key, scroll,
preset-info fill and captcha steps, and fall back to the fixed catalog (status,
WordPress drafts, approved app launches) for anything else. They do not send
desktop audio. Locked/unsupported desktop sessions remain local.
Close the agent or revoke the paired device from the desk to remove access.
