"""
Tkinter GUI for WTP Operator Windows companion app.
Console with typed command box, push-to-talk, current target, proposed action, result, Undo, Stop.
"""
from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import CancelledError
import threading
import sys
import os
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from datetime import datetime
from typing import Any
import queue
import subprocess
from pathlib import Path

from loguru import logger

from wtp_operator.core.config import get_settings
from wtp_operator.core.operator import WTPOperator
from wtp_operator.core.models import ActionStatus
from wtp_operator.avatar import OperatorAvatar
from wtp_operator.windows_voice import listen_once, speak_feedback


def open_obs_studio() -> str:
    """Open the installed OBS app without sending any OBS control commands."""
    if sys.platform != "win32":
        raise RuntimeError("This OBS shortcut is available on Windows.")
    import psutil

    for process in psutil.process_iter(["name"]):
        if (process.info["name"] or "").casefold() == "obs64.exe":
            return "OBS Studio is already running."

    roots = (os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles"))
    for root in roots:
        if not root:
            continue
        exe = Path(root) / "obs-studio" / "bin" / "64bit" / "obs64.exe"
        if exe.is_file():
            subprocess.Popen([str(exe)], cwd=str(exe.parent))
            return "Opening OBS Studio. No stream or recording was started."
    raise FileNotFoundError("OBS Studio was not found in Program Files.")


class AsyncTkinter:
    """Helper to run async operations in Tkinter."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.loop = None
        self.thread = None
        self._queue = queue.Queue()

    def start_loop(self):
        """Start asyncio loop in background thread."""
        def run_loop():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.run_forever()

        self.thread = threading.Thread(target=run_loop, daemon=True)
        self.thread.start()
        # Wait for loop to be ready
        while self.loop is None:
            pass

    def stop_loop(self):
        """Stop asyncio loop."""
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)
            if self.thread:
                self.thread.join(timeout=2)

    def run_coro(self, coro):
        """Run coroutine in background loop, return future."""
        if not self.loop:
            raise RuntimeError("Loop not started")
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def schedule_ui(self, callback):
        """Schedule UI update on main thread."""
        self.root.after(0, callback)


class WTPGUI:
    """Main GUI application."""

    def __init__(self, root: tk.Tk, *, desktop: bool = False, listen: bool = False, command: str = ""):
        self.root = root
        self.desktop = None
        if desktop and sys.platform == "win32":
            from wtp_operator.desktop_control import DesktopCommands

            self.desktop = DesktopCommands()
        self.desktop_task = None
        mic = os.environ.get("WTP_OPERATOR_MIC", "").strip()
        self.root.title("WTP Operator - Voice Rehearsal" if mic and get_settings().app.demo_mode else "WTP Operator")
        if desktop:
            self.root.title("WTP Operator - Desktop")
        self.avatar = OperatorAvatar(root, "Atlas") if desktop else None
        self.speaking_done = threading.Event()
        self.speaking = False
        self.root.geometry("900x700")
        self.root.minsize(800, 600)

        # Theme colors (WTP News palette)
        self.colors = {
            "bg": "#12151F",
            "fg": "#E8E8E8",
            "accent": "#C9A227",
            "accent_dark": "#B8921A",
            "card": "#1A1E2A",
            "border": "#2A2F3E",
            "success": "#4ADE80",
            "warning": "#FBBF24",
            "error": "#F87171",
            "muted": "#888888",
        }

        self.root.configure(bg=self.colors["bg"])

        # Async runner
        self.async_tk = AsyncTkinter(root)
        self.async_tk.start_loop()

        # Operator
        self.operator: WTPOperator | None = None
        self.operator_ready = False

        # State
        self.current_target = "—"
        self.proposed_action = "—"
        self.last_result = "—"
        self.can_undo_flag = False
        self.is_processing = False
        self.command_future = None
        self.closing = False
        self.voice_busy = False
        self.voice_results = queue.Queue()

        # Setup UI
        self._setup_styles()
        self._build_ui()
        self._bind_keys()

        # Initialize operator
        if self.desktop:
            self.operator_ready = True
            self._update_status("connected", "Desktop ready")
            self.cmd_entry.focus()
            if listen:
                self.root.after(650, self._on_push_to_talk)
            elif command:
                self.root.after(0, lambda: self._submit_command(command))
        else:
            self._init_operator()

        # Periodic updates
        self._update_loop()

    def _setup_styles(self):
        """Configure ttk styles."""
        style = ttk.Style()
        style.theme_use("clam")

        # Configure colors
        style.configure(".", background=self.colors["bg"], foreground=self.colors["fg"], font=("Segoe UI", 10))
        style.configure("TFrame", background=self.colors["bg"])
        style.configure("TLabel", background=self.colors["bg"], foreground=self.colors["fg"])
        style.configure("TButton", font=("Segoe UI", 10, "bold"), padding=8)
        style.configure("Accent.TButton", background=self.colors["accent"], foreground=self.colors["bg"])
        style.map("Accent.TButton", background=[("active", self.colors["accent_dark"])])
        style.configure("Danger.TButton", background=self.colors["error"], foreground="white")
        style.configure("Secondary.TButton", background=self.colors["card"], foreground=self.colors["fg"])
        style.configure("TEntry", fieldbackground=self.colors["card"], foreground=self.colors["fg"], bordercolor=self.colors["border"])
        style.configure("TLabelFrame", background=self.colors["bg"], foreground=self.colors["accent"])
        style.configure("TLabelFrame.Label", background=self.colors["bg"], foreground=self.colors["accent"], font=("Segoe UI", 10, "bold"))

    def _build_ui(self):
        """Build the main UI layout."""
        # Main container
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        # Title bar
        title_frame = ttk.Frame(main)
        title_frame.pack(fill=tk.X, pady=(0, 12))

        ttk.Label(title_frame, text="WTP OPERATOR", font=("Segoe UI", 18, "bold"), foreground=self.colors["accent"]).pack(side=tk.LEFT)
        ttk.Label(title_frame, text="We The People News Studio", font=("Segoe UI", 10), foreground=self.colors["muted"]).pack(side=tk.LEFT, padx=(12, 0), pady=(6, 0))

        # Status indicators
        status_frame = ttk.Frame(title_frame)
        status_frame.pack(side=tk.RIGHT)

        self.status_indicator = tk.Canvas(status_frame, width=12, height=12, bg=self.colors["bg"], highlightthickness=0)
        self.status_indicator.pack(side=tk.LEFT, padx=(0, 8))
        self._draw_status_circle("disconnected")

        self.status_label = ttk.Label(status_frame, text="Initializing...", foreground=self.colors["muted"])
        self.status_label.pack(side=tk.LEFT)

        # Paned window for resizable sections
        paned = ttk.PanedWindow(main, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Top section: Command input + status cards
        top_frame = ttk.Frame(paned)
        paned.add(top_frame, weight=1)

        # Command input area
        cmd_frame = ttk.LabelFrame(top_frame, text="Command", padding=8)
        cmd_frame.pack(fill=tk.X, pady=(0, 8))

        # Command entry with send button
        entry_frame = ttk.Frame(cmd_frame)
        entry_frame.pack(fill=tk.X)

        self.cmd_entry = ttk.Entry(entry_frame, font=("Consolas", 11))
        self.cmd_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.cmd_entry.bind("<Return>", lambda e: self._send_command())

        self.send_btn = ttk.Button(entry_frame, text="Send", style="Accent.TButton", command=self._send_command)
        self.send_btn.pack(side=tk.LEFT)

        self.stop_btn = ttk.Button(entry_frame, text="Stop", style="Danger.TButton", command=self._stop_execution, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(8, 0))

        # Status cards row
        cards_frame = ttk.Frame(top_frame)
        cards_frame.pack(fill=tk.X, pady=(0, 8))

        # Current Target card
        self.target_card = self._make_card(cards_frame, "CURRENT TARGET", "—")
        self.target_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))

        # Proposed Action card
        self.action_card = self._make_card(cards_frame, "PROPOSED ACTION", "—")
        self.action_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4)

        # Result card
        self.result_card = self._make_card(cards_frame, "RESULT", "—")
        self.result_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))

        # Undo/Redo buttons
        undo_frame = ttk.Frame(top_frame)
        undo_frame.pack(fill=tk.X, pady=(0, 8))

        self.undo_btn = ttk.Button(undo_frame, text="↶ Undo", style="Secondary.TButton", command=self._do_undo, state=tk.DISABLED)
        self.undo_btn.pack(side=tk.LEFT)

        self.clear_btn = ttk.Button(undo_frame, text="Clear Log", style="Secondary.TButton", command=self._clear_log)
        self.clear_btn.pack(side=tk.RIGHT)

        # Bottom section: Log/Output
        bottom_frame = ttk.Frame(paned)
        paned.add(bottom_frame, weight=2)

        log_frame = ttk.LabelFrame(bottom_frame, text="Activity Log", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            height=10,
            bg=self.colors["card"],
            fg=self.colors["fg"],
            insertbackground=self.colors["fg"],
            font=("Consolas", 9),
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=self.colors["border"],
            state=tk.DISABLED,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # Configure log tags
        self.log_text.tag_config("info", foreground=self.colors["fg"])
        self.log_text.tag_config("success", foreground=self.colors["success"])
        self.log_text.tag_config("warning", foreground=self.colors["warning"])
        self.log_text.tag_config("error", foreground=self.colors["error"])
        self.log_text.tag_config("muted", foreground=self.colors["muted"])
        self.log_text.tag_config("accent", foreground=self.colors["accent"])
        self.log_text.tag_config("timestamp", foreground=self.colors["muted"])

        # Push-to-talk indicator
        ptt_frame = ttk.Frame(main)
        ptt_frame.pack(fill=tk.X, pady=(8, 0))

        self.ptt_indicator = tk.Canvas(ptt_frame, width=20, height=20, bg=self.colors["bg"], highlightthickness=0)
        self.ptt_indicator.pack(side=tk.LEFT, padx=(0, 8))
        self._draw_mic_icon(False)

        self.voice_btn = ttk.Button(ptt_frame, text="Listen", command=self._on_push_to_talk)
        self.voice_btn.pack(side=tk.LEFT, padx=(0, 8))
        if sys.platform != "win32":
            self.voice_btn.config(state=tk.DISABLED)
        ttk.Label(ptt_frame, text="Ctrl+Shift+Space to listen", foreground=self.colors["muted"]).pack(side=tk.LEFT)
        if self.desktop:
            self.dictation = tk.BooleanVar()
            ttk.Checkbutton(ptt_frame, text="Type into previous app", variable=self.dictation).pack(side=tk.RIGHT)

    def _make_card(self, parent, title, initial_value):
        """Create a status card."""
        frame = ttk.LabelFrame(parent, text=title, padding=10)
        label = ttk.Label(frame, text=initial_value, font=("Consolas", 10), foreground=self.colors["fg"], wraplength=250)
        label.pack(fill=tk.BOTH, expand=True)
        frame.value_label = label
        return frame

    def _draw_status_circle(self, state: str):
        """Draw connection status indicator."""
        self.status_indicator.delete("all")
        colors = {
            "connected": self.colors["success"],
            "connecting": self.colors["warning"],
            "disconnected": self.colors["muted"],
            "error": self.colors["error"],
        }
        color = colors.get(state, self.colors["muted"])
        self.status_indicator.create_oval(2, 2, 10, 10, fill=color, outline="")

    def _draw_mic_icon(self, active: bool):
        """Draw microphone icon."""
        self.ptt_indicator.delete("all")
        color = self.colors["accent"] if active else self.colors["muted"]
        # Simple mic shape
        self.ptt_indicator.create_rectangle(8, 4, 12, 14, fill=color, outline="")
        self.ptt_indicator.create_oval(4, 12, 16, 18, fill=color, outline="")

    def _bind_keys(self):
        """Bind keyboard shortcuts."""
        self.root.bind("<Control-Shift-space>", self._on_push_to_talk)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _init_operator(self):
        """Initialize operator in background."""
        self._log("Initializing WTP Operator...", "info")

        def init_done(future):
            try:
                self.operator = future.result()
                self.operator_ready = True
                if self.operator.demo_mode:
                    self._update_status("connected", "Demo")
                elif self.operator.obs and self.operator.obs.connected:
                    self._update_status("connected", "OBS dry run" if self.operator.dry_run else "OBS connected")
                else:
                    self._update_status("error", "OBS disconnected")
                self._log("WTP Operator ready", "success")
                self.send_btn.config(state=tk.NORMAL)
                self.cmd_entry.focus()
            except Exception as e:
                self._update_status("error", f"Error: {e}")
                self._log(f"Initialization failed: {e}", "error")
                messagebox.showerror("Initialization Error", str(e))

        future = self.async_tk.run_coro(self._async_init())
        future.add_done_callback(init_done)

    async def _async_init(self):
        """Async initialization."""
        settings = get_settings()
        op = WTPOperator(demo_mode=settings.app.demo_mode)
        await op.initialize()
        return op

    def _send_command(self):
        """Send command to operator."""
        if not self.operator_ready or self.is_processing:
            return

        command = self.cmd_entry.get()
        if not command.strip():
            return

        self.cmd_entry.delete(0, tk.END)
        self._submit_command(command, literal=bool(self.desktop and self.dictation.get()))

    def _submit_command(self, command: str, *, literal: bool = False):
        if not self.operator_ready or self.is_processing or self.closing:
            return
        if not literal and " ".join(command.casefold().split()) in {
            "open obs", "open obs studio", "launch obs", "launch obs studio"
        }:
            self._log(f"> {command}", "accent")
            self._update_target("This PC")
            self._update_action("Open OBS Studio")
            try:
                result = open_obs_studio()
            except (OSError, RuntimeError) as exc:
                self._update_result(str(exc))
                self._log(str(exc), "error")
            else:
                self._update_result(result)
                self._log(result, "success")
            return
        self.is_processing = True
        self.send_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)

        if not self.desktop:
            self._log(f"> {command}", "accent")
        self._update_target("Processing...")
        self._update_action("Planning...")
        if self.avatar:
            self.avatar.show("Working")
        if literal:
            self.root.iconify()

        def cmd_done(future):
            try:
                result = future.result()
                if self.desktop:
                    self._update_target("This PC")
                    self._update_action("Complete")
                    self._update_result(result)
                    self._log(result, "success")
                else:
                    self._handle_result(result)
            except CancelledError:
                self._update_result("Stopped")
            except Exception as e:
                self._log(f"Error: {e}", "error")
                self._update_result(f"Error: {e}")
            finally:
                if self.avatar and not self.speaking:
                    self.avatar.hide()
                self.is_processing = False
                self.send_btn.config(state=tk.NORMAL)
                self.stop_btn.config(state=tk.DISABLED)
                self._update_undo_button()

        task = self._run_desktop(command, literal) if self.desktop else self.operator.execute_command(command)
        self.command_future = self.async_tk.run_coro(task)
        self.command_future.add_done_callback(
            lambda future: self.async_tk.schedule_ui(lambda: cmd_done(future)) if not self.closing else None
        )

    async def _run_desktop(self, command: str, literal: bool) -> str:
        self.desktop_task = asyncio.current_task()

        async def progress(message):
            self.async_tk.schedule_ui(lambda: self._update_action(message))

        async def approve(question):
            loop = asyncio.get_running_loop()
            answer = loop.create_future()

            def settle(value):
                if not answer.done():
                    answer.set_result(value)

            def ask():
                if not self.closing:
                    allowed = messagebox.askyesno("Confirm desktop action", question, parent=self.root)
                    loop.call_soon_threadsafe(settle, allowed)

            self.async_tk.schedule_ui(ask)
            return await answer

        async def restore_focus(window):
            self.desktop.desktop.change_window("switch to", window)
            for _ in range(10):
                if self.desktop.desktop.foreground() == window:
                    return
                await asyncio.sleep(0.1)

        try:
            if literal:
                await asyncio.sleep(0.4)
                self.desktop.desktop.type_text(command)
                return "Text sent to the active app."
            return await self.desktop.run(command, progress, approve, restore_focus)
        finally:
            self.desktop_task = None

    def _stop_execution(self):
        """Stop current execution."""
        if self.desktop and self.is_processing:
            self._update_action("Cancelling…")
            self.async_tk.loop.call_soon_threadsafe(self._cancel_desktop)
        elif self.operator and self.operator.cancel():
            self._log("Cancellation requested", "warning")
            self._update_action("Cancelling...")
        else:
            self._log("Nothing to cancel", "muted")

    def _cancel_desktop(self):
        if self.desktop_task:
            self.desktop_task.cancel()

    def _do_undo(self):
        """Perform undo."""
        if not self.operator or not self.operator.can_undo():
            return

        self._log("Undoing last preview change...", "info")

        def undo_done(future):
            try:
                result = future.result()
                if result:
                    self._log(f"Undo successful: {result.observed_state}", "success")
                    self._update_result(f"Undo: {result.observed_state.get('preview_scene', 'done')}")
                else:
                    self._log("Undo not available", "warning")
            except Exception as e:
                self._log(f"Undo failed: {e}", "error")
            finally:
                self._update_undo_button()

        future = self.async_tk.run_coro(self.operator.undo_last())
        future.add_done_callback(undo_done)

    def _handle_result(self, result):
        """Handle command execution result."""
        if result.metadata.get("error"):
            self._log(f"Error: {result.metadata['error']}", "error")
            self._update_result(f"Error: {result.metadata['error']}")
            return

        self._log(f"Run {result.run_id[:12]} completed", "success")

        for i, action in enumerate(result.actions):
            status = action.status.value
            color = {"success": "success", "failed": "error", "blocked": "warning"}.get(status, "info")
            self._log(f"  {i+1}. {action.kind.value} → {status}", color)

        # Show final result
        if result.actions:
            last_action = result.actions[-1]
            if last_action.status == ActionStatus.SUCCESS:
                observed = last_action.result or {}
                if "program_scene" in observed:
                    self._update_target("OBS")
                    self._update_action("Read studio status")
                    self._update_result(f"Program: {observed['program_scene']}\nPreview: {observed.get('preview_scene') or '—'}")
                    self._log(f"Program: {observed['program_scene']}")
                    self._log(f"Preview: {observed.get('preview_scene') or '—'}")
                elif observed.get("dry_run"):
                    self._update_result("Dry run")
                else:
                    self._update_result(observed.get("preview_scene") or "Success")
            else:
                self._update_result(f"Failed: {last_action.error}")

        self._update_undo_button()

    def _update_status(self, state: str, text: str):
        """Update connection status."""
        self._draw_status_circle(state)
        self.status_label.config(text=text)

    def _update_target(self, text: str):
        """Update current target display."""
        self.current_target = text
        self.target_card.value_label.config(text=text)

    def _update_action(self, text: str):
        """Update proposed action display."""
        self.proposed_action = text
        self.action_card.value_label.config(text=text)

    def _update_result(self, text: str):
        """Update result display."""
        self.last_result = text
        self.result_card.value_label.config(text=text)

    def _update_undo_button(self):
        """Update undo button state."""
        if self.operator and self.operator.can_undo():
            self.undo_btn.config(state=tk.NORMAL)
        else:
            self.undo_btn.config(state=tk.DISABLED)

    def _log(self, message: str, level: str = "info"):
        """Add message to log."""
        timestamp = datetime.now().strftime("%H:%M:%S")

        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"[{timestamp}] ", "timestamp")
        self.log_text.insert(tk.END, f"{message}\n", level)
        self.log_text.config(state=tk.DISABLED)
        self.log_text.see(tk.END)

    def _clear_log(self):
        """Clear the log."""
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete(1.0, tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _on_push_to_talk(self, event=None):
        """Start one bounded listening session, without sending an action."""
        if sys.platform != "win32" or self.voice_busy or self.speaking or self.is_processing or not self.operator_ready:
            return "break"
        self.voice_busy = True
        self.voice_btn.config(state=tk.DISABLED)
        self._draw_mic_icon(True)
        mic = os.environ.get("WTP_OPERATOR_MIC", "").strip() or "Windows default mic"
        self._log(f"Listening on {mic}. Speak now.", "info")
        if self.desktop:
            self.root.bell()

        def worker():
            try:
                self.voice_results.put((listen_once(desktop=self.desktop is not None), None))
            except (RuntimeError, OSError) as exc:
                self.voice_results.put(("", str(exc)))
            except Exception:
                self.voice_results.put(("", "The local microphone check timed out."))

        threading.Thread(target=worker, daemon=True).start()
        return "break"

    def _speak_status(self, message: str) -> None:
        if not self.avatar or not get_settings().voice.tts_enabled or self.voice_busy:
            return
        self.speaking = True
        self.speaking_done.clear()
        self.avatar.show("Speaking")

        def speak():
            try:
                speak_feedback(message)
            except Exception:
                logger.warning("Windows speech feedback was unavailable")
            finally:
                self.speaking_done.set()

        threading.Thread(target=speak, daemon=True).start()

    def _update_loop(self):
        """Periodic UI updates."""
        if self.speaking and self.speaking_done.is_set():
            self.speaking = False
            if self.avatar and not self.is_processing:
                self.avatar.hide()
        try:
            cue, error = self.voice_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.voice_busy = False
            self.voice_btn.config(state=tk.NORMAL)
            self._draw_mic_icon(False)
            if error:
                self._log(error, "warning")
            elif cue:
                self.cmd_entry.delete(0, tk.END)
                self.cmd_entry.insert(0, cue)
                self.cmd_entry.focus()
                self._update_action("Review the transcript and press Enter.")
            else:
                self._log("No clear cue heard. Try again.", "warning")
        if self.operator_ready and self.operator:
            self._update_undo_button()

        self.root.after(500, self._update_loop)

    def _on_close(self):
        """Handle window close."""
        if self.closing:
            return
        self.closing = True
        self._log("Shutting down...", "info")

        def finish_shutdown():
            self.async_tk.stop_loop()
            self.root.destroy()

        if self.desktop or self.operator:
            task = self._close_desktop() if self.desktop else self.operator.shutdown()
            future = self.async_tk.run_coro(task)
            future.add_done_callback(lambda _: self.async_tk.schedule_ui(finish_shutdown))
        else:
            finish_shutdown()

    async def _close_desktop(self):
        if self.desktop_task:
            task = self.desktop_task
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.desktop.close()


def main():
    """Main entry point for GUI."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", action="store_true", help="Open the desktop workflow interface")
    startup = parser.add_mutually_exclusive_group()
    startup.add_argument("--listen", action="store_true", help="Listen for one desktop command on startup")
    startup.add_argument("--command", default="", help="Run one typed desktop command on startup")
    args = parser.parse_args()

    root = tk.Tk()
    WTPGUI(root, desktop=bool(args.desktop or args.listen or args.command), listen=args.listen, command=args.command)
    root.mainloop()


if __name__ == "__main__":
    main()
