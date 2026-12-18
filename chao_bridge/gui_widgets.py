"""Kid-friendly Chao Garden Tkinter widgets: Theme, ChaoCard, and ConsolePane."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Callable

from .cli import SaveSummary, SlotInfo
from .model import CanonicalChao, grade_letter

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

CHAO_BODY_HEX: dict[int, str] = {
    0x00: "#7DD3FC",  # Normal sky blue
    0x01: "#FDE047",  # Yellow
    0x02: "#F8FAFC",  # White
    0x03: "#A16207",  # Brown
    0x04: "#38BDF8",  # Sky Blue
    0x05: "#F472B6",  # Pink
    0x06: "#3B82F6",  # Blue
    0x07: "#94A3B8",  # Grey
    0x08: "#4ADE80",  # Green
    0x09: "#F87171",  # Red
    0x0A: "#A3E635",  # Lime Green
    0x0B: "#A855F7",  # Purple
    0x0C: "#FB923C",  # Orange
    0x0D: "#334155",  # Black
}

# 16x16 pixel-art Chao & Egg templates rendered on Canvas
_CHAO_PIXELS = [
    "................",
    "................",
    "....11111111....",
    "...1222222221...",
    "..122222222221..",
    "..122132213221..",
    "..122112211221..",
    "..124221122421..",
    "...1222222221...",
    "...1233333321...",
    "..122333333221..",
    "..122233332221..",
    "...1122222211...",
    "....12411421....",
    "....111..111....",
    "................",
]

_EGG_PIXELS = [
    "................",
    "................",
    "......1111......",
    ".....133331.....",
    "....13333331....",
    "...1332233331...",
    "...1322223331...",
    "...1332233331...",
    "...1333332231...",
    "...1333322231...",
    "...1333332231...",
    "....13333331....",
    ".....122221.....",
    "......1111......",
    "................",
    "................",
]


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
    """Visual Chao Profile Card with pixel portrait, colored stat bars, and alignment gauge."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, style="Card.TFrame", padding=12)
        self._build()
        self.show_empty()

    def _build(self) -> None:
        top = ttk.Frame(self, style="Card.TFrame")
        top.pack(fill=tk.X)

        self.portrait = tk.Canvas(
            top,
            width=96,
            height=96,
            bg="#DCFCE7",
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

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)

        # 5 Color-coded Stat Bars
        self._stat_bars: dict[str, tuple[tk.Canvas, ttk.Label]] = {}
        for stat_name in ("Swim", "Fly", "Run", "Power", "Stamina"):
            row = ttk.Frame(self, style="Card.TFrame")
            row.pack(fill=tk.X, pady=3)
            ttk.Label(row, text=f"{stat_name:7s}", style="Card.TLabel", width=8).pack(side=tk.LEFT)
            bar = tk.Canvas(row, width=130, height=14, bg="#E2E8F0", highlightthickness=0)
            bar.pack(side=tk.LEFT, padx=(4, 8))
            val_lbl = ttk.Label(row, text="Lv 01  (0)  E", style="CardMuted.TLabel", width=16)
            val_lbl.pack(side=tk.LEFT)
            self._stat_bars[stat_name] = (bar, val_lbl)

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)

        # Dark <-> Neutral <-> Hero alignment gauge
        align_hdr = ttk.Frame(self, style="Card.TFrame")
        align_hdr.pack(fill=tk.X)
        ttk.Label(align_hdr, text="Dark", style="CardMuted.TLabel").pack(side=tk.LEFT)
        self.align_lbl = ttk.Label(align_hdr, text="Neutral", style="Card.TLabel")
        self.align_lbl.pack(side=tk.LEFT, expand=True)
        ttk.Label(align_hdr, text="Hero", style="CardMuted.TLabel").pack(side=tk.RIGHT)

        self.align_bar = tk.Canvas(self, height=14, bg="#E2E8F0", highlightthickness=0)
        self.align_bar.pack(fill=tk.X, pady=(4, 0))

    def _draw_portrait(self, chao: CanonicalChao | None) -> None:
        self.portrait.delete("all")
        if chao is None:
            self.portrait.create_text(48, 48, text="No Chao\nSelected", fill=TEXT_MUTED, font=("Segoe UI", 9, "bold"))
            return

        px = 5
        ox = 8
        oy = 12
        is_egg = chao.chao_type == 0x01
        body = CHAO_BODY_HEX.get(chao.color, "#7DD3FC")
        cmap = {
            "1": "#0F172A",
            "2": body,
            "3": "#FFFFFF",
            "4": "#F472B6",
        }
        grid = _EGG_PIXELS if is_egg else _CHAO_PIXELS
        for y, row in enumerate(grid):
            for x, ch in enumerate(row):
                col = cmap.get(ch)
                if col:
                    x0 = ox + x * px
                    y0 = oy + y * px
                    self.portrait.create_rectangle(x0, y0, x0 + px, y0 + px, fill=col, outline="")

        if not is_egg:
            # Emotion ball / Hero halo / Dark spike above head
            if chao.alignment >= 0.45:
                self.portrait.create_oval(34, 4, 62, 13, outline="#FACC15", width=3)
            elif chao.alignment <= -0.45:
                self.portrait.create_polygon(48, 2, 41, 15, 55, 15, fill="#EF4444", outline="#7F1D1D")
            else:
                self.portrait.create_oval(43, 4, 53, 14, fill="#FACC15", outline="#CA8A04", width=1)
            if chao.shiny:
                self.portrait.create_text(82, 14, text="*", fill="#F59E0B", font=("Segoe UI", 14, "bold"))

    def show_empty(self, message: str = "Click any Chao to inspect it") -> None:
        self._draw_portrait(None)
        self.name_lbl.config(text="Pick a Chao")
        self.type_lbl.config(text=message)
        self.color_lbl.config(text="")
        self.mood_lbl.config(text="")
        for stat_name, (bar, lbl) in self._stat_bars.items():
            bar.delete("all")
            lbl.config(text="--")
        self.align_bar.delete("all")
        self.align_lbl.config(text="Neutral")

    def show_chao(self, chao: CanonicalChao) -> None:
        self._draw_portrait(chao)
        self.name_lbl.config(text=chao.name or "(Unnamed Chao)")
        self.type_lbl.config(text=chao.type_name())
        self.color_lbl.config(text=chao.color_name())
        self.mood_lbl.config(text=f"Happiness: {chao.happiness:+d}   |   Belly: {chao.belly}")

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
                bar.create_rectangle(0, 0, fill_w, 14, fill=STAT_COLORS[stat_name], outline="")
            # Display +1 TCG level alongside console points & grade
            lbl.config(text=f"Lv {lvl + 1:02d} ({pts:4d}) {grade_letter(grd)}")

        self.align_bar.delete("all")
        w = max(220, self.align_bar.winfo_width() or 240)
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
    """Self-contained Left/Right game save panel with clickable Chao roster."""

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

        self.dc_mode_var = tk.StringVar(value="transporter")
        self.dc_game_var = tk.StringVar(value="sa2")
        self.recent_var = tk.StringVar(value="")

        self._build(title, on_open_clicked, on_new_vmu_clicked)

    def _build(self, title: str, on_open_clicked, on_new_vmu_clicked) -> None:
        hdr = ttk.Frame(self, style="Card.TFrame")
        hdr.pack(fill=tk.X)
        ttk.Label(hdr, text=title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(hdr, text="Open Save...", style="Primary.TButton", command=on_open_clicked).pack(side=tk.RIGHT)

        # Recent saves dropdown + New Blank Memory Card shortcut
        sub_btns = ttk.Frame(self, style="Card.TFrame")
        sub_btns.pack(fill=tk.X, pady=(6, 4))
        self.recent_combo = ttk.Combobox(sub_btns, textvariable=self.recent_var, state="readonly")
        self.recent_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.recent_combo.bind("<<ComboboxSelected>>", self._handle_recent)
        ttk.Button(sub_btns, text="+ Blank VMU", style="Soft.TButton", command=on_new_vmu_clicked).pack(side=tk.RIGHT)

        # Friendly game & status badge
        self.game_lbl = ttk.Label(self, text="No save loaded yet", style="Card.TLabel", font=("Segoe UI", 10, "bold"))
        self.game_lbl.pack(anchor="w", pady=(4, 0))
        self.meta_lbl = ttk.Label(self, text="Click 'Open Save...' to pick a GBA, Dreamcast, or NGPC save", style="CardMuted.TLabel")
        self.meta_lbl.pack(anchor="w", pady=(0, 6))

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
        ttk.Radiobutton(game_pick, text="Sonic Adventure 2", value="sa2", variable=self.dc_game_var, style="Card.TRadiobutton").pack(side=tk.LEFT, padx=(0, 8))
        ttk.Radiobutton(game_pick, text="Sonic Adventure 1", value="sa1", variable=self.dc_game_var, style="Card.TRadiobutton").pack(side=tk.LEFT)

        # Clickable Chao & Slot Roster
        tree_wrap = ttk.Frame(self, style="Card.TFrame")
        tree_wrap.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

        self.tree = ttk.Treeview(tree_wrap, columns=("name", "info"), show="headings", selectmode="browse", height=11)
        self.tree.heading("name", text="Chao / Spot")
        self.tree.heading("info", text="Details")
        self.tree.column("name", width=165, anchor="w")
        self.tree.column("info", width=115, anchor="w")
        sb = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._handle_select)

    def set_recent_files(self, paths: list[str]) -> None:
        self.recent_combo["values"] = paths

    def _handle_recent(self, _event=None) -> None:
        val = self.recent_var.get().strip()
        if val:
            self._on_recent_selected(Path(val))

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
        self.recent_var.set(str(summary.path))
        self.game_lbl.config(text=summary.friendly_game)
        self.meta_lbl.config(text=f"{summary.path.name}  |  {summary.subtitle}")

        # Show Dreamcast arrival picker only for Dreamcast VMU images
        if summary.kind == "dc-vmu":
            self.dc_frame.pack(fill=tk.X, pady=(0, 6), before=self.tree.master)
            if summary.has_sa1_alf and not summary.has_sa2_alf:
                self.dc_game_var.set("sa1")
            else:
                self.dc_game_var.set("sa2")
        else:
            self.dc_frame.pack_forget()

        self.tree.delete(*self.tree.get_children())
        self._slots_by_iid.clear()
        first_chao_iid: str | None = None
        first_iid: str | None = None

        for idx, slot in enumerate(summary.slots):
            iid = f"slot_{idx}"
            if slot.chao is not None:
                c = slot.chao
                top_lv = max(c.swim_level, c.fly_level, c.run_level, c.power_level, c.stamina_level) + 1
                info = f"{c.type_name()} (Top Lv{top_lv:02d})"
            else:
                info = "Empty Spot"
            self.tree.insert("", tk.END, iid=iid, values=(slot.label, info))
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
        if kind == "dc-vmu":
            game = self.dc_game_var.get()
            if self.dc_mode_var.get() == "transporter":
                return ("dc-sa2-vm" if game == "sa2" else "dc-sa1-vm"), None
            # Direct garden mode
            target = "dc-sa2-alf" if game == "sa2" else "dc-sa1-alf"
            if slot is not None and slot.container == target:
                return target, slot.slot_index
            return target, None
        if slot is not None:
            return slot.container, (slot.slot_index if slot.container.endswith("alf") else None)
        return "dc-sa2-vm", None
