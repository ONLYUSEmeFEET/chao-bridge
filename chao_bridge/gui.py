"""Kid-friendly, zero-dependency Tkinter desktop GUI for Chao Bridge."""

from __future__ import annotations

import ctypes
import inspect
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

from .art_loader import ArtPackLoader
from .cli import (
    SlotInfo,
    list_save_slots,
    preview_transfer,
    transfer_chao,
)
from .config import BridgeConfig, load_config, save_config
from .gba_tcg import backup_file
from .model import garden_name
from .gui_widgets import (
    BG_CARD,
    SONIC_BLUE,
    TEXT_MUTED,
    WARN_BG,
    WARN_TEXT,
    ChaoCard,
    ConsolePane,
    apply_chao_theme,
)
from .ui import BackupsTab, ConfirmTransferDialog, PassportTab, TransporterPad
from .vmu_fs import VMU_USER_BLOCKS, VmuImage, build_dci, build_vmi

SUPPORTED_FILETYPES = [
    ("All Chao Game Saves", "*.sav *.srm *.sps *.xps *.gci *.gcs *.snc *ALF* *.bin *.vms *.dci *.ngf *.flash *.ngc"),
    ("PC Steam Sonic Adventure Saves", "*.snc *ALF*"),
    ("Game Boy Advance Saves", "*.sav *.srm *.sps *.xps"),
    ("Nintendo GameCube Saves", "*.gci *.gcs *.sav"),
    ("Dreamcast Memory Cards & Files", "*.bin *.vms *.dci"),
    ("Neo Geo Pocket Saves", "*.ngf *.flash *.sav *.srm *.ngc"),
    ("All Files", "*.*"),
]


def _discover_saves_safe(extra_dirs: list[str] | None = None) -> list[Any]:
    try:
        from .discovery import discover_saves  # type: ignore[import-not-found]

        return list(discover_saves(extra_scan_dirs=extra_dirs or []))
    except Exception:
        return []


def _call_with_supported_kwargs(fn, **kwargs):
    """Invoke a backend helper passing only kwargs accepted by its signature."""
    sig = inspect.signature(fn)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return fn(**kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(**filtered)


def _resolve_asset_path(filename: str) -> Path | None:
    """Locate a bundled asset in either frozen PyInstaller or source mode."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "chao_bridge" / "assets" / filename)
    candidates.append(Path(__file__).resolve().parent / "assets" / filename)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


class ChaoBridgeApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ChaoBridge.Desktop.1")
        except Exception:
            pass
        self.title("Chao Bridge - Send Your Chao Between Games!")
        self.geometry("1140x760")
        self.minsize(980, 700)
        self._app_icon_img: tk.PhotoImage | None = None
        try:
            ico_path = _resolve_asset_path("chao_bridge.ico")
            if ico_path is not None:
                self.iconbitmap(default=str(ico_path))
        except Exception:
            pass
        try:
            png_path = _resolve_asset_path("chao_bridge.png")
            if png_path is not None:
                self._app_icon_img = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self._app_icon_img)
        except Exception:
            pass
        apply_chao_theme(self)

        self.cfg: BridgeConfig = load_config()
        art_dir = getattr(self.cfg, "art_pack_dir", "") or None
        self.art_loader = ArtPackLoader(art_dir)

        self.copy_mode_var = tk.BooleanVar(value=bool(getattr(self.cfg, "allow_copy_mode", False)))
        self.restore_traits_var = tk.BooleanVar(value=bool(self.cfg.auto_sidecar))
        self.log_visible = tk.BooleanVar(value=False)

        self.sa2_donor_var = tk.StringVar(value=self.cfg.donor_sa2_vm)
        self.sa1_donor_var = tk.StringVar(value=self.cfg.donor_sa1_vm)
        self.art_dir_var = tk.StringVar(value=str(getattr(self.cfg, "art_pack_dir", "")))

        self._vmu_path: Path | None = None
        self._vmu_img: VmuImage | None = None
        self._active_chao_is_egg = False

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._build_ui()
        self._refresh_recent_lists()
        self._refresh_discovered_saves()
        self._refresh_donor_badges()
        self._refresh_art_badge()

    def destroy(self) -> None:
        # Cancel pending animation timers cleanly before destroying widgets
        for widget_name in ("transporter", "chao_card"):
            widget = getattr(self, widget_name, None)
            if widget is not None and hasattr(widget, "cancel_timers"):
                try:
                    widget.cancel_timers()
                except Exception:
                    pass
        super().destroy()

    def _build_ui(self) -> None:
        # Top compact toolbar
        toolbar = ttk.Frame(self, padding=(10, 6, 10, 0))
        toolbar.pack(fill=tk.X)
        ttk.Label(toolbar, text="Chao Bridge", font=("Segoe UI", 13, "bold")).pack(side=tk.LEFT)
        ttk.Button(
            toolbar,
            text="Undo Last Transfer",
            style="Soft.TButton",
            command=self._toolbar_undo,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            toolbar,
            text="Refresh Auto-Detected Saves",
            style="Soft.TButton",
            command=self._refresh_discovered_saves,
        ).pack(side=tk.RIGHT, padx=(0, 6))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 6))

        self.tab_send = ttk.Frame(self.nb, padding=8)
        self.tab_passport = PassportTab(self.nb)
        self.tab_backups = BackupsTab(self.nb, on_restored=self._on_backup_restored)
        self.tab_vmu = ttk.Frame(self.nb, padding=10)
        self.tab_help = ttk.Frame(self.nb, padding=12)

        self.nb.add(self.tab_send, text="  Send a Chao  ")
        self.nb.add(self.tab_passport, text="  Chao Passport  ")
        self.nb.add(self.tab_backups, text="  Backups & Undo  ")
        self.nb.add(self.tab_vmu, text="  Dreamcast Memory Card  ")
        self.nb.add(self.tab_help, text="  Setup & Help  ")

        self._build_send_tab()
        self._build_vmu_tab()
        self._build_help_tab()

    # ------------------------------------------------------------------
    # Tab 1: Send a Chao (Two-Pane Transporter + Animated Pad)
    # ------------------------------------------------------------------

    def _build_send_tab(self) -> None:
        banner = tk.Label(
            self.tab_send,
            text="Step 1: Open two saves   ->   Step 2: Click a Chao or Egg   ->   Step 3: Click Send!",
            bg="#DBEAFE",
            fg="#1E3A8A",
            font=("Segoe UI", 10, "bold"),
            pady=6,
        )
        banner.pack(fill=tk.X, pady=(0, 8))

        cols = ttk.Frame(self.tab_send)
        cols.pack(fill=tk.BOTH, expand=True)
        cols.columnconfigure(0, weight=1, uniform="side")
        cols.columnconfigure(1, weight=0, minsize=352)
        cols.columnconfigure(2, weight=1, uniform="side")
        cols.rowconfigure(0, weight=1)

        self.left_pane = ConsolePane(
            cols,
            title="Game 1",
            on_open_clicked=lambda: self._open_save_for_pane(self.left_pane),
            on_recent_selected=lambda p: self._load_into_pane(self.left_pane, p),
            on_new_vmu_clicked=lambda: self._create_blank_vmu_for_pane(self.left_pane),
            on_slot_selected=self._on_slot_clicked,
        )
        self.left_pane.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        center = ttk.Frame(cols)
        center.grid(row=0, column=1, sticky="nsew", padx=4)

        self.chao_card = ChaoCard(center, art_loader=self.art_loader)
        self.chao_card.pack(fill=tk.X)

        self.transporter = TransporterPad(center, art_loader=self.art_loader, width=320, height=106)
        self.transporter.pack(fill=tk.X, pady=(6, 0))

        action_card = ttk.Frame(center, style="Card.TFrame", padding=10)
        action_card.pack(fill=tk.X, pady=(6, 0))

        btn_row = ttk.Frame(action_card, style="Card.TFrame")
        btn_row.pack(fill=tk.X)
        ttk.Button(
            btn_row,
            text="Send Chao  ->",
            style="Send.TButton",
            command=lambda: self._do_transfer(self.left_pane, self.right_pane, direction="right"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            btn_row,
            text="<-  Send Chao",
            style="Send.TButton",
            command=lambda: self._do_transfer(self.right_pane, self.left_pane, direction="left"),
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        ttk.Checkbutton(
            action_card,
            text="Bring back saved traits automatically (Passport)",
            variable=self.restore_traits_var,
            style="Card.TCheckbutton",
            command=self._save_toggles,
        ).pack(anchor="w", pady=(8, 2))

        ttk.Checkbutton(
            action_card,
            text="Advanced: Keep a Copy in Both Games",
            variable=self.copy_mode_var,
            style="Card.TCheckbutton",
            command=self._save_toggles,
        ).pack(anchor="w", pady=(0, 6))

        tk.Label(
            action_card,
            text="Move is default (like a real link cable). Backups are saved automatically.",
            bg="#DCFCE7",
            fg="#166534",
            font=("Segoe UI", 8, "bold"),
            pady=4,
            padx=6,
        ).pack(fill=tk.X)

        self.right_pane = ConsolePane(
            cols,
            title="Game 2",
            on_open_clicked=lambda: self._open_save_for_pane(self.right_pane),
            on_recent_selected=lambda p: self._load_into_pane(self.right_pane, p),
            on_new_vmu_clicked=lambda: self._create_blank_vmu_for_pane(self.right_pane),
            on_slot_selected=self._on_slot_clicked,
        )
        self.right_pane.grid(row=0, column=2, sticky="nsew", padx=(8, 0))

        footer = ttk.Frame(self.tab_send)
        footer.pack(fill=tk.X, pady=(6, 0))
        self.status_lbl = ttk.Label(footer, text="Ready! Open two saves to begin.", foreground=TEXT_MUTED)
        self.status_lbl.pack(side=tk.LEFT)
        self.log_toggle_btn = ttk.Button(
            footer,
            text="Show Activity Log",
            style="Soft.TButton",
            command=self._toggle_log,
        )
        self.log_toggle_btn.pack(side=tk.RIGHT)

        self.log_box = scrolledtext.ScrolledText(self.tab_send, height=6, font=("Consolas", 9), bg=BG_CARD)

    def _toggle_log(self) -> None:
        if self.log_visible.get():
            self.log_box.pack_forget()
            self.log_visible.set(False)
            self.log_toggle_btn.config(text="Show Activity Log")
        else:
            self.log_box.pack(fill=tk.X, pady=(4, 0))
            self.log_visible.set(True)
            self.log_toggle_btn.config(text="Hide Activity Log")

    def _append_log(self, text: str) -> None:
        self.log_box.insert(tk.END, text + "\n")
        self.log_box.see(tk.END)
        lines = text.splitlines()
        if lines:
            self.status_lbl.config(text=lines[-1][:95])

    def _save_toggles(self) -> None:
        self.cfg.authentic_move = not self.copy_mode_var.get()
        self.cfg.auto_sidecar = self.restore_traits_var.get()
        if hasattr(self.cfg, "allow_copy_mode"):
            self.cfg.allow_copy_mode = self.copy_mode_var.get()
        save_config(self.cfg)

    def _refresh_recent_lists(self) -> None:
        self.left_pane.set_recent_files(self.cfg.recent_files)
        self.right_pane.set_recent_files(self.cfg.recent_files)

    def _refresh_discovered_saves(self) -> None:
        extra = list(getattr(self.cfg, "extra_scan_dirs", []) or [])
        saves = _discover_saves_safe(extra)
        self.left_pane.set_discovered_saves(saves)
        self.right_pane.set_discovered_saves(saves)

    def _on_slot_clicked(self, slot: SlotInfo | None) -> None:
        if slot is None or slot.chao is None:
            self.chao_card.show_empty("Empty spot (ready to receive a Chao!)")
            self.transporter.set_chao(None)
            self._active_chao_is_egg = False
        else:
            self.chao_card.show_chao(slot.chao)
            self.transporter.set_chao(slot.chao)
            self._active_chao_is_egg = slot.chao.is_egg

    def _open_save_for_pane(self, pane: ConsolePane) -> None:
        try:
            if pane.summary is not None and pane.summary.path.parent.exists():
                init_dir: str | None = str(pane.summary.path.parent)
            elif self.cfg.last_dir and Path(self.cfg.last_dir).exists():
                init_dir = self.cfg.last_dir
            else:
                init_dir = None
            chosen = filedialog.askopenfilename(
                title="Pick a Chao Game Save File",
                initialdir=init_dir,
                filetypes=SUPPORTED_FILETYPES,
            )
            if chosen:
                self._load_into_pane(pane, Path(chosen))
        except Exception as exc:
            messagebox.showerror("Could Not Open Save", str(exc))

    def _load_into_pane(self, pane: ConsolePane, path: Path) -> None:
        try:
            summary = list_save_slots(path)
            rp = path.resolve()
            self.left_pane._friendly_cache[rp] = summary.friendly_game
            self.right_pane._friendly_cache[rp] = summary.friendly_game
            pane.load_summary(summary)
            self.cfg.add_recent(path)
            save_config(self.cfg)
            self._refresh_recent_lists()
            self._append_log(f"Opened {path.name} ({summary.friendly_game})")
        except Exception as exc:
            messagebox.showerror("Could Not Open Save", f"Could not read {path.name}:\n\n{exc}")

    def _create_blank_vmu_for_pane(self, pane: ConsolePane) -> None:
        try:
            init_dir = self.cfg.last_dir if (self.cfg.last_dir and Path(self.cfg.last_dir).exists()) else None
            chosen = filedialog.asksaveasfilename(
                title="Create a New Blank Dreamcast Memory Card",
                initialdir=init_dir,
                defaultextension=".bin",
                initialfile="vmu_chao_transporter.bin",
                filetypes=[("Dreamcast Memory Card", "*.bin")],
            )
            if not chosen:
                return
            p = Path(chosen)
            VmuImage.create_formatted().save(p)
            self._load_into_pane(pane, p)
        except Exception as exc:
            messagebox.showerror("Could Not Create Memory Card", str(exc))

    def _donor_for_target(self, target: str) -> Path | None:
        if target == "dc-sa2-vm":
            p = Path(self.sa2_donor_var.get().strip())
            return p if p.is_file() else None
        if target == "dc-sa1-vm":
            p = Path(self.sa1_donor_var.get().strip())
            return p if p.is_file() else None
        return None

    def _toolbar_undo(self) -> None:
        self.tab_backups.undo_last()

    def _on_backup_restored(self, logs: list[str]) -> None:
        for line in logs:
            self._append_log(line)
        for pane in (self.left_pane, self.right_pane):
            if pane.summary is not None and pane.summary.path.is_file():
                self._load_into_pane(pane, pane.summary.path)
        self.tab_passport.refresh()

    def _do_transfer(self, src_pane: ConsolePane, dst_pane: ConsolePane, direction: str = "right") -> None:
        if src_pane.summary is None or dst_pane.summary is None:
            messagebox.showinfo("Open Two Saves First", "Please open a save in both Game 1 and Game 2 first!")
            return

        src_slot = src_pane.selected_slot()
        if src_slot is None or src_slot.chao is None:
            messagebox.showinfo("Pick a Chao", "Please click on a Chao or Egg (not an Empty Spot) to send!")
            return

        try:
            target, dst_slot_idx = dst_pane.resolve_target_mode()
            src_path = src_pane.summary.path
            dst_path = dst_pane.summary.path
            copy_only = bool(self.copy_mode_var.get())
            source_egg = bool(src_slot.chao.is_egg)
            dest_garden = dst_pane.selected_dest_garden()

            preview = _call_with_supported_kwargs(
                preview_transfer,
                source=src_path,
                dest=dst_path,
                target=target,
                source_slot=src_slot.slot_index,
                source_container=src_slot.container,
                source_egg=source_egg,
                dest_slot=dst_slot_idx,
                dest_garden=dest_garden,
                copy_only=copy_only,
                auto_restore=bool(self.restore_traits_var.get()),
            )

            donor = self._donor_for_target(target)
            if target in ("dc-sa2-vm", "dc-sa1-vm") and donor is None:
                has_existing = (
                    (target == "dc-sa2-vm" and dst_pane.summary.has_sa2_vm)
                    or (target == "dc-sa1-vm" and dst_pane.summary.has_sa1_vm)
                )
                if not has_existing:
                    messagebox.showwarning(
                        "One-Time Setup Needed",
                        "To send to the Dreamcast Chao Transporter, please pick your "
                        "ChaoAdventure2.vms (or ChaoAdventure.vms) file once in the 'Setup & Help' tab.",
                    )
                    self.nb.select(self.tab_help)
                    return

            mode_text = "Keep a Copy in Both Games" if copy_only else "Move Chao (clears old spot)"
            dest_desc = (
                "Dreamcast Chao Transporter (pick up at the Transporter machine in-game!)"
                if target in ("dc-sa2-vm", "dc-sa1-vm")
                else dst_pane.summary.friendly_game
            )
            summary_lines = [
                f"Chao: {preview.chao.display_name()} ({preview.chao.type_name()})",
                f"From: {src_pane.summary.friendly_game} ({src_path.name})",
                f"To:   {dest_desc} ({dst_path.name})",
            ]
            if dest_garden is not None:
                summary_lines.append(f"Garden: {garden_name(dest_garden)}")
            summary_lines.extend([
                f"Mode: {mode_text}",
                "Safety: Timestamped backup will be saved before any changes.",
            ])

            sidecar_to_use = preview.detected_sidecar if self.restore_traits_var.get() else None
            restored_note: str | None = None
            if sidecar_to_use is not None:
                restored_note = "Saved Passport/sidecar traits were found and will be restored automatically!"

            is_exp = bool(getattr(preview, "is_experimental", False))
            in_use_warning = getattr(preview, "in_use_warning", None) or None

            dlg = ConfirmTransferDialog(
                self,
                title="Confirm Transfer",
                summary_lines=summary_lines,
                warnings=list(preview.warnings),
                restored_note=restored_note,
                is_experimental=is_exp,
                experimental_label=f"I understand '{target}' is EXPERIMENTAL and want to continue.",
                in_use_warning=in_use_warning,
            )
            if dlg.result is None:
                return

            logs = _call_with_supported_kwargs(
                transfer_chao,
                source=src_path,
                dest=dst_path,
                target=target,
                donor=donor,
                source_slot=src_slot.slot_index,
                source_container=src_slot.container,
                source_egg=source_egg,
                dest_slot=dst_slot_idx,
                dest_garden=dest_garden,
                copy_only=copy_only,
                sidecar_restore=sidecar_to_use,
                auto_restore=bool(self.restore_traits_var.get()),
                allow_experimental=dlg.result["allow_experimental"],
                ignore_in_use=dlg.result["ignore_in_use"],
            )
            for line in logs:
                self._append_log(line)

            def _after_warp() -> None:
                self._load_into_pane(src_pane, src_path)
                self._load_into_pane(dst_pane, dst_path)
                self.tab_passport.refresh()
                self.tab_backups.refresh()
                success_note = (
                    f"{preview.chao.display_name()} is on its way!\n\n"
                    + (
                        "Boot Sonic Adventure 2 / Sonic Adventure in Flycast and walk up to "
                        "the Chao Transporter machine in the garden to pick up your Chao!"
                        if target in ("dc-sa2-vm", "dc-sa1-vm")
                        else "Load your save in the emulator to play with your Chao!"
                    )
                )
                messagebox.showinfo("Chao Sent!", success_note)

            self.chao_card.show_chao(src_slot.chao)
            self.transporter.set_chao(src_slot.chao)
            self.transporter.play_warp(direction=direction, on_done=_after_warp)
        except Exception as exc:
            self._append_log(f"ERROR: {exc}")
            messagebox.showerror("Transfer Could Not Finish", str(exc))

    # ------------------------------------------------------------------
    # Tab 4: Dreamcast Memory Card (Friendly VMU Manager)
    # ------------------------------------------------------------------

    def _build_vmu_tab(self) -> None:
        top = ttk.Frame(self.tab_vmu)
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(top, text="Open Dreamcast Memory Card (.bin)", style="Primary.TButton", command=self._vmu_open).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(top, text="Make Blank Memory Card", style="Soft.TButton", command=self._vmu_new).pack(side=tk.LEFT)
        self.vmu_title_lbl = ttk.Label(top, text="No memory card open", foreground=TEXT_MUTED)
        self.vmu_title_lbl.pack(side=tk.RIGHT)

        space_card = ttk.Frame(self.tab_vmu, style="Card.TFrame", padding=10)
        space_card.pack(fill=tk.X, pady=(0, 8))
        self.vmu_space_lbl = ttk.Label(space_card, text="Memory Card Space: -- / 200 blocks used", style="Card.TLabel")
        self.vmu_space_lbl.pack(anchor="w")
        self.vmu_space_bar = tk.Canvas(space_card, height=16, bg="#E2E8F0", highlightthickness=0)
        self.vmu_space_bar.pack(fill=tk.X, pady=(4, 0))

        list_card = ttk.Frame(self.tab_vmu, style="Card.TFrame", padding=8)
        list_card.pack(fill=tk.BOTH, expand=True)
        self.vmu_tree = ttk.Treeview(list_card, columns=("name", "kind", "blocks"), show="headings", height=12)
        self.vmu_tree.heading("name", text="Save File Name")
        self.vmu_tree.heading("kind", text="Type")
        self.vmu_tree.heading("blocks", text="Size (Blocks)")
        self.vmu_tree.column("name", width=260)
        self.vmu_tree.column("kind", width=160)
        self.vmu_tree.column("blocks", width=120)
        sb = ttk.Scrollbar(list_card, orient=tk.VERTICAL, command=self.vmu_tree.yview)
        self.vmu_tree.configure(yscrollcommand=sb.set)
        self.vmu_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        btns = ttk.Frame(self.tab_vmu)
        btns.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(btns, text="Save File to PC (.VMS)", style="Primary.TButton", command=self._vmu_extract).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(
            btns,
            text="Export Pack (.VMS + .VMI + .DCI)",
            style="Soft.TButton",
            command=self._vmu_export_pack,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="Add File (.VMS)", style="Soft.TButton", command=self._vmu_inject).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(btns, text="Delete Selected", style="Soft.TButton", command=self._vmu_delete).pack(side=tk.RIGHT)

    def _vmu_open(self) -> None:
        try:
            chosen = filedialog.askopenfilename(
                title="Open Dreamcast Memory Card",
                filetypes=[("Dreamcast Memory Card", "*.bin"), ("All Files", "*.*")],
            )
            if chosen:
                self._vmu_load(Path(chosen))
        except Exception as exc:
            messagebox.showerror("Could Not Open Memory Card", str(exc))

    def _vmu_new(self) -> None:
        try:
            chosen = filedialog.asksaveasfilename(
                title="Make Blank Dreamcast Memory Card",
                defaultextension=".bin",
                initialfile="vmu_blank.bin",
                filetypes=[("Dreamcast Memory Card", "*.bin")],
            )
            if chosen:
                p = Path(chosen)
                VmuImage.create_formatted().save(p)
                self._vmu_load(p)
        except Exception as exc:
            messagebox.showerror("Could Not Create Memory Card", str(exc))

    def _vmu_load(self, path: Path) -> None:
        try:
            self._vmu_img = VmuImage.from_file(path)
            self._vmu_path = path
            self._vmu_refresh()
        except Exception as exc:
            messagebox.showerror("Could Not Open Memory Card", str(exc))

    def _vmu_refresh(self) -> None:
        if self._vmu_img is None or self._vmu_path is None:
            return
        free = self._vmu_img.free_blocks()
        used = VMU_USER_BLOCKS - free
        self.vmu_title_lbl.config(text=self._vmu_path.name)
        self.vmu_space_lbl.config(text=f"Memory Card Space: {used} / {VMU_USER_BLOCKS} blocks used ({free} free)")
        self.vmu_space_bar.delete("all")
        w = max(400, int(self.vmu_space_bar.winfo_width() or 600))
        fill_w = int(w * (used / VMU_USER_BLOCKS))
        color = "#EF4444" if free < 20 else ("#F59E0B" if free < 60 else SONIC_BLUE)
        self.vmu_space_bar.create_rectangle(0, 0, fill_w, 16, fill=color, outline="")

        self.vmu_tree.delete(*self.vmu_tree.get_children())
        for e in self._vmu_img.list_entries():
            kind = "VMU Mini-Game" if e.is_game else "Game Save"
            self.vmu_tree.insert("", tk.END, values=(e.filename, kind, f"{e.block_count} blocks"))

    def _vmu_selected_name(self) -> str | None:
        sel = self.vmu_tree.selection()
        if not sel:
            return None
        return str(self.vmu_tree.item(sel[0], "values")[0])

    def _vmu_extract(self) -> None:
        try:
            if self._vmu_img is None:
                return
            name = self._vmu_selected_name()
            if not name:
                messagebox.showinfo("Pick a File", "Click a file in the list first.")
                return
            out = filedialog.asksaveasfilename(defaultextension=".VMS", initialfile=f"{name.strip()}.VMS")
            if out:
                Path(out).write_bytes(self._vmu_img.extract_file(name))
                messagebox.showinfo("Saved!", f"Saved {name.strip()} to {Path(out).name}.")
        except Exception as exc:
            messagebox.showerror("Could Not Export File", str(exc))

    def _vmu_export_pack(self) -> None:
        try:
            if self._vmu_img is None:
                return
            name = self._vmu_selected_name()
            if not name:
                messagebox.showinfo("Pick a File", "Click a file in the list first.")
                return
            folder = filedialog.askdirectory(title="Choose Folder for .VMS + .VMI + .DCI Export")
            if not folder:
                return
            entry = self._vmu_img.find_entry(name)
            if entry is None:
                return
            vms = self._vmu_img.extract_file(name)
            stem = name.strip()[:8].upper()
            out_dir = Path(folder)
            (out_dir / f"{stem}.VMS").write_bytes(vms)
            (out_dir / f"{stem}.VMI").write_bytes(
                build_vmi(stem, len(vms), entry.filename, entry.filename, is_game=entry.is_game)
            )
            (out_dir / f"{stem}.DCI").write_bytes(build_dci(vms, entry.filename, is_game=entry.is_game))
            messagebox.showinfo("Exported!", f"Exported {stem}.VMS, {stem}.VMI, and {stem}.DCI!")
        except Exception as exc:
            messagebox.showerror("Could Not Export Pack", str(exc))

    def _vmu_inject(self) -> None:
        try:
            if self._vmu_img is None or self._vmu_path is None:
                return
            vms_file = filedialog.askopenfilename(filetypes=[("Dreamcast VMS", "*.vms"), ("All Files", "*.*")])
            if not vms_file:
                return
            p = Path(vms_file)
            data = p.read_bytes()
            is_game = len(data) == 65536 and b"CHAO" in data[0x200:0x230]
            fname = (
                "SONIC2____VM"
                if b"CHAO ADV 2" in data[0x200:0x230]
                else ("SONICADV__VM" if b"CHAO_ADVENTURE" in data[0x200:0x230] else p.stem.upper()[:12])
            )
            backup_file(self._vmu_path)
            self._vmu_img.inject_file(fname, data, is_game=is_game, overwrite=True)
            self._vmu_img.save(self._vmu_path)
            self._vmu_refresh()
            messagebox.showinfo("Added!", f"Added {fname} to {self._vmu_path.name} (backup saved).")
        except Exception as exc:
            messagebox.showerror("Could Not Add File", str(exc))

    def _vmu_delete(self) -> None:
        try:
            if self._vmu_img is None or self._vmu_path is None:
                return
            name = self._vmu_selected_name()
            if not name:
                return
            if not messagebox.askyesno(
                "Delete File?",
                f"Remove {name.strip()} from {self._vmu_path.name}? (A .bak backup will be saved.)",
            ):
                return
            backup_file(self._vmu_path)
            self._vmu_img.delete_file(name)
            self._vmu_img.save(self._vmu_path)
            self._vmu_refresh()
        except Exception as exc:
            messagebox.showerror("Could Not Delete File", str(exc))

    # ------------------------------------------------------------------
    # Tab 5: Setup & Friendly How-To Guide
    # ------------------------------------------------------------------

    def _build_help_tab(self) -> None:
        guide = ttk.Frame(self.tab_help, style="Card.TFrame", padding=14)
        guide.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(guide, text="How to Send Your Chao (Easy Guide)", style="CardTitle.TLabel").pack(anchor="w")
        steps_text = (
            "1. Open your first save on the Left (GBA, GameCube .gci, Dreamcast, or NGPC).\n"
            "2. Open your second save on the Right (or click '+ Blank VMU' to make a fresh Dreamcast memory card).\n"
            "3. Click the Chao or Egg you want to send so it appears in the middle Chao Card.\n"
            "4. Click the big green 'Send Chao ->' button to watch it beam across!\n\n"
            "Picking up your Chao on Dreamcast:\n"
            "  - Start Sonic Adventure 2 (or Sonic Adventure) with that memory card loaded in Flycast.\n"
            "  - Walk into the Chao Garden and step up to the Chao Transporter machine.\n"
            "  - Choose 'Pick Up' (or 'Receive from VMU') to bring your Chao into your 3D Garden!\n\n"
            "What are Dreamcast Chao Transporter files (ChaoAdventure2.vms / ChaoAdventure.vms)?\n"
            "  - These are the little VMU minigame files that carry ONE Chao like a travel suitcase between\n"
            "    your Dreamcast memory card and the game's Chao Transporter machine. They are the safest way\n"
            "    to send a Chao into Dreamcast without editing your whole 24-Chao garden save directly.\n"
            "  - If you only edit your garden save (.dci or SONIC2___ALF) directly, you do NOT need them!"
        )
        ttk.Label(guide, text=steps_text, style="Card.TLabel", justify=tk.LEFT).pack(anchor="w", pady=(6, 0))

        # External Art Pack configuration
        art_card = ttk.Frame(self.tab_help, style="Card.TFrame", padding=14)
        art_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(art_card, text="External Sprite Art Pack (Optional)", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            art_card,
            text=(
                "Chao Bridge ships with clean minimalist badges and zero copyrighted sprites inside the repo. "
                "To enable animated GBA Chao & Egg sprites, either extract them locally from ANY region/version "
                "of Sonic Advance, Sonic Advance 2, Sonic Pinball Party, or a Tiny Chao Garden multiboot .gba ROM, "
                "or import an externally hosted chao-bridge-art.zip."
            ),
            style="CardMuted.TLabel",
            wraplength=760,
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(2, 8))

        art_btn_row = ttk.Frame(art_card, style="Card.TFrame")
        art_btn_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            art_btn_row,
            text="Extract from GBA ROM...",
            style="Send.TButton",
            command=self._extract_art_from_rom,
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            art_btn_row,
            text="Import Art Pack (.zip)...",
            style="Soft.TButton",
            command=self._import_art_zip,
        ).pack(side=tk.LEFT, padx=(0, 8))
        self.art_badge = tk.Label(art_btn_row, text="Badges Only", width=14, font=("Segoe UI", 9, "bold"), pady=2)
        self.art_badge.pack(side=tk.RIGHT)

        art_row = ttk.Frame(art_card, style="Card.TFrame")
        art_row.pack(fill=tk.X)
        ttk.Label(art_row, text="Art Pack Folder:", style="Card.TLabel", width=18).pack(side=tk.LEFT)
        ttk.Entry(art_row, textvariable=self.art_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(art_row, text="Browse Folder...", style="Soft.TButton", command=self._pick_art_dir).pack(
            side=tk.LEFT
        )
        self.art_status_lbl = ttk.Label(art_card, text="", style="CardMuted.TLabel")
        self.art_status_lbl.pack(anchor="w", pady=(6, 0))

        donors = ttk.Frame(self.tab_help, style="Card.TFrame", padding=14)
        donors.pack(fill=tk.X)
        ttk.Label(donors, text="Dreamcast Chao Transporter Files (Auto-Detected)", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            donors,
            text="These are filled in automatically when found. You only need to browse if a badge says 'Needs File'.",
            style="CardMuted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        self.sa2_badge = self._donor_row(donors, "Sonic Adventure 2 (ChaoAdventure2.vms):", self.sa2_donor_var, "sa2")
        self.sa1_badge = self._donor_row(donors, "Sonic Adventure 1 (ChaoAdventure.vms):", self.sa1_donor_var, "sa1")

    def _apply_installed_art_dir(self, installed_dir: Path) -> None:
        self.art_dir_var.set(str(installed_dir))
        if hasattr(self.cfg, "art_pack_dir"):
            self.cfg.art_pack_dir = str(installed_dir)
            save_config(self.cfg)
        self.art_loader.reload(str(installed_dir))
        self.chao_card.refresh_art()
        self._refresh_art_badge()

    def _extract_art_from_rom(self) -> None:
        try:
            chosen = filedialog.askopenfilename(
                title="Select Any Sonic Advance / SA2 / Pinball Party GBA ROM",
                filetypes=[("Game Boy Advance ROM", "*.gba"), ("All Files", "*.*")],
            )
            if not chosen:
                return
            from .sprite_extractor import install_art_pack_from_rom

            dest_dir, count, label = install_art_pack_from_rom(Path(chosen))
            self._apply_installed_art_dir(dest_dir)
            messagebox.showinfo(
                "Sprites Extracted!",
                f"Extracted {count} Chao & Egg sprites from {label}.\n\nInstalled to:\n{dest_dir}",
            )
        except Exception as exc:
            messagebox.showerror("Could Not Extract Sprites", str(exc))

    def _import_art_zip(self) -> None:
        try:
            chosen = filedialog.askopenfilename(
                title="Select External chao-bridge-art.zip",
                filetypes=[("Chao Bridge Art Pack", "*.zip"), ("All Files", "*.*")],
            )
            if not chosen:
                return
            from .sprite_extractor import install_art_pack_from_zip

            dest_dir, count = install_art_pack_from_zip(Path(chosen))
            self._apply_installed_art_dir(dest_dir)
            messagebox.showinfo(
                "Art Pack Imported!",
                f"Imported {count} Chao & Egg sprites.\n\nInstalled to:\n{dest_dir}",
            )
        except Exception as exc:
            messagebox.showerror("Could Not Import Art Pack", str(exc))

    def _pick_art_dir(self) -> None:
        try:
            chosen = filedialog.askdirectory(title="Select chao-bridge-art Folder (contains manifest.json)")
            if not chosen:
                return
            self._apply_installed_art_dir(Path(chosen))
        except Exception as exc:
            messagebox.showerror("Could Not Load Art Pack", str(exc))

    def _refresh_art_badge(self) -> None:
        if self.art_loader.is_loaded:
            self.art_badge.config(text="Art Loaded!", bg="#DCFCE7", fg="#166534")
        else:
            self.art_badge.config(text="Minimal Mode", bg=WARN_BG, fg=WARN_TEXT)
        self.art_status_lbl.config(text=f"Status: {self.art_loader.status_text}")

    def _donor_row(self, parent: ttk.Frame, label: str, var: tk.StringVar, which: str) -> tk.Label:
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill=tk.X, pady=4)
        ttk.Label(row, text=label, style="Card.TLabel", width=36).pack(side=tk.LEFT)
        ttk.Entry(row, textvariable=var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(row, text="Browse...", style="Soft.TButton", command=lambda: self._pick_donor(var, which)).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        badge = tk.Label(row, text="Ready!", width=11, font=("Segoe UI", 9, "bold"), pady=2)
        badge.pack(side=tk.RIGHT)
        return badge

    def _pick_donor(self, var: tk.StringVar, which: str) -> None:
        try:
            chosen = filedialog.askopenfilename(filetypes=[("Dreamcast VMS", "*.vms"), ("All Files", "*.*")])
            if not chosen:
                return
            var.set(chosen)
            if which == "sa2":
                self.cfg.donor_sa2_vm = chosen
            else:
                self.cfg.donor_sa1_vm = chosen
            save_config(self.cfg)
            self._refresh_donor_badges()
        except Exception as exc:
            messagebox.showerror("Could Not Select File", str(exc))

    def _refresh_donor_badges(self) -> None:
        for var, badge in ((self.sa2_donor_var, self.sa2_badge), (self.sa1_donor_var, self.sa1_badge)):
            ok = bool(var.get().strip()) and Path(var.get().strip()).is_file()
            if ok:
                badge.config(text="Ready!", bg="#DCFCE7", fg="#166534")
            else:
                badge.config(text="Needs File", bg=WARN_BG, fg=WARN_TEXT)


def launch_gui() -> None:
    app = ChaoBridgeApp()
    app.mainloop()
