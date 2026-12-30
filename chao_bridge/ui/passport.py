"""Chao Passport tab displaying tracked Chao/Eggs, visit timelines, and saved traits."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..gui_widgets import TEXT_MUTED


def _load_passports() -> list[dict[str, Any]]:
    try:
        from ..history import list_passports  # type: ignore[import-not-found]

        rows = list_passports()
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


class PassportTab(ttk.Frame):
    """Displays Chao Passport history and saved return-trip traits."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, padding=10)
        self._records: list[dict[str, Any]] = []
        self._build()
        self.refresh()

    def _build(self) -> None:
        top = ttk.Frame(self)
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Chao Passport & Visit History", font=("Segoe UI", 12, "bold")).pack(side=tk.LEFT)
        ttk.Button(top, text="Refresh", style="Soft.TButton", command=self.refresh).pack(side=tk.RIGHT)

        split = ttk.Frame(self)
        split.pack(fill=tk.BOTH, expand=True)
        split.columnconfigure(0, weight=1)
        split.columnconfigure(1, weight=1)
        split.rowconfigure(0, weight=1)

        left_card = ttk.Frame(split, style="Card.TFrame", padding=8)
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ttk.Label(left_card, text="Tracked Chao & Eggs", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 4))

        self.tree = ttk.Treeview(
            left_card,
            columns=("name", "kind", "visits", "traits"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        self.tree.heading("name", text="Name")
        self.tree.heading("kind", text="Type")
        self.tree.heading("visits", text="Visits")
        self.tree.heading("traits", text="Saved Traits")
        self.tree.column("name", width=130)
        self.tree.column("kind", width=95)
        self.tree.column("visits", width=55, anchor="center")
        self.tree.column("traits", width=110)
        sb = ttk.Scrollbar(left_card, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        right_card = ttk.Frame(split, style="Card.TFrame", padding=10)
        right_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(right_card, text="Console Visit Timeline & Saved Traits", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 4))

        self.detail_text = tk.Text(
            right_card,
            height=14,
            wrap=tk.WORD,
            font=("Consolas", 9),
            bg="#F8FAFC",
            relief="flat",
            state=tk.DISABLED,
        )
        self.detail_text.pack(fill=tk.BOTH, expand=True)

        self.status_lbl = ttk.Label(self, text="No passport entries recorded yet.", foreground=TEXT_MUTED)
        self.status_lbl.pack(anchor="w", pady=(6, 0))

    def refresh(self) -> None:
        self._records = _load_passports()
        self.tree.delete(*self.tree.get_children())

        for idx, rec in enumerate(self._records):
            name = str(rec.get("display_name") or rec.get("name") or rec.get("passport_id") or "(Unnamed)")
            is_egg = bool(rec.get("is_egg", False))
            kind = "Unhatched Egg" if is_egg else str(rec.get("type_name") or "Chao")
            visits = rec.get("visits") or rec.get("history") or []
            visit_count = len(visits) if isinstance(visits, list) else 0
            dropped = rec.get("dropped_traits") or rec.get("saved_traits") or {}
            trait_count = len(dropped) if isinstance(dropped, dict) else 0
            self.tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(name, kind, str(visit_count), f"{trait_count} saved" if trait_count else "None"),
            )

        if self._records:
            self.status_lbl.config(text=f"Showing {len(self._records)} tracked Chao/Egg passport(s).")
            self.tree.selection_set("0")
            self._on_select()
        else:
            self.status_lbl.config(text="No passport entries yet. Transfer a Chao to start tracking!")
            self._set_detail("Transfer any Chao or Egg to automatically record its passport and return-trip traits.")

    def _set_detail(self, text: str) -> None:
        self.detail_text.config(state=tk.NORMAL)
        self.detail_text.delete("1.0", tk.END)
        self.detail_text.insert(tk.END, text)
        self.detail_text.config(state=tk.DISABLED)

    def _on_select(self, _event: tk.Event | None = None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._records):
            return
        rec = self._records[idx]
        lines: list[str] = []
        name = rec.get("display_name") or rec.get("name") or "(Unnamed)"
        pid = rec.get("passport_id") or rec.get("id") or "unknown"
        lines.append(f"Chao / Egg : {name}")
        lines.append(f"Passport ID: {pid}")
        if rec.get("origin"):
            lines.append(f"Origin     : {rec.get('origin')}")
        lines.append("")
        lines.append("Console Visit Timeline:")
        visits = rec.get("visits") or rec.get("history") or []
        if isinstance(visits, list) and visits:
            for v in visits:
                if isinstance(v, dict):
                    ts = v.get("timestamp_utc") or v.get("timestamp") or ""
                    src = v.get("source") or v.get("from") or "?"
                    dst = v.get("target") or v.get("to") or "?"
                    lines.append(f"  - [{ts}] {src} -> {dst}")
                else:
                    lines.append(f"  - {v}")
        else:
            lines.append("  (No visits logged yet)")

        lines.append("")
        lines.append("Saved Return-Trip Traits:")
        dropped = rec.get("dropped_traits") or rec.get("saved_traits") or {}
        if isinstance(dropped, dict) and dropped:
            for k, v in dropped.items():
                lines.append(f"  - {k}: {v}")
        else:
            lines.append("  (None needed - lossless transfer)")

        self._set_detail("\n".join(lines))
