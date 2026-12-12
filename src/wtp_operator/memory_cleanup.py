"""Review inactive Windows apps and request normal window closure."""
from __future__ import annotations

import asyncio
import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass

import psutil

MIB = 1024 ** 2
WM_CLOSE = 0x0010

# Shell, remote access, studio and console hosts can be working even while idle.
PROTECTED = {
    "applicationframehost", "explorer", "shellexperiencehost", "searchhost", "textinputhost",
    "startmenuexperiencehost", "systemsettings", "securityhealthsystray", "taskhostw",
    "windowssecurity", "credentialuibroker", "lockapp", "logonui", "dwm", "winlogon",
    "conhost", "windowsterminal", "powershell", "pwsh", "cmd", "python", "pythonw",
    "cua-driver", "chatgpt", "codex", "hermes", "tailscale", "tailscale-ipn", "mstsc",
    "obs64", "obs32", "resolve", "nvidia broadcast", "premiere pro", "adobe premiere pro",
    "chrome", "msedge", "firefox", "brave", "opera", "vivaldi",
}


@dataclass(frozen=True)
class App:
    pid: int
    started: float
    name: str
    windows: tuple[int, ...]
    minimized: bool
    memory: int
    cpu: float
    writes: int

    @property
    def label(self) -> str:
        state = "minimized" if self.minimized else "in background"
        return f"{self.name} · {round(self.memory / MIB)} MB · {state} · {len(self.windows)} window(s)"

    def quiet_since(self, earlier: App) -> bool:
        return (
            self.pid == earlier.pid and self.started == earlier.started
            and self.name == earlier.name and self.windows == earlier.windows
            and self.minimized == earlier.minimized
            and 0 <= self.cpu - earlier.cpu <= 0.1
            and self.writes == earlier.writes
        )


def available() -> int:
    return psutil.virtual_memory().available


def describe(memory: int) -> str:
    return f"{memory / (1024 * MIB):.2f} GB available"


def window_pid(api, window: int) -> int:
    pid = wt.DWORD()
    api.GetWindowThreadProcessId(wt.HWND(window), ct.byref(pid))
    return pid.value


def snapshot(desktop) -> dict[int, App]:
    desktop.require_ready()
    api = desktop.api
    windows: dict[int, list[int]] = {}
    excluded = {os.getpid(), window_pid(api, desktop.foreground())}
    user = psutil.Process().username()

    @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def collect(window, _):
        if not api.IsWindowVisible(window):
            return True
        pid = window_pid(api, window)
        if pid in excluded:
            return True
        if api.GetWindow(wt.HWND(window), 4):  # Owned windows include save prompts.
            if desktop.title(window):
                excluded.add(pid)
        elif desktop.title(window):
            windows.setdefault(pid, []).append(window)
        return True

    if not api.EnumWindows(collect, 0):
        raise RuntimeError("Windows could not list open apps.")
    apps = {}
    for pid, handles in windows.items():
        if pid in excluded:
            continue
        try:
            process = psutil.Process(pid)
            name = process.name().removesuffix(".exe")
            if name.casefold() in PROTECTED or process.username() != user:
                continue
            # Include renderer processes belonging to the same application.
            group = [process] + [
                child for child in process.children(recursive=True)
                if child.name() == process.name()
            ]
            apps[pid] = App(
                pid, process.create_time(), name, tuple(sorted(handles)),
                all(api.IsIconic(window) for window in handles),
                sum(member.memory_info().rss for member in group),
                sum(sum(member.cpu_times()[:2]) for member in group),
                sum(member.io_counters().write_bytes for member in group),
            )
        except (psutil.Error, OSError):
            continue
    return apps


async def candidates(desktop) -> list[App]:
    first = await asyncio.to_thread(snapshot, desktop)
    await asyncio.sleep(2)
    second = await asyncio.to_thread(snapshot, desktop)
    quiet = [app for pid, app in second.items() if pid in first and app.quiet_since(first[pid])]
    return sorted(quiet, key=lambda app: app.memory, reverse=True)[:12]


def request_close(desktop, app: App) -> bool:
    desktop.require_ready()
    api = desktop.api
    for window in app.windows:
        if (
            window_pid(api, desktop.foreground()) == app.pid
            or window_pid(api, window) != app.pid
            or not api.IsWindowEnabled(wt.HWND(window))
            or not api.PostMessageW(wt.HWND(window), WM_CLOSE, 0, 0)
        ):
            return False
    return True


async def cleanup(desktop, progress, approve) -> str:
    await progress(f"{describe(available())}. Checking background apps for activity…")
    apps = await candidates(desktop)
    if not apps:
        return f"{describe(available())}. No quiet background apps eligible to close."
    selected = []
    for index, app in enumerate(apps):
        prompt = f"Close {app.label}? ({index + 1} of {len(apps)}) Windows may ask you to save."
        if await approve(prompt):
            selected.append(index)
    if not selected:
        return f"Kept all apps open. {describe(available())}."

    await progress("Rechecking selected apps before closing…")
    fresh = {item.pid: item for item in await candidates(desktop)}
    before = available()
    requested = []
    skipped = []
    for index, app in enumerate(apps):
        if index not in selected:
            continue
        current = fresh.get(app.pid)
        if (current and current.started == app.started and current.name == app.name
                and current.windows == app.windows and current.minimized == app.minimized
                and request_close(desktop, current)):
            requested.append(app)
        else:
            skipped.append(app.name)

    pending = requested.copy()
    for _ in range(20):
        if not pending:
            break
        await asyncio.sleep(0.2)
        pending = [app for app in pending if any(
            window_pid(desktop.api, window) == app.pid for window in app.windows
        )]
    after = available()
    messages = [f"{describe(after)} ({(after - before) / MIB:+.0f} MB during cleanup)."]
    closed = [app.name for app in requested if app not in pending]
    if closed:
        messages.append(f"Closed windows for {', '.join(closed)}.")
    if pending:
        messages.append(f"Still open: {', '.join(app.name for app in pending)}. Check for save prompts.")
    if skipped:
        messages.append(f"Skipped changed or busy apps: {', '.join(skipped)}.")
    return " ".join(messages)
