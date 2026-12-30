"""Animated Chao Transporter canvas (~30 FPS) and transfer confirmation dialog."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk
from typing import Callable

from ..art_loader import ArtPackLoader, draw_minimal_silhouette, draw_sparkle_overlay
from ..model import CanonicalChao

FRAME_MS = 33  # ~30 FPS
WARP_DURATION_FRAMES = 24  # ~0.8s


class TransporterPad(ttk.Frame):
    """Animated Transporter pad showing an idling Chao/Egg and 0.8s warp beam effect."""

    def __init__(
        self,
        parent: tk.Widget,
        art_loader: ArtPackLoader,
        width: int = 310,
        height: int = 132,
    ) -> None:
        super().__init__(parent, style="Card.TFrame", padding=6)
        self._art = art_loader
        self._pad_w = width
        self._pad_h = height
        self._chao: CanonicalChao | None = None
        self._tick = 0
        self._warp_frame = 0
        self._warp_dir = 1  # +1 left-to-right, -1 right-to-left
        self._warp_cb: Callable[[], None] | None = None
        self._drop_hover = False
        self._after_id: str | None = None
        self._destroyed = False

        self.canvas = tk.Canvas(
            self,
            width=width,
            height=height,
            bg="#0F172A",
            highlightthickness=2,
            highlightbackground="#38BDF8",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.bind("<Destroy>", self._on_destroy)
        self._schedule_next()

    def set_chao(self, chao: CanonicalChao | None) -> None:
        self._chao = chao
        self._render()

    def set_drop_hover(self, active: bool) -> None:
        if self._drop_hover != active:
            self._drop_hover = active
            self.canvas.config(highlightbackground="#4ADE80" if active else "#38BDF8")
            self._render()

    def play_warp(self, direction: str = "right", on_done: Callable[[], None] | None = None) -> None:
        """Start a smooth ~0.8s warp beam animation across the transporter pad."""
        self._warp_dir = 1 if direction == "right" else -1
        self._warp_frame = WARP_DURATION_FRAMES
        self._warp_cb = on_done

    def cancel_timers(self) -> None:
        self._destroyed = True
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self.cancel_timers()

    def _schedule_next(self) -> None:
        if self._destroyed:
            return
        try:
            self._render()
            self._tick += 1
            if self._warp_frame > 0:
                self._warp_frame -= 1
                if self._warp_frame == 0 and self._warp_cb is not None:
                    cb = self._warp_cb
                    self._warp_cb = None
                    cb()
            self._after_id = self.after(FRAME_MS, self._schedule_next)
        except tk.TclError:
            self._destroyed = True
            self._after_id = None

    def _render(self) -> None:
        c = self.canvas
        c.delete("all")
        w = max(self._pad_w, int(c.winfo_width() or self._pad_w))
        h = max(self._pad_h, int(c.winfo_height() or self._pad_h))
        cx = w / 2.0
        cy = h / 2.0 - 4.0

        # Background glow pad rings (widened so labels never touch the ring border)
        pulse = 0.5 + 0.5 * math.sin(self._tick * 0.14)
        pad_col = "#1E3A8A" if not self._drop_hover else "#14532D"
        ring_col = "#38BDF8" if not self._drop_hover else "#4ADE80"
        c.create_oval(cx - 76, h - 30, cx + 76, h - 6, fill=pad_col, outline=ring_col, width=2)
        c.create_oval(
            cx - 58 - pulse * 4,
            h - 25,
            cx + 58 + pulse * 4,
            h - 11,
            outline="#7DD3FC" if not self._drop_hover else "#86EFAC",
            width=1,
        )

        # Ambient starfield pips
        for i in range(6):
            sx = (i * 53 + (self._tick // 2) * (1 if i % 2 == 0 else -1)) % w
            sy = 14 + (i * 19) % max(24, h - 42)
            c.create_oval(sx, sy, sx + 2, sy + 2, fill="#BAE6FD", outline="")

        # Draw Chao or Egg idling gently
        bob_y = math.sin(self._tick * 0.18) * 3.5
        if self._chao is not None:
            frames = self._art.get_frames(self._chao)
            if self._warp_frame > 0:
                progress = 1.0 - (self._warp_frame / WARP_DURATION_FRAMES)
                # Beam sweeps vertically while Chao fades upward into light
                beam_alpha_w = 24 + math.sin(progress * math.pi) * 34
                c.create_rectangle(
                    cx - beam_alpha_w / 2,
                    0,
                    cx + beam_alpha_w / 2,
                    h - 16,
                    fill="#38BDF8",
                    outline="#E0F2FE",
                    width=1,
                )
                travel_x = cx + (progress - 0.5) * (w * 0.72) * self._warp_dir
                travel_y = cy - math.sin(progress * math.pi) * 18
                if progress < 0.85:
                    if frames:
                        img = frames[(self._tick // 6) % len(frames)]
                        c.create_image(travel_x, travel_y, image=img)
                    else:
                        draw_minimal_silhouette(c, travel_x, travel_y, self._chao, size=66, bob_y=0.0)
                arrow = ">>> WARPING >>>" if self._warp_dir > 0 else "<<< WARPING <<<"
                c.create_text(cx, 14, text=arrow, fill="#E0F2FE", font=("Segoe UI", 9, "bold"))
            else:
                if frames:
                    img = frames[(self._tick // 10) % len(frames)]
                    c.create_image(cx, cy + bob_y, image=img)
                else:
                    draw_minimal_silhouette(c, cx, cy, self._chao, size=68, bob_y=bob_y)
                draw_sparkle_overlay(
                    c,
                    cx,
                    cy + bob_y,
                    self._tick,
                    shiny=bool(self._chao.shiny),
                    jewel=bool(self._chao.jewel),
                    radius=34.0,
                )
                label = "[Unhatched Egg]" if self._chao.is_egg else self._chao.display_name()
                c.create_text(cx, h - 18, text=label, fill="#E0F2FE", font=("Segoe UI", 8, "bold"))
        else:
            hint = "Drop Chao Here" if self._drop_hover else "Chao Transporter Ready"
            c.create_text(cx, cy, text=hint, fill="#94A3B8", font=("Segoe UI", 10, "bold"))
            c.create_text(cx, h - 19, text="Select a Chao to beam", fill="#64748B", font=("Segoe UI", 8))


class ConfirmTransferDialog(tk.Toplevel):
    """Clean transfer confirmation dialog with Passport restore, EXPERIMENTAL, and in-use checks."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        title: str,
        summary_lines: list[str],
        warnings: list[str],
        restored_note: str | None = None,
        is_experimental: bool = False,
        experimental_label: str = "",
        in_use_warning: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.result: dict[str, bool] | None = None

        self._exp_var = tk.BooleanVar(value=False)
        self._inuse_var = tk.BooleanVar(value=False)
        self._is_exp = is_experimental
        self._has_inuse = bool(in_use_warning)

        body = ttk.Frame(self, padding=14)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(body, text="Ready to Send?", font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 6))

        summary_box = ttk.Frame(body, style="Card.TFrame", padding=10)
        summary_box.pack(fill=tk.X, pady=(0, 8))
        for line in summary_lines:
            ttk.Label(summary_box, text=line, style="Card.TLabel", wraplength=440, justify=tk.LEFT).pack(anchor="w", pady=1)

        if restored_note:
            tk.Label(
                body,
                text=restored_note,
                bg="#DCFCE7",
                fg="#166534",
                font=("Segoe UI", 9, "bold"),
                wraplength=440,
                justify=tk.LEFT,
                padx=8,
                pady=6,
            ).pack(fill=tk.X, pady=(0, 8))

        if warnings:
            warn_text = "Heads up:\n" + "\n".join(f"- {w}" for w in warnings)
            tk.Label(
                body,
                text=warn_text,
                bg="#FEF3C7",
                fg="#92400E",
                font=("Segoe UI", 9),
                wraplength=440,
                justify=tk.LEFT,
                padx=8,
                pady=6,
            ).pack(fill=tk.X, pady=(0, 8))

        if is_experimental:
            label = experimental_label or "I understand this target format is EXPERIMENTAL and I want to proceed."
            ttk.Checkbutton(
                body,
                text=label,
                variable=self._exp_var,
                command=self._update_confirm_state,
            ).pack(anchor="w", pady=(0, 6))

        if in_use_warning:
            tk.Label(
                body,
                text=in_use_warning,
                bg="#FEE2E2",
                fg="#991B1B",
                font=("Segoe UI", 9, "bold"),
                wraplength=440,
                justify=tk.LEFT,
                padx=8,
                pady=6,
            ).pack(fill=tk.X, pady=(0, 4))
            ttk.Checkbutton(
                body,
                text="Ignore emulator in-use warning and transfer anyway",
                variable=self._inuse_var,
                command=self._update_confirm_state,
            ).pack(anchor="w", pady=(0, 8))

        btn_row = ttk.Frame(body)
        btn_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(btn_row, text="Cancel", style="Soft.TButton", command=self._cancel).pack(side=tk.RIGHT, padx=(6, 0))
        self._ok_btn = ttk.Button(btn_row, text="Confirm Transfer", style="Send.TButton", command=self._confirm)
        self._ok_btn.pack(side=tk.RIGHT)
        self._update_confirm_state()

        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        self.wait_window(self)

    def _update_confirm_state(self) -> None:
        allow = True
        if self._is_exp and not self._exp_var.get():
            allow = False
        if self._has_inuse and not self._inuse_var.get():
            allow = False
        self._ok_btn.config(state=tk.NORMAL if allow else tk.DISABLED)

    def _confirm(self) -> None:
        self.result = {
            "allow_experimental": bool(self._exp_var.get()),
            "ignore_in_use": bool(self._inuse_var.get()),
        }
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()
