"""Small on-screen indicator for the operator's current action and speech."""
from __future__ import annotations

import tkinter as tk


class OperatorAvatar:
    def __init__(self, parent: tk.Tk, name: str):
        self.window = tk.Toplevel(parent)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.geometry(f"184x62+22+{max(0, parent.winfo_screenheight() - 145)}")
        canvas = self.canvas = tk.Canvas(self.window, bg="#162533", highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)
        canvas.create_oval(10, 9, 54, 53, fill="#8cf7fd", outline="")
        for x in (23, 41):
            canvas.create_oval(x - 2, 23, x + 2, 28, fill="#162533", outline="")
        self.mouth = canvas.create_oval(26, 35, 38, 38, fill="#162533", outline="")
        canvas.create_text(65, 21, text=name, anchor="w", fill="#eefcff", font=("Segoe UI", 11, "bold"))
        self.label = canvas.create_text(65, 41, text="", anchor="w", fill="#b7d2e1", font=("Segoe UI", 9))
        self.animation = None

    def show(self, status: str) -> None:
        self._stop_animation()
        self.canvas.itemconfigure(self.label, text=status)
        self.window.deiconify()
        if status == "Speaking":
            self._move_mouth(0)

    def _move_mouth(self, frame: int) -> None:
        height = (3, 8, 12, 6, 10, 4)[frame % 6]
        self.canvas.coords(self.mouth, 26, 37 - height / 2, 38, 37 + height / 2)
        self.animation = self.window.after(95, self._move_mouth, frame + 1)

    def _stop_animation(self) -> None:
        if self.animation is not None:
            self.window.after_cancel(self.animation)
            self.animation = None
        self.canvas.coords(self.mouth, 26, 35, 38, 38)

    def hide(self) -> None:
        self._stop_animation()
        self.window.withdraw()
