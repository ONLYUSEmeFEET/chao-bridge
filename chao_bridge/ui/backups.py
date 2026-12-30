"""Backups & Undo tab for reviewing and restoring timestamped transfer backups."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from ..gui_widgets import TEXT_MUTED


def _list_backups_safe() -> list[dict[str, Any]]:
    try:
        from ..history import list_backups  # type: ignore[import-not-found]

        rows = list_backups()
        return rows if isinstance(rows, list) else []
    except Exception:
        return []


class BackupsTab(ttk.Frame):
    """Lists timestamped transfer backups with one-click Undo and Restore."""

    def __init__(self, parent: tk.Widget, on_restored: Callable[[list[str]], None] | None = None) -> None:
        super().__init__(parent, padding=10)
        self._on_restored = on_restored
        self._backups: list[dict[str, Any]] = []
        self._build()
        self.refresh()

    def _build(self) -> None:
        top = ttk.Frame(self)
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Transfer Backups & Undo", font=("Segoe UI", 12, "bold")).pack(side=tk.LEFT)
        ttk.Button(top, text="Refresh", style="Soft.TButton", command=self.refresh).pack(side=tk.RIGHT)
        ttk.Button(
            top,
            text="Undo Last Transfer",
            style="Primary.TButton",
            command=self.undo_last,
        ).pack(side=tk.RIGHT, padx=(0, 6))

        card = ttk.Frame(self, style="Card.TFrame", padding=8)
        card.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(
            card,
            columns=("time", "label", "files"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        self.tree.heading("time", text="Timestamp")
        self.tree.heading("label", text="Action / Chao")
        self.tree.heading("files", text="Backed-Up Files")
        self.tree.column("time", width=180)
        self.tree.column("label", width=260)
        self.tree.column("files", width=340)
        sb = ttk.Scrollbar(card, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        btns = ttk.Frame(self)
        btns.pack(fill=tk.X, pady=(8, 0))
        self.status_lbl = ttk.Label(btns, text="No backups yet.", foreground=TEXT_MUTED)
        self.status_lbl.pack(side=tk.LEFT)
        ttk.Button(
            btns,
            text="Restore Selected Backup",
            style="Send.TButton",
            command=self.restore_selected,
        ).pack(side=tk.RIGHT)

    def refresh(self) -> None:
        self._backups = _list_backups_safe()
        self.tree.delete(*self.tree.get_children())
        for idx, b in enumerate(self._backups):
            ts = str(b.get("timestamp_utc") or b.get("timestamp") or b.get("created") or "")
            label = str(b.get("label") or b.get("description") or b.get("chao_name") or b.get("backup_id") or "Transfer")
            files = b.get("files") or b.get("entries") or []
            if isinstance(files, list):
                file_summary = f"{len(files)} file(s)"
            else:
                file_summary = str(files)
            self.tree.insert("", tk.END, iid=str(idx), values=(ts, label, file_summary))

        if self._backups:
            self.status_lbl.config(text=f"{len(self._backups)} backup snapshot(s) available.")
            self.tree.selection_set("0")
        else:
            self.status_lbl.config(text="No transfer backups found yet.")

    def undo_last(self) -> None:
        if not messagebox.askyesno("Undo Last Transfer?", "Restore the files from your most recent transfer backup?"):
            return
        try:
            from ..history import undo_last_transfer  # type: ignore[import-not-found]

            logs = undo_last_transfer()
            self.refresh()
            if self._on_restored:
                self._on_restored(logs)
            messagebox.showinfo("Undo Complete", "\n".join(logs) if logs else "Last transfer undone.")
        except Exception as exc:
            messagebox.showerror("Undo Failed", f"Could not undo last transfer:\n\n{exc}")

    def restore_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Pick a Backup", "Select a backup snapshot from the list first.")
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._backups):
            return
        rec = self._backups[idx]
        backup_id = str(rec.get("backup_id") or rec.get("id") or "")
        if not backup_id:
            messagebox.showerror("Restore Failed", "Selected backup entry has no backup ID.")
            return
        if not messagebox.askyesno("Restore Backup?", f"Restore snapshot '{backup_id}'? Current files will be overwritten."):
            return
        try:
            from ..history import restore_backup  # type: ignore[import-not-found]

            logs = restore_backup(backup_id)
            self.refresh()
            if self._on_restored:
                self._on_restored(logs)
            messagebox.showinfo("Backup Restored", "\n".join(logs) if logs else f"Restored backup {backup_id}.")
        except Exception as exc:
            messagebox.showerror("Restore Failed", f"Could not restore backup:\n\n{exc}")
