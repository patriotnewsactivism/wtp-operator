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
by an instant no-model command or handed to the planner, and the actions run
one line at a time as they are produced.

```bash
# Instant commands run with no model and no network (dry-run by default)
wtp-operator skydive "scroll down"
wtp-operator skydive "type hello world"
wtp-operator skydive --interactive

# Anything the instant matcher does not recognise is reported for the planner
wtp-operator skydive "summarize my inbox"        # -> needs model

# Live execution injects real mouse/keyboard (Windows/macOS + the skydive extra)
pip install -e ".[skydive]"
wtp-operator skydive --live "scroll down"
```

What is wired today:

- **Instant commands** (`wtp_operator/skydive.py`) — `scroll`, `type`, `open`,
  `press`, `zoom`, `click`, and the `again` / `a little more` repeat window,
  matched in about a millisecond with no model (`SkydiveEngine`).
- **Streaming execution** — multi-line plans run one command per line as they
  arrive; an interrupt (Esc twice, or touching mouse/keyboard) stops the run
  between commands, never mid-action (`StreamRunner`).
- **Live executor** — freefall's act pipeline with the Esc-twice killswitch and
  held-key release (`FreefallActExecutor`). Dry-run on any OS; injects input on
  Windows (`WindowsBackend`) and macOS (`QuartzBackend`).
- **Change-gated screen capture** (`wtp_operator/skydive_capture.py`) — freefall's
  capture stack; a still screen produces no new frame, so the planner is only
  invoked when something changed (`ScreenCapture`). Needs the `skydive` extra.
- **Skydive session** (`SkydiveSession`) — ties capture + instant commands +
  streaming + executor into one loop, with a pluggable `Planner` hook for the
  `needs_model` path.

Still to wire for full Skydive parity: a concrete planner that emits freefall
command lines for the `needs_model` path (needs a model endpoint), microphone
input, and on-screen annotations.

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

**Secrets**: Never put passwords in config. Use environment variables:
- `WTP_OBS_PASSWORD` — OBS WebSocket password
- `WTP_OBS_REHEARSAL_PASSWORD` — Rehearsal OBS password
- `WTP_PLANNER_API_KEY` — Planner API key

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

The computer type you pick while pairing decides what it accepts (the same table as the
Atlas handoff below): servers only report `system.status`; the Windows PC can open the draft
list, a single draft by post ID, and DaVinci Resolve; the Mac mini can also open Final Cut
Pro. The agent saves its pairing to `~/.wtp-remote/agent.json`; `--once` runs a single poll.

**Safety:** the desk can only ever request actions from that fixed catalog, every computer
holds its own revocable token (stored hashed), the phone unlocks with a PIN stored
PBKDF2-hashed, and each request shows up in the desk's activity log.

**Before you expose it to the internet:** put it behind HTTPS (reverse proxy or Tailscale),
claim it right after the first start, and use a long PIN.

## Development

### Atlas device handoff

`python -m wtp_operator.desktop_actions` accepts one JSON action on standard input and returns one JSON result. The Atlas integration should send local app actions to the selected computer's runner. No listener is started by this command.

| Target | Available actions |
| --- | --- |
| `windows` | `system.status`, `news.drafts.open`, `news.draft.open`, `editor.resolve.open` |
| `mac-mini` | `system.status`, `news.drafts.open`, `news.draft.open`, `editor.resolve.open`, `editor.final_cut.open` |
| `hermes-contabo` | `system.status` over the existing SSH alias |
| `vast-production` | `system.status` verifies assigned instance `61836213` and its RTX 4090 |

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
