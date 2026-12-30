"""Kid-friendly Chao Garden Tkinter widgets: Theme, ChaoCard, and ConsolePane."""

from __future__ import annotations

import os
import subprocess
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from .art_loader import ArtPackLoader, draw_minimal_silhouette, draw_sparkle_overlay
from .cli import SaveSummary, SlotInfo
from .model import (
    CanonicalChao,
    garden_options_for_target,
    grade_letter,
    starter_garden_for_target,
)

# Bright, welcoming Chao Garden color palette
BG_SKY = "#EAF6FF"
BG_CARD = "#FFFFFF"
BG_SUBTLE = "#F1F5F9"
BORDER_SOFT = "#CBD5E1"
TEXT_MAIN = "#0F172A"
TEXT_MUTED = "#475569"
SONIC_BLUE = "#0284C7"
SONIC_BLUE_HOVER = "#0369A1"
MEADOW_GREEN = "#16A34A"
MEADOW_GREEN_HOVER = "#15803D"
RING_GOLD = "#D97706"
WARN_BG = "#FEF3C7"
WARN_TEXT = "#92400E"

STAT_COLORS = {
    "Swim": "#0EA5E9",
    "Fly": "#8B5CF6",
    "Run": "#22C55E",
    "Power": "#EF4444",
    "Stamina": "#F59E0B",
}


def apply_chao_theme(root: tk.Tk) -> None:
    """Configure a clean, bright, kid-friendly ttk theme."""
    root.configure(bg=BG_SKY)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=BG_SKY, foreground=TEXT_MAIN, font=("Segoe UI", 10))
    style.configure("TFrame", background=BG_SKY)
    style.configure("Card.TFrame", background=BG_CARD, relief="solid", borderwidth=1)
    style.configure("Card.TLabel", background=BG_CARD, foreground=TEXT_MAIN, font=("Segoe UI", 10))
    style.configure("CardTitle.TLabel", background=BG_CARD, foreground=TEXT_MAIN, font=("Segoe UI", 12, "bold"))
    style.configure("CardMuted.TLabel", background=BG_CARD, foreground=TEXT_MUTED, font=("Segoe UI", 9))
    style.configure("Banner.TLabel", background="#DBEAFE", foreground="#1E3A8A", font=("Segoe UI", 10, "bold"))
    style.configure("Gold.TLabel", background=BG_CARD, foreground=RING_GOLD, font=("Segoe UI", 10, "bold"))
    style.configure("Card.TRadiobutton", background=BG_CARD, foreground=TEXT_MAIN, font=("Segoe UI", 9))
    style.configure("Card.TCheckbutton", background=BG_CARD, foreground=TEXT_MAIN, font=("Segoe UI", 9))

    style.configure(
        "Primary.TButton",
        background=SONIC_BLUE,
        foreground="#FFFFFF",
        font=("Segoe UI", 10, "bold"),
        padding=(12, 6),
        borderwidth=0,
    )
    style.map("Primary.TButton", background=[("active", SONIC_BLUE_HOVER), ("disabled", "#94A3B8")])

    style.configure(
        "Send.TButton",
        background=MEADOW_GREEN,
        foreground="#FFFFFF",
        font=("Segoe UI", 11, "bold"),
        padding=(14, 10),
        borderwidth=0,
    )
    style.map("Send.TButton", background=[("active", MEADOW_GREEN_HOVER), ("disabled", "#94A3B8")])

    style.configure(
        "Soft.TButton",
        background="#E2E8F0",
        foreground=TEXT_MAIN,
        font=("Segoe UI", 9, "bold"),
        padding=(10, 5),
        borderwidth=0,
    )
    style.map("Soft.TButton", background=[("active", "#CBD5E1")])

    style.configure("TNotebook", background=BG_SKY, borderwidth=0)
    style.configure("TNotebook.Tab", padding=(14, 7), font=("Segoe UI", 10, "bold"))
    style.configure(
        "Treeview",
        background=BG_CARD,
        fieldbackground=BG_CARD,
        foreground=TEXT_MAIN,
        rowheight=26,
        font=("Segoe UI", 9),
    )
    style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"), background=BG_SUBTLE, foreground=TEXT_MAIN)


class ChaoCard(ttk.Frame):
    """Visual Chao Profile Card with animated art-pack portrait or minimalist badge."""

    def __init__(self, parent: tk.Widget, art_loader: ArtPackLoader | None = None) -> None:
        super().__init__(parent, style="Card.TFrame", padding=9)
        self._art = art_loader or ArtPackLoader()
        self._current_chao: CanonicalChao | None = None
        self._anim_frames: list[tk.PhotoImage] = []
        self._anim_idx = 0
        self._anim_tick = 0
        self._anim_after: str | None = None
        self._destroyed = False

        self._build()
        self.portrait.bind("<Destroy>", self._on_destroy)
        self.show_empty()

    def _build(self) -> None:
        top = ttk.Frame(self, style="Card.TFrame")
        top.pack(fill=tk.X)

        self.portrait = tk.Canvas(
            top,
            width=96,
            height=96,
            bg="#F0FDF4",
            highlightthickness=2,
            highlightbackground="#86EFAC",
        )
        self.portrait.pack(side=tk.LEFT, padx=(0, 12))

        info = ttk.Frame(top, style="Card.TFrame")
        info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.name_lbl = ttk.Label(info, text="Pick a Chao", style="CardTitle.TLabel", font=("Segoe UI", 14, "bold"))
        self.name_lbl.pack(anchor="w")

        self.type_lbl = ttk.Label(info, text="Click any Chao on the left or right", style="CardMuted.TLabel")
        self.type_lbl.pack(anchor="w", pady=(2, 0))

        self.color_lbl = ttk.Label(info, text="", style="CardMuted.TLabel")
        self.color_lbl.pack(anchor="w", pady=(2, 0))

        self.mood_lbl = ttk.Label(info, text="", style="Gold.TLabel")
        self.mood_lbl.pack(anchor="w", pady=(6, 0))

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=5)

        # 5 Color-coded Stat Bars
        self._stat_bars: dict[str, tuple[tk.Canvas, ttk.Label]] = {}
        for stat_name in ("Swim", "Fly", "Run", "Power", "Stamina"):
            row = ttk.Frame(self, style="Card.TFrame")
            row.pack(fill=tk.X, pady=1)
            ttk.Label(row, text=f"{stat_name:7s}", style="Card.TLabel", width=8).pack(side=tk.LEFT)
            bar = tk.Canvas(row, width=130, height=13, bg="#E2E8F0", highlightthickness=0)
            bar.pack(side=tk.LEFT, padx=(4, 8))
            val_lbl = ttk.Label(row, text="Lv 01  (0)  E", style="CardMuted.TLabel", width=16)
            val_lbl.pack(side=tk.LEFT)
            self._stat_bars[stat_name] = (bar, val_lbl)

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=5)

        # Dark - Neutral - Hero alignment gauge
        align_hdr = ttk.Frame(self, style="Card.TFrame")
        align_hdr.pack(fill=tk.X)
        ttk.Label(align_hdr, text="Dark", style="CardMuted.TLabel").pack(side=tk.LEFT)
        self.align_lbl = ttk.Label(align_hdr, text="Neutral", style="Card.TLabel")
        self.align_lbl.pack(side=tk.LEFT, expand=True)
        ttk.Label(align_hdr, text="Hero", style="CardMuted.TLabel").pack(side=tk.RIGHT)

        self.align_bar = tk.Canvas(self, height=14, bg="#E2E8F0", highlightthickness=0)
        self.align_bar.pack(fill=tk.X, pady=(4, 0))

    def cancel_timers(self) -> None:
        self._destroyed = True
        if self._anim_after is not None:
            try:
                self.after_cancel(self._anim_after)
            except tk.TclError:
                pass
            self._anim_after = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self.cancel_timers()

    def _stop_anim(self) -> None:
        if self._anim_after is not None:
            try:
                self.after_cancel(self._anim_after)
            except tk.TclError:
                pass
            self._anim_after = None

    def _step_anim(self) -> None:
        if self._destroyed or self._current_chao is None or not self._anim_frames:
            self._anim_after = None
            return
        try:
            self.portrait.delete("all")
            frame = self._anim_frames[self._anim_idx % len(self._anim_frames)]
            self.portrait.create_image(48, 48, image=frame)
            draw_sparkle_overlay(
                self.portrait,
                48,
                48,
                self._anim_tick,
                shiny=bool(self._current_chao.shiny),
                jewel=bool(self._current_chao.jewel),
                radius=34.0,
            )
            self._anim_tick += 1
            if self._anim_tick % 3 == 0:
                self._anim_idx += 1
            needs_loop = len(self._anim_frames) > 1 or bool(self._current_chao.shiny) or bool(self._current_chao.jewel)
            if needs_loop:
                self._anim_after = self.after(120, self._step_anim)
            else:
                self._anim_after = None
        except tk.TclError:
            self._destroyed = True
            self._anim_after = None

    def _draw_portrait(self, chao: CanonicalChao | None) -> None:
        self._stop_anim()
        self._current_chao = chao
        self._anim_idx = 0
        self.portrait.delete("all")

        if chao is None:
            self._anim_frames = []
            self.portrait.create_text(
                48,
                48,
                text="No Chao\nSelected",
                fill=TEXT_MUTED,
                font=("Segoe UI", 9, "bold"),
            )
            return

        frames = self._art.get_frames(chao)
        if frames:
            self._anim_frames = frames
            self._step_anim()
        else:
            self._anim_frames = []
            draw_minimal_silhouette(self.portrait, 48, 48, chao, size=82, bob_y=0.0)

    def refresh_art(self) -> None:
        """Re-render the current Chao after reloading an external art pack."""
        self._draw_portrait(self._current_chao)

    def show_empty(self, message: str = "Click any Chao to inspect it") -> None:
        self._draw_portrait(None)
        self.name_lbl.config(text="Pick a Chao")
        self.type_lbl.config(text=message)
        self.color_lbl.config(text="")
        self.mood_lbl.config(text="")
        for _stat_name, (bar, lbl) in self._stat_bars.items():
            bar.delete("all")
            lbl.config(text="--")
        self.align_bar.delete("all")
        self.align_lbl.config(text="Neutral")

    def show_chao(self, chao: CanonicalChao) -> None:
        self._draw_portrait(chao)
        if chao.is_egg:
            self.name_lbl.config(text=chao.display_name())
            self.type_lbl.config(text="[Unhatched Egg]")
            self.color_lbl.config(text=f"Shell: {chao.color_name()}")
            self.mood_lbl.config(text="Ready to hatch in your target garden!")
            for _stat_name, (bar, lbl) in self._stat_bars.items():
                bar.delete("all")
                lbl.config(text="-- (Egg)")
            self.align_bar.delete("all")
            self.align_lbl.config(text="Unhatched")
            return

        self.name_lbl.config(text=chao.display_name())
        self.type_lbl.config(text=chao.type_name())
        self.color_lbl.config(text=chao.color_name())
        self.mood_lbl.config(text=f"Happiness: {chao.happiness:+d}  |  Belly: {chao.belly}")

        stats = [
            ("Swim", chao.swim_level, chao.swim_points, chao.swim_grade),
            ("Fly", chao.fly_level, chao.fly_points, chao.fly_grade),
            ("Run", chao.run_level, chao.run_points, chao.run_grade),
            ("Power", chao.power_level, chao.power_points, chao.power_grade),
            ("Stamina", chao.stamina_level, chao.stamina_points, chao.stamina_grade),
        ]
        for stat_name, lvl, pts, grd in stats:
            bar, lbl = self._stat_bars[stat_name]
            bar.delete("all")
            pct = max(0.0, min(1.0, lvl / 99.0))
            fill_w = max(4 if lvl > 0 else 0, int(130 * pct))
            if fill_w > 0:
                bar.create_rectangle(0, 0, fill_w, 13, fill=STAT_COLORS[stat_name], outline="")
            lbl.config(text=f"Lv {min(99, lvl + 1):02d} ({pts:4d}) {grade_letter(grd)}")

        self.align_bar.delete("all")
        w = max(220, int(self.align_bar.winfo_width() or 240))
        mid = w // 2
        self.align_bar.create_rectangle(mid - 1, 0, mid + 1, 14, fill="#94A3B8", outline="")
        pos = int(((max(-1.0, min(1.0, chao.alignment)) + 1.0) / 2.0) * (w - 10)) + 5
        dot_col = "#3B82F6" if chao.alignment >= 0.25 else ("#EF4444" if chao.alignment <= -0.25 else "#10B981")
        self.align_bar.create_oval(pos - 6, 1, pos + 6, 13, fill=dot_col, outline="#0F172A")
        if chao.alignment >= 0.25:
            self.align_lbl.config(text=f"Hero ({chao.alignment:+.2f})")
        elif chao.alignment <= -0.25:
            self.align_lbl.config(text=f"Dark ({chao.alignment:+.2f})")
        else:
            self.align_lbl.config(text=f"Neutral ({chao.alignment:+.2f})")


class ConsolePane(ttk.Frame):
    """Self-contained Left/Right game save panel with auto-discovery and clickable Chao roster."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        on_open_clicked: Callable[[], None],
        on_recent_selected: Callable[[Path], None],
        on_new_vmu_clicked: Callable[[], None],
        on_slot_selected: Callable[[SlotInfo | None], None],
    ) -> None:
        super().__init__(parent, style="Card.TFrame", padding=10)
        self._on_recent_selected = on_recent_selected
        self._on_slot_selected = on_slot_selected
        self.summary: SaveSummary | None = None
        self._slots_by_iid: dict[str, SlotInfo] = {}
        self._discovered_items: list[tuple[Path, str]] = []
        self._recent_paths: list[Path] = []
        self._friendly_cache: dict[Path, str] = {}
        self._picker_map: dict[str, Path] = {}

        self.dc_mode_var = tk.StringVar(value="transporter")
        self.dc_game_var = tk.StringVar(value="sa2")
        self.garden_var = tk.StringVar(value="")
        self._garden_map: dict[str, int] = {}
        self.save_var = tk.StringVar(value="Click Browse... to open a save")
        self.path_var = tk.StringVar(value="")

        self._build(title, on_open_clicked, on_new_vmu_clicked)
        self.dc_mode_var.trace_add("write", lambda *_a: self._refresh_garden_picker())
        self.dc_game_var.trace_add("write", lambda *_a: self._refresh_garden_picker())

    def _build(self, title: str, on_open_clicked, on_new_vmu_clicked) -> None:
        hdr = ttk.Frame(self, style="Card.TFrame")
        hdr.pack(fill=tk.X)
        ttk.Label(hdr, text=title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        hdr_btns = ttk.Frame(hdr, style="Card.TFrame")
        hdr_btns.pack(side=tk.RIGHT)
        ttk.Button(hdr_btns, text="+ Blank VMU", style="Soft.TButton", command=on_new_vmu_clicked).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        ttk.Button(hdr_btns, text="Browse...", style="Primary.TButton", command=on_open_clicked).pack(side=tk.RIGHT)

        # Single unified Save Picker (auto-detected + recent saves, clean labels)
        pick_row = ttk.Frame(self, style="Card.TFrame")
        pick_row.pack(fill=tk.X, pady=(6, 4))
        ttk.Label(pick_row, text="Save:", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        self.save_combo = ttk.Combobox(pick_row, textvariable=self.save_var, state="readonly")
        self.save_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.save_combo.bind("<<ComboboxSelected>>", self._handle_picker_select)

        # Friendly game & status badge
        self.game_lbl = ttk.Label(self, text="No save loaded yet", style="Card.TLabel", font=("Segoe UI", 10, "bold"))
        self.game_lbl.pack(anchor="w", pady=(2, 0))
        self.meta_lbl = ttk.Label(
            self,
            text="Pick a save above or click 'Browse...'",
            style="CardMuted.TLabel",
        )
        self.meta_lbl.pack(anchor="w", pady=(0, 2))

        # Exact file path row (copyable + one-click Explorer reveal)
        self.path_row = ttk.Frame(self, style="Card.TFrame")
        self.path_entry = ttk.Entry(
            self.path_row,
            textvariable=self.path_var,
            state="readonly",
            font=("Consolas", 8),
        )
        self.path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(
            self.path_row,
            text="Folder",
            style="Soft.TButton",
            command=self._open_save_folder,
        ).pack(side=tk.RIGHT)

        # Dreamcast arrival options (shown only when a Dreamcast VMU is loaded)
        self.dc_frame = ttk.Frame(self, style="Card.TFrame")
        ttk.Label(self.dc_frame, text="When sending a Chao here:", style="CardMuted.TLabel").pack(anchor="w")
        ttk.Radiobutton(
            self.dc_frame,
            text="Send to Chao Transporter (Safest!)",
            value="transporter",
            variable=self.dc_mode_var,
            style="Card.TRadiobutton",
        ).pack(anchor="w")
        ttk.Radiobutton(
            self.dc_frame,
            text="Put Directly in Garden (uses clicked spot)",
            value="garden",
            variable=self.dc_mode_var,
            style="Card.TRadiobutton",
        ).pack(anchor="w")
        game_pick = ttk.Frame(self.dc_frame, style="Card.TFrame")
        game_pick.pack(fill=tk.X, pady=(2, 4))
        ttk.Label(game_pick, text="Dreamcast Game:", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Radiobutton(
            game_pick,
            text="Sonic Adventure 2",
            value="sa2",
            variable=self.dc_game_var,
            style="Card.TRadiobutton",
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Radiobutton(
            game_pick,
            text="Sonic Adventure 1",
            value="sa1",
            variable=self.dc_game_var,
            style="Card.TRadiobutton",
        ).pack(side=tk.LEFT)

        # Destination garden picker (shown only for 3-garden SA1/SADX/SA2/SA2B targets)
        self.garden_frame = ttk.Frame(self, style="Card.TFrame")
        ttk.Label(self.garden_frame, text="Put incoming Chao in:", style="CardMuted.TLabel").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self.garden_combo = ttk.Combobox(self.garden_frame, textvariable=self.garden_var, state="readonly")
        self.garden_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Clickable Chao & Slot Roster
        tree_wrap = ttk.Frame(self, style="Card.TFrame")
        tree_wrap.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        self.tree = ttk.Treeview(tree_wrap, columns=("name", "info"), show="headings", selectmode="browse", height=11)
        self.tree.heading("name", text="Chao / Spot")
        self.tree.heading("info", text="Details")
        self.tree.column("name", width=165, anchor="w")
        self.tree.column("info", width=125, anchor="w")
        sb = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._handle_select)

    def _unique_label(self, base: str, path: Path, used: dict[str, Path]) -> str:
        label = base
        if label in used:
            label = f"{base} [{path.parent.name}]"
        idx = 2
        while label in used:
            label = f"{base} [{path.parent.name} #{idx}]"
            idx += 1
        return label

    def _rebuild_save_picker(self) -> None:
        self._picker_map.clear()
        labels: list[str] = []
        seen_resolved: set[Path] = set()
        label_by_resolved: dict[Path, str] = {}

        # 1. Auto-detected saves first
        for path, base in self._discovered_items:
            if not path.is_file():
                continue
            rp = path.resolve()
            if rp in seen_resolved:
                continue
            lbl = self._unique_label(base, path, self._picker_map)
            self._picker_map[lbl] = path
            label_by_resolved[rp] = lbl
            seen_resolved.add(rp)
            labels.append(lbl)

        # 2. Recently opened saves next (deduplicated, skipping missing files)
        for path in self._recent_paths:
            if not path.is_file():
                continue
            rp = path.resolve()
            if rp in seen_resolved:
                continue
            cached_game = self._friendly_cache.get(rp)
            base = f"{cached_game} - {path.name}" if cached_game else f"Recent: {path.name} ({path.parent.name})"
            lbl = self._unique_label(base, path, self._picker_map)
            self._picker_map[lbl] = path
            label_by_resolved[rp] = lbl
            seen_resolved.add(rp)
            labels.append(lbl)

        # 3. Always keep the currently loaded save accurately represented
        if self.summary is not None:
            cur_rp = self.summary.path.resolve()
            if cur_rp not in label_by_resolved:
                base = f"{self.summary.friendly_game} - {self.summary.path.name}"
                lbl = self._unique_label(base, self.summary.path, self._picker_map)
                self._picker_map[lbl] = self.summary.path
                label_by_resolved[cur_rp] = lbl
                labels.append(lbl)
            self.save_combo["values"] = labels
            self.save_var.set(label_by_resolved[cur_rp])
        else:
            self.save_combo["values"] = labels
            if labels:
                self.save_var.set("Pick a save below, or click Browse...")
            else:
                self.save_var.set("Click Browse... to open a save")

    def set_discovered_saves(self, saves: list[Any]) -> None:
        items: list[tuple[Path, str]] = []
        for s in saves:
            path = Path(str(getattr(s, "path", "")))
            friendly = str(getattr(s, "friendly_label", path.name))
            emu = str(getattr(s, "emulator", ""))
            label = friendly
            if emu and emu.lower() not in label.lower():
                label = f"{label} ({emu})"
            if path.name.lower() not in label.lower():
                label = f"{label} - {path.name}"
            items.append((path, label))
        self._discovered_items = items
        self._rebuild_save_picker()

    def _open_save_folder(self) -> None:
        if self.summary is None:
            return
        target = self.summary.path
        try:
            if target.exists():
                subprocess.Popen(["explorer", "/select,", str(target)])
            elif target.parent.exists():
                os.startfile(str(target.parent))
        except Exception:
            try:
                if target.parent.exists():
                    os.startfile(str(target.parent))
            except Exception:
                pass

    def set_recent_files(self, paths: list[str]) -> None:
        self._recent_paths = [Path(p) for p in paths if p and str(p).strip()]
        self._rebuild_save_picker()

    def _handle_picker_select(self, _event=None) -> None:
        val = self.save_var.get()
        path = self._picker_map.get(val)
        if path is not None:
            self._on_recent_selected(path)

    def _handle_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if not sel:
            self._on_slot_selected(None)
            return
        self._on_slot_selected(self._slots_by_iid.get(sel[0]))

    def selected_slot(self) -> SlotInfo | None:
        sel = self.tree.selection()
        if not sel:
            return self.summary.slots[0] if (self.summary and self.summary.slots) else None
        return self._slots_by_iid.get(sel[0])

    def load_summary(self, summary: SaveSummary) -> None:
        self.summary = summary
        self._friendly_cache[summary.path.resolve()] = summary.friendly_game
        self._rebuild_save_picker()
        if summary.kind == "gc-gci" or summary.path.suffix.lower() == ".gci":
            self.game_lbl.config(text=f"[GameCube .gci] {summary.friendly_game}")
        else:
            self.game_lbl.config(text=summary.friendly_game)
        self.meta_lbl.config(text=f"{summary.path.name}  |  {summary.subtitle}")
        self.path_var.set(str(summary.path))
        self.path_row.pack(fill=tk.X, pady=(0, 6), after=self.meta_lbl)

        # Show Dreamcast arrival picker only for Dreamcast VMU images
        if summary.kind == "dc-vmu":
            self.dc_frame.pack(fill=tk.X, pady=(0, 6), before=self.tree.master)
            if summary.has_sa1_alf and not summary.has_sa2_alf:
                self.dc_game_var.set("sa1")
            else:
                self.dc_game_var.set("sa2")
            has_garden = summary.has_sa2_alf or summary.has_sa1_alf
            has_vm = summary.has_sa2_vm or summary.has_sa1_vm
            if has_garden and not has_vm and (summary.free_blocks or 0) < 128:
                self.dc_mode_var.set("garden")
            else:
                self.dc_mode_var.set("transporter")
        else:
            self.dc_frame.pack_forget()

        self._refresh_garden_picker()

        self.tree.delete(*self.tree.get_children())
        self._slots_by_iid.clear()
        first_chao_iid: str | None = None
        first_iid: str | None = None

        for idx, slot in enumerate(summary.slots):
            iid = f"slot_{idx}"
            if slot.chao is not None:
                c = slot.chao
                if c.is_egg:
                    label = f"[Egg] {slot.label}"
                    info = c.display_name()
                else:
                    label = slot.label
                    top_lv = min(99, max(c.swim_level, c.fly_level, c.run_level, c.power_level, c.stamina_level) + 1)
                    info = f"{c.type_name()} (Top Lv{top_lv:02d})"
            else:
                label = slot.label
                info = "Empty Spot"
            self.tree.insert("", tk.END, iid=iid, values=(label, info))
            self._slots_by_iid[iid] = slot
            if first_iid is None:
                first_iid = iid
            if first_chao_iid is None and slot.chao is not None:
                first_chao_iid = iid

        pick = first_chao_iid or first_iid
        if pick is not None:
            self.tree.selection_set(pick)
            self.tree.focus(pick)
            self._on_slot_selected(self._slots_by_iid[pick])

    def _active_garden_target(self) -> str | None:
        if self.summary is None:
            return None
        kind = self.summary.kind
        if kind in ("pc-sadx", "pc-sa2"):
            return kind
        if kind == "gc-gci":
            for s in self.summary.slots:
                if s.container in ("gc-sa2b", "gc-sadx"):
                    return s.container
            return "gc-sa2b"
        if kind == "dc-vmu":
            if self.dc_mode_var.get() == "transporter":
                return None
            return "dc-sa2-alf" if self.dc_game_var.get() == "sa2" else "dc-sa1-alf"
        if kind in ("dc-dci", "dc-vms"):
            for s in self.summary.slots:
                if s.container in ("dc-sa2-alf", "dc-sa1-alf"):
                    return s.container
        return None

    def _refresh_garden_picker(self) -> None:
        target = self._active_garden_target()
        options = garden_options_for_target(target) if target else []
        if not target or not options or self.summary is None:
            self._garden_map.clear()
            self.garden_var.set("")
            self.garden_frame.pack_forget()
            return

        starter = starter_garden_for_target(target)
        unlocked = self.summary.unlocked_gardens
        self._garden_map.clear()
        labels: list[str] = []
        default_label = ""
        for gid, name in options:
            if gid == starter:
                label = f"{name} (Starter)"
                default_label = label
            elif unlocked is not None and gid not in unlocked:
                label = f"{name} (Not Unlocked Yet)"
            else:
                label = name
            self._garden_map[label] = gid
            labels.append(label)

        self.garden_combo["values"] = labels
        self.garden_var.set(default_label or labels[0])
        self.garden_frame.pack(fill=tk.X, pady=(0, 6), before=self.tree.master)

    def selected_dest_garden(self) -> int | None:
        """Return the user-selected destination garden ID, or None if not applicable."""
        if not self._garden_map:
            return None
        return self._garden_map.get(self.garden_var.get())

    def resolve_target_mode(self) -> tuple[str, int | None]:
        """Determine the transfer target code and optional slot index when receiving a Chao."""
        if self.summary is None:
            raise ValueError("Please open a destination save first.")
        kind = self.summary.kind
        slot = self.selected_slot()

        if kind == "gba":
            return "gba", None
        if kind == "ngpc":
            return "ngpc", None
        if kind == "pc-sa2":
            return "pc-sa2", (slot.slot_index if slot is not None else None)
        if kind == "pc-sadx":
            return "pc-sadx", (slot.slot_index if slot is not None else None)
        if kind == "gc-gci":
            if slot is not None and slot.container in ("gc-sa2b", "gc-sadx"):
                return slot.container, slot.slot_index
            return "gc-sa2b", (slot.slot_index if slot is not None else None)
        if kind == "dc-vmu":
            game = self.dc_game_var.get()
            if self.dc_mode_var.get() == "transporter":
                return ("dc-sa2-vm" if game == "sa2" else "dc-sa1-vm"), None
            target = "dc-sa2-alf" if game == "sa2" else "dc-sa1-alf"
            if slot is not None and slot.container == target:
                return target, slot.slot_index
            return target, None
        if slot is not None:
            return slot.container, (slot.slot_index if slot.container.endswith("alf") else None)
        return "dc-sa2-vm", None
