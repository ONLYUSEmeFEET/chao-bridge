"""Kid-friendly, zero-dependency Tkinter desktop GUI for Chao Bridge."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .cli import (
    SlotInfo,
    list_save_slots,
    preview_transfer,
    transfer_chao,
)
from .config import BridgeConfig, load_config, save_config
from .gba_tcg import backup_file
from .gui_widgets import (
    BG_CARD,
    BG_SKY,
    MEADOW_GREEN,
    SONIC_BLUE,
    TEXT_MAIN,
    TEXT_MUTED,
    WARN_BG,
    WARN_TEXT,
    ChaoCard,
    ConsolePane,
    apply_chao_theme,
)
from .vmu_fs import VMU_USER_BLOCKS, VmuImage, build_dci, build_vmi

SUPPORTED_FILETYPES = [
    ("All Chao Game Saves", "*.sav *.srm *.sps *.xps *.bin *.vms *.dci *.ngf *.flash"),
    ("Game Boy Advance Saves", "*.sav *.srm *.sps *.xps"),
    ("Dreamcast Memory Cards & Files", "*.bin *.vms *.dci"),
    ("Neo Geo Pocket Saves", "*.ngf *.flash"),
    ("All Files", "*.*"),
]


class ChaoBridgeApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Chao Bridge - Send Your Chao Between Games!")
        self.geometry("1080x680")
        self.minsize(960, 620)
        apply_chao_theme(self)

        self.cfg: BridgeConfig = load_config()
        self.move_var = tk.BooleanVar(value=self.cfg.authentic_move)
        self.restore_traits_var = tk.BooleanVar(value=self.cfg.auto_sidecar)
        self.log_visible = tk.BooleanVar(value=False)

        self.sa2_donor_var = tk.StringVar(value=self.cfg.donor_sa2_vm)
        self.sa1_donor_var = tk.StringVar(value=self.cfg.donor_sa1_vm)

        self._vmu_path: Path | None = None
        self._vmu_img: VmuImage | None = None

        self._build_ui()
        self._refresh_recent_lists()
        self._refresh_donor_badges()

    def _build_ui(self) -> None:
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=(8, 6))

        self.tab_send = ttk.Frame(self.nb, padding=8)
        self.tab_vmu = ttk.Frame(self.nb, padding=10)
        self.tab_help = ttk.Frame(self.nb, padding=12)

        self.nb.add(self.tab_send, text="  Send a Chao  ")
        self.nb.add(self.tab_vmu, text="  Dreamcast Memory Card  ")
        self.nb.add(self.tab_help, text="  Setup & Help  ")

        self._build_send_tab()
        self._build_vmu_tab()
        self._build_help_tab()

    # ------------------------------------------------------------------
    # Tab 1: Send a Chao (Kid-Friendly Two-Pane Transporter)
    # ------------------------------------------------------------------

    def _build_send_tab(self) -> None:
        # Friendly 1 -> 2 -> 3 guide banner
        banner = tk.Label(
            self.tab_send,
            text="Step 1: Open two game saves     ->     Step 2: Click a Chao     ->     Step 3: Click Send Chao!",
            bg="#DBEAFE",
            fg="#1E3A8A",
            font=("Segoe UI", 10, "bold"),
            pady=7,
        )
        banner.pack(fill=tk.X, pady=(0, 8))

        # Main 3-column workspace
        cols = ttk.Frame(self.tab_send)
        cols.pack(fill=tk.BOTH, expand=True)
        cols.columnconfigure(0, weight=1, uniform="side")
        cols.columnconfigure(1, weight=0, minsize=340)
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

        # Center column: Visual Chao Card + Big Send Buttons + Safety Note
        center = ttk.Frame(cols)
        center.grid(row=0, column=1, sticky="nsew", padx=4)

        self.chao_card = ChaoCard(center)
        self.chao_card.pack(fill=tk.X)

        action_card = ttk.Frame(center, style="Card.TFrame", padding=10)
        action_card.pack(fill=tk.X, pady=(8, 0))

        btn_row = ttk.Frame(action_card, style="Card.TFrame")
        btn_row.pack(fill=tk.X)
        ttk.Button(
            btn_row,
            text="Send Chao  ->",
            style="Send.TButton",
            command=lambda: self._do_transfer(self.left_pane, self.right_pane),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            btn_row,
            text="<-  Send Chao",
            style="Send.TButton",
            command=lambda: self._do_transfer(self.right_pane, self.left_pane),
        ).pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        ttk.Checkbutton(
            action_card,
            text="Move Chao (like a real link cable)",
            variable=self.move_var,
            style="Card.TCheckbutton",
            command=self._save_toggles,
        ).pack(anchor="w", pady=(8, 2))

        ttk.Checkbutton(
            action_card,
            text="Bring back special GBA traits when returning",
            variable=self.restore_traits_var,
            style="Card.TCheckbutton",
            command=self._save_toggles,
        ).pack(anchor="w", pady=(0, 6))

        tk.Label(
            action_card,
            text="Don't worry! A safety backup (.bak) is always saved automatically.",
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

        # Collapsible Activity Log footer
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
        self.status_lbl.config(text=text.splitlines()[-1][:95])

    def _save_toggles(self) -> None:
        self.cfg.authentic_move = self.move_var.get()
        self.cfg.auto_sidecar = self.restore_traits_var.get()
        save_config(self.cfg)

    def _refresh_recent_lists(self) -> None:
        self.left_pane.set_recent_files(self.cfg.recent_files)
        self.right_pane.set_recent_files(self.cfg.recent_files)

    def _on_slot_clicked(self, slot: SlotInfo | None) -> None:
        if slot is None or slot.chao is None:
            self.chao_card.show_empty("Empty spot (ready to receive a Chao!)")
        else:
            self.chao_card.show_chao(slot.chao)

    def _open_save_for_pane(self, pane: ConsolePane) -> None:
        init_dir = self.cfg.last_dir if (self.cfg.last_dir and Path(self.cfg.last_dir).exists()) else None
        chosen = filedialog.askopenfilename(
            title="Pick a Chao Game Save File",
            initialdir=init_dir,
            filetypes=SUPPORTED_FILETYPES,
        )
        if chosen:
            self._load_into_pane(pane, Path(chosen))

    def _load_into_pane(self, pane: ConsolePane, path: Path) -> None:
        try:
            summary = list_save_slots(path)
            pane.load_summary(summary)
            self.cfg.add_recent(path)
            save_config(self.cfg)
            self._refresh_recent_lists()
            self._append_log(f"Opened {path.name} ({summary.friendly_game})")
        except Exception as exc:
            messagebox.showerror("Could Not Open Save", f"Could not read {path.name}:\n\n{exc}")

    def _create_blank_vmu_for_pane(self, pane: ConsolePane) -> None:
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

    def _donor_for_target(self, target: str) -> Path | None:
        if target == "dc-sa2-vm":
            p = Path(self.sa2_donor_var.get().strip())
            return p if p.is_file() else None
        if target == "dc-sa1-vm":
            p = Path(self.sa1_donor_var.get().strip())
            return p if p.is_file() else None
        return None

    def _do_transfer(self, src_pane: ConsolePane, dst_pane: ConsolePane) -> None:
        if src_pane.summary is None or dst_pane.summary is None:
            messagebox.showinfo("Open Two Saves First", "Please open a save in both Game 1 and Game 2 first!")
            return

        src_slot = src_pane.selected_slot()
        if src_slot is None or src_slot.chao is None:
            messagebox.showinfo("Pick a Chao", "Please click on a Chao (not an Empty Spot) to send!")
            return

        try:
            target, dst_slot_idx = dst_pane.resolve_target_mode()
            src_path = src_pane.summary.path
            dst_path = dst_pane.summary.path
            copy_only = not self.move_var.get()

            preview = preview_transfer(
                source=src_path,
                dest=dst_path,
                target=target,
                source_slot=src_slot.slot_index,
                source_container=src_slot.container,
                copy_only=copy_only,
            )

            donor = self._donor_for_target(target)
            # If destination VMU doesn't already have the Transporter file, check donor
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

            # Build friendly confirmation message
            mode_text = "Keep a Copy in Both Games" if copy_only else "Move Chao (clears old spot)"
            dest_desc = (
                "Dreamcast Chao Transporter (pick up at the Transporter machine in-game!)"
                if target in ("dc-sa2-vm", "dc-sa1-vm")
                else f"{dst_pane.summary.friendly_game}"
            )
            msg_lines = [
                f"Chao: {preview.chao.name or '(Unnamed)'} ({preview.chao.type_name()})",
                f"From: {src_pane.summary.friendly_game} ({src_path.name})",
                f"To:   {dest_desc} ({dst_path.name})",
                f"Mode: {mode_text}",
                "Safety: Automatic .bak backup will be saved before any changes.",
            ]
            sidecar_to_use = preview.detected_sidecar if self.restore_traits_var.get() else None
            if sidecar_to_use is not None:
                msg_lines.append("Bonus: Saved GBA traits were found and will be restored!")
            if preview.warnings:
                msg_lines.append("")
                msg_lines.append("Heads up:")
                for w in preview.warnings:
                    msg_lines.append(f"  - {w}")

            if not messagebox.askyesno("Ready to Send Chao?", "\n".join(msg_lines)):
                return

            logs = transfer_chao(
                source=src_path,
                dest=dst_path,
                target=target,
                donor=donor,
                source_slot=src_slot.slot_index,
                source_container=src_slot.container,
                dest_slot=dst_slot_idx,
                copy_only=copy_only,
                sidecar_restore=sidecar_to_use,
            )
            for line in logs:
                self._append_log(line)

            # Reload both panes immediately so the player sees the live result!
            self._load_into_pane(src_pane, src_path)
            self._load_into_pane(dst_pane, dst_path)

            success_note = (
                f"{preview.chao.name or 'Your Chao'} is on its way!\n\n"
                + (
                    "Boot Sonic Adventure 2 / Sonic Adventure in Flycast and walk up to "
                    "the Chao Transporter machine in the garden to pick up your Chao!"
                    if target in ("dc-sa2-vm", "dc-sa1-vm")
                    else "Load your save in the emulator to play with your Chao!"
                )
            )
            messagebox.showinfo("Chao Sent!", success_note)
        except Exception as exc:
            self._append_log(f"ERROR: {exc}")
            messagebox.showerror("Transfer Could Not Finish", str(exc))

    # ------------------------------------------------------------------
    # Tab 2: Dreamcast Memory Card (Friendly VMU Manager)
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

        # Visual Space Used bar
        space_card = ttk.Frame(self.tab_vmu, style="Card.TFrame", padding=10)
        space_card.pack(fill=tk.X, pady=(0, 8))
        self.vmu_space_lbl = ttk.Label(space_card, text="Memory Card Space: -- / 200 blocks used", style="Card.TLabel")
        self.vmu_space_lbl.pack(anchor="w")
        self.vmu_space_bar = tk.Canvas(space_card, height=16, bg="#E2E8F0", highlightthickness=0)
        self.vmu_space_bar.pack(fill=tk.X, pady=(4, 0))

        # File list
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
        chosen = filedialog.askopenfilename(
            title="Open Dreamcast Memory Card",
            filetypes=[("Dreamcast Memory Card", "*.bin"), ("All Files", "*.*")],
        )
        if chosen:
            self._vmu_load(Path(chosen))

    def _vmu_new(self) -> None:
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
        w = max(400, self.vmu_space_bar.winfo_width() or 600)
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

    def _vmu_export_pack(self) -> None:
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
        assert entry is not None
        vms = self._vmu_img.extract_file(name)
        stem = name.strip()[:8].upper()
        out_dir = Path(folder)
        (out_dir / f"{stem}.VMS").write_bytes(vms)
        (out_dir / f"{stem}.VMI").write_bytes(build_vmi(stem, len(vms), entry.filename, entry.filename, is_game=entry.is_game))
        (out_dir / f"{stem}.DCI").write_bytes(build_dci(vms, entry.filename, is_game=entry.is_game))
        messagebox.showinfo("Exported!", f"Exported {stem}.VMS, {stem}.VMI, and {stem}.DCI!")

    def _vmu_inject(self) -> None:
        if self._vmu_img is None or self._vmu_path is None:
            return
        vms_file = filedialog.askopenfilename(filetypes=[("Dreamcast VMS", "*.vms"), ("All Files", "*.*")])
        if not vms_file:
            return
        p = Path(vms_file)
        data = p.read_bytes()
        is_game = len(data) == 65536 and b"CHAO" in data[0x200:0x230]
        fname = "SONIC2____VM" if b"CHAO ADV 2" in data[0x200:0x230] else (
            "SONICADV__VM" if b"CHAO_ADVENTURE" in data[0x200:0x230] else p.stem.upper()[:12]
        )
        try:
            backup_file(self._vmu_path)
            self._vmu_img.inject_file(fname, data, is_game=is_game, overwrite=True)
            self._vmu_img.save(self._vmu_path)
            self._vmu_refresh()
            messagebox.showinfo("Added!", f"Added {fname} to {self._vmu_path.name} (backup saved).")
        except Exception as exc:
            messagebox.showerror("Could Not Add File", str(exc))

    def _vmu_delete(self) -> None:
        if self._vmu_img is None or self._vmu_path is None:
            return
        name = self._vmu_selected_name()
        if not name:
            return
        if not messagebox.askyesno("Delete File?", f"Remove {name.strip()} from {self._vmu_path.name}? (A .bak backup will be saved.)"):
            return
        backup_file(self._vmu_path)
        self._vmu_img.delete_file(name)
        self._vmu_img.save(self._vmu_path)
        self._vmu_refresh()

    # ------------------------------------------------------------------
    # Tab 3: Setup & Friendly How-To Guide
    # ------------------------------------------------------------------

    def _build_help_tab(self) -> None:
        guide = ttk.Frame(self.tab_help, style="Card.TFrame", padding=14)
        guide.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(guide, text="How to Send Your Chao (Easy Guide)", style="CardTitle.TLabel").pack(anchor="w")
        steps_text = (
            "1. Open your first game save on the Left (Game Boy Advance, Dreamcast, or Neo Geo Pocket).\n"
            "2. Open your second game save on the Right (or click '+ Blank VMU' to make a fresh Dreamcast memory card).\n"
            "3. Click the Chao you want to send so it appears in the middle Chao Card.\n"
            "4. Click the big green 'Send Chao ->' button!\n\n"
            "Picking up your Chao on Dreamcast:\n"
            "  - Start Sonic Adventure 2 (or Sonic Adventure) with that memory card loaded in Flycast.\n"
            "  - Walk into the Chao Garden and step up to the Chao Transporter machine.\n"
            "  - Choose 'Pick Up' (or 'Receive from VMU') to bring your Chao into your 3D Garden!"
        )
        ttk.Label(guide, text=steps_text, style="Card.TLabel", justify=tk.LEFT).pack(anchor="w", pady=(6, 0))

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
