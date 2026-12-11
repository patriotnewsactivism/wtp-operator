"""
Tkinter GUI for WTP Operator Windows companion app.
Console with typed command box, push-to-talk, current target, proposed action, result, Undo, Stop.
"""
from __future__ import annotations

import asyncio
import threading
import sys
import os
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from datetime import datetime
from typing import Any
import queue

from loguru import logger

from wtp_operator.core.config import load_config, get_settings
from wtp_operator.core.operator import WTPOperator
from wtp_operator.core.models import ActionStatus
from wtp_operator.windows_voice import listen_once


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

    def __init__(self, root: tk.Tk):
        self.root = root
        mic = os.environ.get("WTP_OPERATOR_MIC", "").strip()
        self.root.title("WTP Operator - Voice Rehearsal" if mic and get_settings().app.demo_mode else "WTP Operator")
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
        self.voice_busy = False
        self.voice_results = queue.Queue()

        # Setup UI
        self._setup_styles()
        self._build_ui()
        self._bind_keys()

        # Initialize operator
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
        ttk.Label(ptt_frame, text="Ctrl+Shift+Space: listen for one cue", foreground=self.colors["muted"]).pack(side=tk.LEFT)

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
                self._update_status("connected", "Ready")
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

        command = self.cmd_entry.get().strip()
        if not command:
            return

        self.cmd_entry.delete(0, tk.END)
        self.is_processing = True
        self.send_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)

        self._log(f"> {command}", "accent")
        self._update_target("Processing...")
        self._update_action("Planning...")

        def cmd_done(future):
            try:
                result = future.result()
                self._handle_result(result)
            except Exception as e:
                self._log(f"Error: {e}", "error")
                self._update_result(f"Error: {e}")
            finally:
                self.is_processing = False
                self.send_btn.config(state=tk.NORMAL)
                self.stop_btn.config(state=tk.DISABLED)
                self._update_undo_button()

        future = self.async_tk.run_coro(self.operator.execute_command(command))
        future.add_done_callback(cmd_done)

    def _stop_execution(self):
        """Stop current execution."""
        if self.operator and self.operator.cancel():
            self._log("Cancellation requested", "warning")
            self._update_action("Cancelling...")
        else:
            self._log("Nothing to cancel", "muted")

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
                self._update_result("Success")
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
        if sys.platform != "win32" or self.voice_busy or self.is_processing or not self.operator_ready:
            return "break"
        self.voice_busy = True
        self.voice_btn.config(state=tk.DISABLED)
        self._draw_mic_icon(True)
        mic = os.environ.get("WTP_OPERATOR_MIC", "").strip() or "Windows default mic"
        self._log(f"Listening for one studio cue on {mic}...", "info")

        def worker():
            try:
                self.voice_results.put((listen_once(), None))
            except (RuntimeError, OSError) as exc:
                self.voice_results.put(("", str(exc)))
            except Exception:
                self.voice_results.put(("", "The local microphone check timed out."))

        threading.Thread(target=worker, daemon=True).start()
        return "break"

    def _update_loop(self):
        """Periodic UI updates."""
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
                if self.cmd_entry.get().strip():
                    self._log(f"Heard: {cue}. Your typed command was left unchanged.", "info")
                else:
                    self.cmd_entry.insert(0, cue)
                    self.cmd_entry.focus()
                    self._log(f"Heard: {cue}. Press Enter to run.", "success")
            else:
                self._log("No clear cue heard. Try again.", "warning")
        if self.operator_ready and self.operator:
            # Check for external preview changes
            if hasattr(self.operator.obs, '_preview_changed_externally') and self.operator.obs._preview_changed_externally:
                self._log("⚠ Preview changed externally!", "warning")
                self.operator.obs._preview_changed_externally = False

        self.root.after(500, self._update_loop)

    def _on_close(self):
        """Handle window close."""
        self._log("Shutting down...", "info")

        def shutdown_done(future):
            self.async_tk.stop_loop()
            self.root.destroy()

        if self.operator:
            future = self.async_tk.run_coro(self.operator.shutdown())
            future.add_done_callback(shutdown_done)
        else:
            self.async_tk.stop_loop()
            self.root.destroy()


def main():
    """Main entry point for GUI."""
    # Load config early
    load_config()

    root = tk.Tk()
    app = WTPGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()