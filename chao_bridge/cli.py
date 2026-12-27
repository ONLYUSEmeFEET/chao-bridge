"""Command-line interface and high-level transfer orchestration for chao-bridge."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from .dc_chao import (
    VMU_NAME_SA1_ALF,
    VMU_NAME_SA1_VM,
    VMU_NAME_SA2_ALF,
    VMU_NAME_SA2_VM,
    clear_sa1_alf_slot,
    clear_sa2_alf_slot,
    patch_sa1_alf_slot,
    patch_sa1_vm_capsule,
    patch_sa2_alf_slot,
    patch_sa2_vm_capsule,
    read_sa1_alf_slots,
    read_sa1_vm_capsule,
    read_sa2_alf_slots,
    read_sa2_vm_capsule,
)
from .devanced import write_devanced_chao
from .gba_tcg import atomic_write_bytes, backup_file, clear_gba_chao, patch_gba_chao, read_gba_chao
from .gc_chao import (
    clear_gc_chao_slot,
    detect_gc_variant,
    patch_gc_chao_slot,
    read_gc_chao_slots,
    verify_gc_gci_checksum,
)
from .model import CanonicalChao, adapt_for_target, apply_sidecar_restore, write_sidecar
from .ngpc_tcg import read_ngpc_chao, write_ngpc_chao
from .vmu_fs import VMU_IMAGE_SIZE, VmuImage, build_dci, build_vmi, parse_dci


def detect_file_kind(path: Path) -> str:
    """Auto-detect save container kind from extension and binary contents."""
    low = path.suffix.lower()
    size = path.stat().st_size
    if low in (".sav", ".srm", ".sps", ".xps"):
        return "gba"
    if low in (".ngf", ".flash"):
        return "ngpc"
    if low == ".bin" and size == VMU_IMAGE_SIZE:
        return "dc-vmu"
    if low == ".dci":
        return "dc-dci"
    if low == ".vms":
        return "dc-vms"
    if low == ".gci":
        return "gc-gci"
    # Fallback sniff
    raw = path.read_bytes()
    if b"SNDV" in raw and len(raw) >= 256:
        return "ngpc"
    if len(raw) == VMU_IMAGE_SIZE:
        return "dc-vmu"
    return "gba"


def inspect_path(path: Path) -> str:
    """Inspect any supported save file and return a human-readable report."""
    kind = detect_file_kind(path)
    lines: list[str] = [f"File: {path}  ({path.stat().st_size:,} bytes, detected={kind})"]

    if kind == "gba":
        chao, meta = read_gba_chao(path)
        lines.append(
            f"GBA TCG: magic=0x{meta['magic']:04X} version={meta['save_version']} "
            f"rings={meta['rings']} sector={meta['sector_index']} (off=0x{meta['file_offset']:X})"
        )
        if chao is None:
            lines.append("  [Empty Chao slot]")
        else:
            for l in chao.summary_lines():
                lines.append("  " + l)

    elif kind == "dc-vmu":
        vmu = VmuImage.from_file(path)
        entries = vmu.list_entries()
        lines.append(f"Dreamcast VMU Image: {len(entries)} files, {vmu.free_blocks()} free blocks")
        for e in entries:
            tag = "GAME" if e.is_game else "DATA"
            lines.append(f"  - {e.filename:12s} [{tag}] {e.block_count:3d} blocks (start={e.first_block})")
            if e.filename == VMU_NAME_SA2_VM:
                chao = read_sa2_vm_capsule(vmu.extract_file(e.filename))
                if chao:
                    for l in chao.summary_lines():
                        lines.append("      " + l)
            elif e.filename == VMU_NAME_SA2_ALF:
                for slot_idx, chao in read_sa2_alf_slots(vmu.extract_file(e.filename)):
                    lines.append(f"      Slot {slot_idx:02d}: {chao.name or '(unnamed)'} [{chao.type_name()}] "
                                 f"SWM:{chao.swim_points} FLY:{chao.fly_points} RUN:{chao.run_points} "
                                 f"POW:{chao.power_points} STA:{chao.stamina_points}")
            elif e.filename == VMU_NAME_SA1_ALF:
                for slot_idx, chao in read_sa1_alf_slots(vmu.extract_file(e.filename)):
                    lines.append(f"      Slot {slot_idx:02d}: [{chao.type_name()}] "
                                 f"SWM:{chao.swim_points} FLY:{chao.fly_points} RUN:{chao.run_points} "
                                 f"POW:{chao.power_points}")
            elif e.filename == VMU_NAME_SA1_VM:
                chao = read_sa1_vm_capsule(vmu.extract_file(e.filename))
                if chao:
                    for l in chao.summary_lines():
                        lines.append("      " + l)

    elif kind in ("dc-dci", "dc-vms"):
        if kind == "dc-dci":
            entry, vms = parse_dci(path.read_bytes())
            fname = entry.filename
            lines.append(f"Dreamcast DCI: filename={fname!r} blocks={entry.block_count}")
        else:
            vms = path.read_bytes()
            desc = vms[0x200:0x210] if len(vms) >= 0x240 and b"CHAO" in vms[0x200:0x230] else vms[0:16]
            if b"CHAO ADV 2" in desc:
                fname = VMU_NAME_SA2_VM
            elif b"CHAO_ADVENTURE" in desc:
                fname = VMU_NAME_SA1_VM
            elif b"SONIC ADVENTURE 2" in vms[16:48]:
                fname = VMU_NAME_SA2_ALF
            else:
                fname = VMU_NAME_SA1_ALF
            lines.append(f"Dreamcast VMS: inferred={fname!r} ({len(vms)} bytes)")

        if fname == VMU_NAME_SA2_VM:
            chao = read_sa2_vm_capsule(vms)
            if chao:
                for l in chao.summary_lines():
                    lines.append("  " + l)
        elif fname == VMU_NAME_SA2_ALF:
            for slot_idx, chao in read_sa2_alf_slots(vms):
                lines.append(f"  Slot {slot_idx:02d}: {chao.name or '(unnamed)'} [{chao.type_name()}] "
                             f"SWM:{chao.swim_points} FLY:{chao.fly_points} RUN:{chao.run_points} "
                             f"POW:{chao.power_points} STA:{chao.stamina_points}")
        elif fname == VMU_NAME_SA1_ALF:
            for slot_idx, chao in read_sa1_alf_slots(vms):
                lines.append(f"  Slot {slot_idx:02d}: [{chao.type_name()}] "
                             f"SWM:{chao.swim_points} FLY:{chao.fly_points} RUN:{chao.run_points} "
                             f"POW:{chao.power_points}")
        elif fname == VMU_NAME_SA1_VM:
            chao = read_sa1_vm_capsule(vms)
            if chao:
                for l in chao.summary_lines():
                    lines.append("  " + l)

    elif kind == "ngpc":
        chao, meta = read_ngpc_chao(path)
        lines.append(
            f"NGPC Save: ver={meta['version']} seq={meta['save_seq']} "
            f"rings={meta['ring_bank']} flags=0x{meta['chao_flags']:02X}"
        )
        if chao is None:
            lines.append("  [Empty Chao slot]")
        else:
            for l in chao.summary_lines():
                lines.append("  " + l)

    elif kind == "gc-gci":
        raw = path.read_bytes()
        variant, slots = read_gc_chao_slots(raw)
        chk_ok = verify_gc_gci_checksum(raw)
        label = "GameCube SA2B (SONIC2B__ALF)" if variant == "gc-sa2b" else "GameCube SADX (CHAOGARDEN)"
        lines.append(f"{label}: {len(slots)} Chao, checksum={'OK' if chk_ok else 'BAD'}")
        for slot_idx, chao in slots:
            lines.append(
                f"  Slot {slot_idx:02d}: {chao.name or '(unnamed)'} [{chao.type_name()}] "
                f"SWM:Lv{chao.swim_level:02d}+{chao.swim_exp:02d} FLY:Lv{chao.fly_level:02d}+{chao.fly_exp:02d} "
                f"RUN:Lv{chao.run_level:02d}+{chao.run_exp:02d} POW:Lv{chao.power_level:02d}+{chao.power_exp:02d} "
                f"STA:Lv{chao.stamina_level:02d}+{chao.stamina_exp:02d}"
            )

    return "\n".join(lines)


@dataclasses.dataclass
class SlotInfo:
    """One selectable Chao or empty slot inside a save file."""

    slot_index: int
    container: str  # "gba", "ngpc", "dc-sa2-vm", "dc-sa2-alf", "dc-sa1-vm", "dc-sa1-alf"
    label: str
    chao: CanonicalChao | None
    writable: bool = True


@dataclasses.dataclass
class SaveSummary:
    """Structured summary of a save file for GUI display and slot picking."""

    path: Path
    kind: str
    friendly_game: str
    subtitle: str
    slots: list[SlotInfo]
    writable: bool = True
    free_blocks: int | None = None
    has_sa2_alf: bool = False
    has_sa1_alf: bool = False
    has_sa2_vm: bool = False
    has_sa1_vm: bool = False


def list_save_slots(path: Path) -> SaveSummary:
    """Parse any supported save into a player-friendly SaveSummary with clickable slots."""
    kind = detect_file_kind(path)

    if kind == "gba":
        chao, meta = read_gba_chao(path)
        is_snap = bool(meta.get("is_snapshot"))
        game = (
            "Game Boy Advance - Sonic Advance"
            if meta["magic"] == 0x0817
            else "Game Boy Advance - Tiny Chao Garden"
        )
        sub = f"{meta['rings']:,} Rings" + (" (Snapshot - Read Only)" if is_snap else "")
        slot_label = f"{chao.name} ({chao.type_name()})" if chao else "Empty Garden Spot"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=sub,
            slots=[SlotInfo(0, "gba", slot_label, chao, writable=not is_snap)],
            writable=not is_snap,
        )

    if kind == "ngpc":
        chao, meta = read_ngpc_chao(path)
        sub = f"{meta['ring_bank']:,} Rings"
        slot_label = f"{chao.name} ({chao.type_name()})" if chao else "Empty Garden Spot"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game="Neo Geo Pocket - Tiny Chao Garden",
            subtitle=sub,
            slots=[SlotInfo(0, "ngpc", slot_label, chao, writable=True)],
            writable=True,
        )

    if kind == "dc-vmu":
        vmu = VmuImage.from_file(path)
        free = vmu.free_blocks()
        slots: list[SlotInfo] = []
        has_sa2_vm = vmu.find_entry(VMU_NAME_SA2_VM) is not None
        has_sa1_vm = vmu.find_entry(VMU_NAME_SA1_VM) is not None
        has_sa2_alf = vmu.find_entry(VMU_NAME_SA2_ALF) is not None
        has_sa1_alf = vmu.find_entry(VMU_NAME_SA1_ALF) is not None

        if has_sa2_vm:
            c = read_sa2_vm_capsule(vmu.extract_file(VMU_NAME_SA2_VM))
            lbl = f"Transporter (SA2): {c.name}" if c else "Transporter (SA2): Empty"
            slots.append(SlotInfo(0, "dc-sa2-vm", lbl, c, writable=True))

        if has_sa1_vm:
            c = read_sa1_vm_capsule(vmu.extract_file(VMU_NAME_SA1_VM))
            lbl = f"Transporter (SA1): {c.name}" if c else "Transporter (SA1): Empty"
            slots.append(SlotInfo(0, "dc-sa1-vm", lbl, c, writable=True))

        if has_sa2_alf:
            occ = {idx: c for idx, c in read_sa2_alf_slots(vmu.extract_file(VMU_NAME_SA2_ALF))}
            for i in range(24):
                c = occ.get(i)
                lbl = f"SA2 Garden #{i + 1}: {c.name or '(Unnamed)'}" if c else f"SA2 Garden #{i + 1}: Empty Spot"
                slots.append(SlotInfo(i, "dc-sa2-alf", lbl, c, writable=True))

        if has_sa1_alf:
            occ = {idx: c for idx, c in read_sa1_alf_slots(vmu.extract_file(VMU_NAME_SA1_ALF))}
            for i in range(24):
                c = occ.get(i)
                lbl = f"SA1 Garden #{i + 1}: {c.type_name()}" if c else f"SA1 Garden #{i + 1}: Empty Spot"
                slots.append(SlotInfo(i, "dc-sa1-alf", lbl, c, writable=True))

        if not slots:
            slots.append(SlotInfo(0, "dc-sa2-vm", "Ready for Chao Transporter", None, writable=True))

        game = "Dreamcast Memory Card (VMU)"
        if has_sa2_alf or has_sa2_vm:
            game = "Dreamcast - Sonic Adventure 2"
        elif has_sa1_alf or has_sa1_vm:
            game = "Dreamcast - Sonic Adventure"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=f"{free} / 200 Free Blocks",
            slots=slots,
            writable=True,
            free_blocks=free,
            has_sa2_alf=has_sa2_alf,
            has_sa1_alf=has_sa1_alf,
            has_sa2_vm=has_sa2_vm,
            has_sa1_vm=has_sa1_vm,
        )

    if kind in ("dc-dci", "dc-vms"):
        if kind == "dc-dci":
            entry, vms = parse_dci(path.read_bytes())
            fname = entry.filename
        else:
            vms = path.read_bytes()
            desc = vms[0x200:0x210] if len(vms) >= 0x240 and b"CHAO" in vms[0x200:0x230] else vms[0:16]
            if b"CHAO ADV 2" in desc:
                fname = VMU_NAME_SA2_VM
            elif b"CHAO_ADVENTURE" in desc:
                fname = VMU_NAME_SA1_VM
            elif b"SONIC ADVENTURE 2" in vms[16:48]:
                fname = VMU_NAME_SA2_ALF
            else:
                fname = VMU_NAME_SA1_ALF

        slots = []
        if fname == VMU_NAME_SA2_VM:
            c = read_sa2_vm_capsule(vms)
            slots.append(SlotInfo(0, "dc-sa2-vm", f"Transporter (SA2): {c.name}" if c else "Empty", c, True))
            game = "Dreamcast - SA2 Chao Transporter"
        elif fname == VMU_NAME_SA1_VM:
            c = read_sa1_vm_capsule(vms)
            slots.append(SlotInfo(0, "dc-sa1-vm", f"Transporter (SA1): {c.name}" if c else "Empty", c, True))
            game = "Dreamcast - SA1 Chao Transporter"
        elif fname == VMU_NAME_SA2_ALF:
            occ = {idx: c for idx, c in read_sa2_alf_slots(vms)}
            for i in range(24):
                c = occ.get(i)
                lbl = f"SA2 Garden #{i + 1}: {c.name or '(Unnamed)'}" if c else f"SA2 Garden #{i + 1}: Empty Spot"
                slots.append(SlotInfo(i, "dc-sa2-alf", lbl, c, True))
            game = "Dreamcast - Sonic Adventure 2 Garden"
        else:
            occ = {idx: c for idx, c in read_sa1_alf_slots(vms)}
            for i in range(24):
                c = occ.get(i)
                lbl = f"SA1 Garden #{i + 1}: {c.type_name()}" if c else f"SA1 Garden #{i + 1}: Empty Spot"
                slots.append(SlotInfo(i, "dc-sa1-alf", lbl, c, True))
            game = "Dreamcast - Sonic Adventure Garden"

        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=f"{len(vms):,} bytes",
            slots=slots,
            writable=True,
        )

    if kind == "gc-gci":
        variant, found = read_gc_chao_slots(path)
        occ = {idx: c for idx, c in found}
        tag = "SA2B" if variant == "gc-sa2b" else "SADX"
        game = (
            "GameCube - Sonic Adventure 2: Battle"
            if variant == "gc-sa2b"
            else "GameCube - Sonic Adventure DX"
        )
        slots = [
            SlotInfo(
                i,
                variant,
                f"{tag} Garden #{i + 1}: {occ[i].name or '(Unnamed)'}" if i in occ else f"{tag} Garden #{i + 1}: Empty Spot",
                occ.get(i),
                writable=True,
            )
            for i in range(24)
        ]
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=f"{len(found)} / 24 Chao",
            slots=slots,
            writable=True,
        )

    raise ValueError(f"Unsupported file type: {path.name}")


@dataclasses.dataclass
class TransferPreview:
    """Pre-flight summary shown in the GUI confirmation dialog before writing."""

    chao: CanonicalChao
    target: str
    warnings: list[str]
    detected_sidecar: Path | None
    dest_backup: Path | None
    source_backup: Path | None


def find_matching_sidecar(source: Path) -> Path | None:
    """Look for a .chao.json trait-memory file next to `source`."""
    cand = source.with_suffix(source.suffix + ".chao.json")
    return cand if cand.exists() else None


def preview_transfer(
    source: Path,
    dest: Path,
    target: str,
    source_slot: int | None = None,
    source_container: str | None = None,
    copy_only: bool = False,
) -> TransferPreview:
    """Compute warnings and backup paths without modifying any files."""
    chao, _ = load_source_chao(source, source_slot=source_slot, source_container=source_container)
    _, report = adapt_for_target(chao, target)
    sidecar = find_matching_sidecar(source) if target == "gba" else None
    dst_bak = dest.with_suffix(dest.suffix + ".bak") if dest.exists() else None
    src_bak = (
        source.with_suffix(source.suffix + ".bak")
        if (not copy_only and source.suffix.lower() not in (".sps", ".xps"))
        else None
    )
    return TransferPreview(
        chao=chao,
        target=target,
        warnings=report.warnings,
        detected_sidecar=sidecar,
        dest_backup=dst_bak,
        source_backup=src_bak,
    )


def load_source_chao(
    source: Path,
    source_slot: int | None = None,
    source_container: str | None = None,
) -> tuple[CanonicalChao, str]:
    """Load one CanonicalChao from any supported source file."""
    kind = detect_file_kind(source)
    if kind == "gba":
        chao, _ = read_gba_chao(source)
        if chao is None:
            raise ValueError(f"No Chao present in GBA save {source.name}.")
        return chao, kind

    if kind == "ngpc":
        chao, _ = read_ngpc_chao(source)
        if chao is None:
            raise ValueError(f"No Chao present in NGPC save {source.name}.")
        return chao, kind

    if kind == "gc-gci":
        variant, slots = read_gc_chao_slots(source)
        if not slots:
            raise ValueError(f"No Chao present in GameCube save {source.name}.")
        if source_slot is not None:
            for s_idx, c in slots:
                if s_idx == source_slot:
                    return c, variant
            raise ValueError(f"Slot {source_slot} is empty in {source.name}.")
        return slots[0][1], variant

    if kind == "dc-vmu":
        vmu = VmuImage.from_file(source)
        if source_container == "dc-sa2-vm" or (
            source_container is None and source_slot is None and vmu.find_entry(VMU_NAME_SA2_VM)
        ):
            chao = read_sa2_vm_capsule(vmu.extract_file(VMU_NAME_SA2_VM))
            if chao:
                return chao, "dc-vmu-sa2-vm"
        if source_container == "dc-sa1-vm":
            chao = read_sa1_vm_capsule(vmu.extract_file(VMU_NAME_SA1_VM))
            if chao:
                return chao, "dc-vmu-sa1-vm"
        if source_container in (None, "dc-sa2-alf") and vmu.find_entry(VMU_NAME_SA2_ALF):
            slots = read_sa2_alf_slots(vmu.extract_file(VMU_NAME_SA2_ALF))
            if source_slot is not None:
                for idx, c in slots:
                    if idx == source_slot:
                        return c, "dc-vmu-sa2-alf"
                raise ValueError(f"Slot {source_slot} is empty in SONIC2___ALF.")
            if slots:
                return slots[0][1], "dc-vmu-sa2-alf"
        if source_container in (None, "dc-sa1-alf") and vmu.find_entry(VMU_NAME_SA1_ALF):
            slots = read_sa1_alf_slots(vmu.extract_file(VMU_NAME_SA1_ALF))
            if source_slot is not None:
                for idx, c in slots:
                    if idx == source_slot:
                        return c, "dc-vmu-sa1-alf"
                raise ValueError(f"Slot {source_slot} is empty in SONICADV_ALF.")
            if slots:
                return slots[0][1], "dc-vmu-sa1-alf"
        raise ValueError(f"No readable Chao found inside VMU image {source.name}.")

    if kind in ("dc-dci", "dc-vms"):
        if kind == "dc-dci":
            entry, vms = parse_dci(source.read_bytes())
            fname = entry.filename
        else:
            vms = source.read_bytes()
            fname = VMU_NAME_SA2_VM if b"CHAO ADV 2" in vms[0x200:0x230] else (
                VMU_NAME_SA1_VM if b"CHAO_ADVENTURE" in vms[0x200:0x230] else VMU_NAME_SA2_ALF
            )
        if fname == VMU_NAME_SA2_VM:
            chao = read_sa2_vm_capsule(vms)
            if chao is None:
                raise ValueError("ChaoAdventure2.vms slot is empty.")
            return chao, "dc-sa2-vm"
        if fname == VMU_NAME_SA1_VM:
            chao = read_sa1_vm_capsule(vms)
            if chao is None:
                raise ValueError("ChaoAdventure.vms slot is empty.")
            return chao, "dc-sa1-vm"
        if fname == VMU_NAME_SA2_ALF:
            slots = read_sa2_alf_slots(vms)
            idx = source_slot if source_slot is not None else (slots[0][0] if slots else 0)
            for s_idx, c in slots:
                if s_idx == idx:
                    return c, "dc-sa2-alf"
            raise ValueError(f"Slot {idx} is empty in SONIC2___ALF.")
        slots = read_sa1_alf_slots(vms)
        idx = source_slot if source_slot is not None else (slots[0][0] if slots else 0)
        for s_idx, c in slots:
            if s_idx == idx:
                return c, "dc-sa1-alf"
        raise ValueError(f"Slot {idx} is empty in SONICADV_ALF.")

    raise ValueError(f"Unsupported source format: {kind}")


EXPERIMENTAL_TARGETS = frozenset({"dc-sa2-vm", "dc-sa2-alf", "dc-sa1-vm"})


def transfer_chao(
    source: Path,
    dest: Path,
    target: str = "dc-sa2-vm",
    donor: Path | None = None,
    source_slot: int | None = None,
    source_container: str | None = None,
    dest_slot: int | None = None,
    copy_only: bool = False,
    sidecar_restore: Path | None = None,
    export_vmi_dci_dir: Path | None = None,
    force: bool = False,
) -> list[str]:
    """Execute a full Chao transfer with backups, Move/Copy semantics, and JSON sidecar."""
    if source.resolve() == dest.resolve():
        raise ValueError(
            f"Refusing transfer: source and destination refer to the exact same file ({source})."
        )
    if target in EXPERIMENTAL_TARGETS and not force:
        raise ValueError(
            f"Target '{target}' is marked EXPERIMENTAL (Dreamcast struct offsets not yet fully sourced). "
            "Pass --force (or force=True) to proceed at your own risk."
        )

    logs: list[str] = []
    if target in EXPERIMENTAL_TARGETS:
        logs.append(
            f"WARNING: Target '{target}' is EXPERIMENTAL; verify the resulting Dreamcast save in an emulator."
        )
    chao, src_kind = load_source_chao(source, source_slot=source_slot, source_container=source_container)
    logs.append(f"Loaded source Chao ({src_kind}): {chao.name or '(unnamed)'} [{chao.type_name()}]")

    if sidecar_restore is not None:
        chao, restored = apply_sidecar_restore(chao, sidecar_restore)
        if restored:
            logs.append(f"Restored from sidecar ({sidecar_restore.name}): {', '.join(restored)}")

    adapted, report = adapt_for_target(chao, target)
    for w in report.warnings:
        logs.append(f"WARNING: {w}")

    # Backup destination if it already exists
    if dest.exists():
        bak = backup_file(dest)
        logs.append(f"Created destination backup: {bak}")

    # Write destination
    if target in ("dc-sa2-vm", "dc-sa1-vm"):
        is_sa2 = target == "dc-sa2-vm"
        vmu_fname = VMU_NAME_SA2_VM if is_sa2 else VMU_NAME_SA1_VM
        desc = "SA2 Chao Transporter" if is_sa2 else "SA1 Chao Transporter"

        if donor is not None:
            donor_vms = donor.read_bytes()
        elif dest.exists() and dest.suffix.lower() == ".bin" and dest.stat().st_size == VMU_IMAGE_SIZE:
            vmu_existing = VmuImage.from_file(dest)
            donor_vms = vmu_existing.extract_file(vmu_fname)
        elif dest.exists() and dest.suffix.lower() == ".vms":
            donor_vms = dest.read_bytes()
        else:
            raise ValueError(
                f"Target {target} requires --donor pointing to a clean "
                f"{'ChaoAdventure2.vms' if is_sa2 else 'ChaoAdventure.vms'} file."
            )

        patched_vms = patch_sa2_vm_capsule(donor_vms, adapted) if is_sa2 else patch_sa1_vm_capsule(donor_vms, adapted)

        if dest.suffix.lower() == ".bin":
            vmu = VmuImage.from_file(dest) if dest.exists() else VmuImage.create_formatted()
            vmu.inject_file(vmu_fname, patched_vms, is_game=True, overwrite=True)
            vmu.save(dest)
            logs.append(f"Injected {vmu_fname} (GAME, 128 blocks) into Flycast VMU: {dest}")
        elif dest.suffix.lower() == ".dci":
            atomic_write_bytes(dest, build_dci(patched_vms, vmu_fname, is_game=True))
            logs.append(f"Wrote Dreamcast DCI capsule: {dest}")
        else:
            atomic_write_bytes(dest, patched_vms)
            vmi_path = dest.with_suffix(".VMI")
            atomic_write_bytes(
                vmi_path,
                build_vmi(dest.stem, len(patched_vms), vmu_fname, desc, is_game=True),
            )
            logs.append(f"Wrote Dreamcast VMS + VMI capsule: {dest} & {vmi_path}")

        if export_vmi_dci_dir is not None:
            export_vmi_dci_dir.mkdir(parents=True, exist_ok=True)
            stem = "CHAOADV2" if is_sa2 else "CHAOADV1"
            atomic_write_bytes(export_vmi_dci_dir / f"{stem}.VMS", patched_vms)
            atomic_write_bytes(
                export_vmi_dci_dir / f"{stem}.VMI",
                build_vmi(stem, len(patched_vms), vmu_fname, desc, is_game=True),
            )
            atomic_write_bytes(
                export_vmi_dci_dir / f"{stem}.DCI",
                build_dci(patched_vms, vmu_fname, is_game=True),
            )
            logs.append(f"Exported standalone .VMS/.VMI/.DCI to: {export_vmi_dci_dir}")

    elif target in ("dc-sa2-alf", "dc-sa1-alf"):
        is_sa2 = target == "dc-sa2-alf"
        vmu_fname = VMU_NAME_SA2_ALF if is_sa2 else VMU_NAME_SA1_ALF
        desc = "SA2 Chao Garden" if is_sa2 else "SA1 Chao Garden"

        if dest.suffix.lower() == ".bin":
            vmu = VmuImage.from_file(dest) if dest.exists() else VmuImage.create_formatted()
            if donor is not None:
                donor_raw = donor.read_bytes()
                donor_vms = parse_dci(donor_raw)[1] if donor.suffix.lower() == ".dci" else donor_raw
            else:
                donor_vms = vmu.extract_file(vmu_fname)
            patched_vms, used_slot = (
                patch_sa2_alf_slot(donor_vms, adapted, slot_index=dest_slot)
                if is_sa2
                else patch_sa1_alf_slot(donor_vms, adapted, slot_index=dest_slot)
            )
            vmu.inject_file(vmu_fname, patched_vms, is_game=False, overwrite=True)
            vmu.save(dest)
            logs.append(f"Injected {vmu_fname} (slot {used_slot}) into Flycast VMU: {dest}")
        else:
            donor_path = donor if donor is not None else dest
            donor_raw = donor_path.read_bytes()
            donor_vms = parse_dci(donor_raw)[1] if donor_path.suffix.lower() == ".dci" else donor_raw
            patched_vms, used_slot = (
                patch_sa2_alf_slot(donor_vms, adapted, slot_index=dest_slot)
                if is_sa2
                else patch_sa1_alf_slot(donor_vms, adapted, slot_index=dest_slot)
            )
            if dest.suffix.lower() == ".dci":
                atomic_write_bytes(dest, build_dci(patched_vms, vmu_fname, is_game=False))
                logs.append(f"Wrote {vmu_fname} (slot {used_slot}) DCI: {dest}")
            else:
                atomic_write_bytes(dest, patched_vms)
                vmi_path = dest.with_suffix(".VMI")
                atomic_write_bytes(
                    vmi_path,
                    build_vmi(dest.stem, len(patched_vms), vmu_fname, desc, is_game=False),
                )
                logs.append(f"Wrote {vmu_fname} (slot {used_slot}) VMS + VMI: {dest}")

    elif target == "gba":
        donor_path = donor if donor is not None else dest
        if not donor_path.exists():
            raise ValueError("Target 'gba' requires an existing donor 64 KiB .sav/.srm file.")
        patched_sav = patch_gba_chao(donor_path.read_bytes(), adapted)
        atomic_write_bytes(dest, patched_sav)
        logs.append(f"Wrote GBA Tiny Chao Garden save: {dest} ({len(patched_sav)} bytes)")

    elif target == "ngpc":
        patched_ngpc = write_ngpc_chao(dest, adapted)
        atomic_write_bytes(dest, patched_ngpc)
        logs.append(f"Wrote NGPC Tiny Chao Garden save: {dest} ({len(patched_ngpc)} bytes)")

    elif target == "devanced":
        patched_ngpc, dev_warns = write_devanced_chao(dest, adapted)
        for w in dev_warns:
            logs.append(f"WARNING: {w}")
        atomic_write_bytes(dest, patched_ngpc)
        logs.append(f"Wrote Sonic Devanced NGPC save: {dest} ({len(patched_ngpc)} bytes)")

    elif target in ("gc-sa2b", "gc-sadx"):
        donor_path = donor if donor is not None else dest
        if not donor_path.exists():
            raise ValueError(f"Target '{target}' requires an existing donor GameCube .gci file.")
        patched_gci, used_slot, variant = patch_gc_chao_slot(
            donor_path.read_bytes(), adapted, slot_index=dest_slot
        )
        atomic_write_bytes(dest, patched_gci)
        logs.append(f"Wrote GameCube {variant} .gci (slot {used_slot}): {dest} ({len(patched_gci)} bytes)")

    else:
        raise ValueError(f"Unknown target: {target}")

    # Always write JSON sidecar receipt alongside destination
    sidecar = write_sidecar(dest, chao, report)
    logs.append(f"Wrote round-trip JSON sidecar: {sidecar}")

    # Authentic Move semantics (default): clear source Chao slot after creating .bak
    if not copy_only:
        if src_kind == "gba":
            if source.suffix.lower() in (".sps", ".xps"):
                logs.append("NOTE: Source is a read-only .sps/.xps snapshot; source file left untouched.")
            else:
                src_bak = backup_file(source)
                atomic_write_bytes(source, clear_gba_chao(source.read_bytes()))
                logs.append(f"Authentic Move: cleared source GBA Chao slot (backup at {src_bak}).")
        elif src_kind == "dc-vmu-sa2-alf":
            src_bak = backup_file(source)
            vmu = VmuImage.from_file(source)
            alf = vmu.extract_file(VMU_NAME_SA2_ALF)
            idx = source_slot if source_slot is not None else read_sa2_alf_slots(alf)[0][0]
            vmu.inject_file(VMU_NAME_SA2_ALF, clear_sa2_alf_slot(alf, idx), is_game=False, overwrite=True)
            vmu.save(source)
            logs.append(f"Authentic Move: cleared SONIC2___ALF slot {idx} (backup at {src_bak}).")
        elif src_kind == "dc-vmu-sa1-alf":
            src_bak = backup_file(source)
            vmu = VmuImage.from_file(source)
            alf = vmu.extract_file(VMU_NAME_SA1_ALF)
            idx = source_slot if source_slot is not None else read_sa1_alf_slots(alf)[0][0]
            vmu.inject_file(VMU_NAME_SA1_ALF, clear_sa1_alf_slot(alf, idx), is_game=False, overwrite=True)
            vmu.save(source)
            logs.append(f"Authentic Move: cleared SONICADV_ALF slot {idx} (backup at {src_bak}).")
        elif src_kind == "ngpc":
            src_bak = backup_file(source)
            atomic_write_bytes(source, write_ngpc_chao(source, None))
            logs.append(f"Authentic Move: cleared NGPC Chao slot (backup at {src_bak}).")
        elif src_kind in ("gc-sa2b", "gc-sadx"):
            src_bak = backup_file(source)
            raw = source.read_bytes()
            _, slots = read_gc_chao_slots(raw)
            idx = source_slot if source_slot is not None else slots[0][0]
            atomic_write_bytes(source, clear_gc_chao_slot(raw, idx))
            logs.append(f"Authentic Move: cleared GameCube {src_kind} slot {idx} (backup at {src_bak}).")
        else:
            logs.append("NOTE: Source VMU capsule/DCI kept intact (Move clears writable garden saves).")

    return logs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chao-bridge",
        description="Bidirectional Chao transfer bridge for GBA Tiny Chao Garden, Sega Dreamcast, and NGPC.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_insp = sub.add_parser("inspect", help="Inspect a GBA, Dreamcast VMU/VMS/DCI, or NGPC save file.")
    p_insp.add_argument("path", type=Path)

    p_conv = sub.add_parser("convert", help="Transfer a Chao between GBA, Dreamcast, and NGPC saves.")
    p_conv.add_argument("--source", type=Path, required=True, help="Source save file.")
    p_conv.add_argument("--dest", type=Path, required=True, help="Destination save file or Flycast VMU .bin.")
    p_conv.add_argument(
        "--target",
        choices=["dc-sa2-vm", "dc-sa2-alf", "dc-sa1-vm", "dc-sa1-alf", "gba", "ngpc", "devanced", "gc-sa2b", "gc-sadx"],
        default="dc-sa2-vm",
        help="Target format (default: dc-sa2-vm Chao Adventure 2 Transporter capsule).",
    )
    p_conv.add_argument("--donor", type=Path, default=None, help="Optional clean donor template (.vms/.sav/.dci).")
    p_conv.add_argument("--source-slot", type=int, default=None, help="Source slot index for Dreamcast *_ALF.")
    p_conv.add_argument("--dest-slot", type=int, default=None, help="Destination slot index for Dreamcast *_ALF.")
    p_conv.add_argument("--copy", action="store_true", help="Copy without clearing source Chao slot (default is Move).")
    p_conv.add_argument("--sidecar", type=Path, default=None, help="Optional JSON sidecar to restore dropped traits.")
    p_conv.add_argument("--export-vmi-dci", type=Path, default=None, help="Also export .VMS/.VMI/.DCI to this folder.")
    p_conv.add_argument("--force", action="store_true", help="Allow experimental targets (Dreamcast SA2/SA1 capsule).")

    p_vmu = sub.add_parser("vmu", help="Manage 128 KiB Dreamcast Flycast VMU .bin images.")
    vmu_sub = p_vmu.add_subparsers(dest="vmu_cmd", required=True)
    pv_list = vmu_sub.add_parser("list", help="List files inside a VMU .bin image.")
    pv_list.add_argument("image", type=Path)
    pv_ext = vmu_sub.add_parser("extract", help="Extract a file from a VMU .bin image.")
    pv_ext.add_argument("image", type=Path)
    pv_ext.add_argument("filename", type=str)
    pv_ext.add_argument("out", type=Path)
    pv_inj = vmu_sub.add_parser("inject", help="Inject a .VMS file into a VMU .bin image.")
    pv_inj.add_argument("image", type=Path)
    pv_inj.add_argument("vms", type=Path)
    pv_inj.add_argument("filename", type=str)
    pv_inj.add_argument("--game", action="store_true", help="Inject as GAME file at block 0 (0xCC).")
    pv_new = vmu_sub.add_parser("create", help="Create a blank formatted 128 KiB VMU .bin image.")
    pv_new.add_argument("out", type=Path)

    sub.add_parser("gui", help="Launch the zero-dependency Tkinter desktop GUI.")

    args = parser.parse_args(argv)

    if args.cmd == "inspect":
        print(inspect_path(args.path))
        return 0

    if args.cmd == "convert":
        logs = transfer_chao(
            source=args.source,
            dest=args.dest,
            target=args.target,
            donor=args.donor,
            source_slot=args.source_slot,
            dest_slot=args.dest_slot,
            copy_only=args.copy,
            sidecar_restore=args.sidecar,
            export_vmi_dci_dir=args.export_vmi_dci,
            force=args.force,
        )
        for line in logs:
            print(line)
        return 0

    if args.cmd == "vmu":
        if args.vmu_cmd == "list":
            print(inspect_path(args.image))
            return 0
        if args.vmu_cmd == "extract":
            vmu = VmuImage.from_file(args.image)
            data = vmu.extract_file(args.filename)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(data)
            print(f"Extracted {args.filename} ({len(data)} bytes) -> {args.out}")
            return 0
        if args.vmu_cmd == "inject":
            if args.image.exists():
                backup_file(args.image)
                vmu = VmuImage.from_file(args.image)
            else:
                vmu = VmuImage.create_formatted()
            vmu.inject_file(args.filename, args.vms.read_bytes(), is_game=args.game, overwrite=True)
            vmu.save(args.image)
            print(f"Injected {args.filename} into {args.image}")
            return 0
        if args.vmu_cmd == "create":
            VmuImage.create_formatted().save(args.out)
            print(f"Created blank formatted 128 KiB VMU image: {args.out}")
            return 0

    if args.cmd == "gui":
        from .gui import launch_gui

        launch_gui()
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
