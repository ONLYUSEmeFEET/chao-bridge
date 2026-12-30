"""Command-line interface and high-level transfer orchestration for chao-bridge."""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Any

from . import discovery, gba_tcg, history, inuse, ngpc_tcg
from .dc_chao import (
    VMU_NAME_SA1_ALF,
    VMU_NAME_SA1_VM,
    VMU_NAME_SA2_ALF,
    VMU_NAME_SA2_VM,
    clear_sa1_alf_slot,
    clear_sa2_alf_slot,
    detect_dc_sa1_unlocked_gardens,
    detect_dc_sa2_unlocked_gardens,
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
    DATEL_HEADER_PREFIX,
    GCS_HEADER_PREFIX,
    clear_gc_chao_slot,
    detect_gc_unlocked_gardens,
    detect_gc_variant,
    is_gc_sa2b_slot_in_kindergarten,
    patch_gc_chao_slot,
    read_gc_chao_slots,
    verify_gc_gci_checksum,
)
from .model import (
    CanonicalChao,
    adapt_for_target,
    apply_dropped_traits,
    apply_sidecar_restore,
    garden_name,
    resolve_dest_garden,
    write_sidecar,
)
from .ngpc_tcg import (
    find_latest_ngpc_record,
    find_latest_tcg2_record,
    is_ngf_container,
    read_ngpc_chao,
    write_ngpc_chao,
)
from .pc_chao import (
    clear_pc_sa2_slot,
    clear_pc_sadx_slot,
    detect_pc_sa2_unlocked_gardens,
    detect_pc_sadx_unlocked_gardens,
    is_pc_sa2_save,
    is_pc_sa2_slot_in_kindergarten,
    is_pc_sadx_save,
    patch_pc_sa2_slot,
    patch_pc_sadx_slot,
    read_pc_sa2_slots,
    read_pc_sadx_slots,
    verify_pc_sa2_checksum,
    verify_pc_sadx_checksum,
)
from .vmu_fs import VMU_IMAGE_SIZE, VmuImage, build_dci, build_vmi, parse_dci


def _read_ngpc_slots_safe(path: Path) -> tuple[CanonicalChao | None, CanonicalChao | None, dict[str, int]]:
    """Read active Chao and optional coexisting Egg from an NGPC save."""
    fn = getattr(ngpc_tcg, "read_ngpc_slots", None)
    if callable(fn):
        res = fn(path)
        if isinstance(res, dict):
            return res.get("chao"), res.get("egg"), dict(res.get("meta") or {})
        if isinstance(res, tuple):
            if len(res) == 3:
                return res[0], res[1], dict(res[2] or {})
            if len(res) == 2:
                return res[0], None, dict(res[1] or {})
    chao, meta = read_ngpc_chao(path)
    return chao, None, dict(meta or {})


def _write_ngpc_egg_safe(path: Path, egg: CanonicalChao) -> bytes:
    fn = getattr(ngpc_tcg, "write_ngpc_egg", None)
    if not callable(fn):
        raise NotImplementedError("ngpc_tcg.write_ngpc_egg is not available in this build.")
    return fn(path, egg)


def _clear_ngpc_egg_safe(path: Path) -> bytes:
    fn = getattr(ngpc_tcg, "clear_ngpc_egg", None)
    if not callable(fn):
        raise NotImplementedError("ngpc_tcg.clear_ngpc_egg is not available in this build.")
    return fn(path)


def _clear_ngpc_chao_safe(path: Path) -> bytes:
    fn = getattr(ngpc_tcg, "clear_ngpc_chao", None)
    if callable(fn):
        return fn(path)
    return write_ngpc_chao(path, None)


def _read_gba_egg_safe(path: Path) -> tuple[CanonicalChao | None, dict[str, Any]]:
    fn = getattr(gba_tcg, "read_gba_egg", None)
    if callable(fn):
        res = fn(path)
        if isinstance(res, tuple) and len(res) == 2:
            return res[0], dict(res[1] or {})
        return res, {}
    return None, {}


def _patch_gba_egg_safe(sav_bytes: bytes, egg: CanonicalChao) -> bytes:
    fn = getattr(gba_tcg, "patch_gba_egg", None)
    if not callable(fn):
        raise NotImplementedError("gba_tcg.patch_gba_egg is not available in this build.")
    return fn(sav_bytes, egg)


def _clear_gba_egg_safe(sav_bytes: bytes) -> bytes:
    fn = getattr(gba_tcg, "clear_gba_egg", None)
    if not callable(fn):
        raise NotImplementedError("gba_tcg.clear_gba_egg is not available in this build.")
    return fn(sav_bytes)


def _compute_field_diffs(before: CanonicalChao, after: CanonicalChao) -> list[tuple[str, str, str]]:
    """Compute concise (field, before, after) differences for TransferPreview."""
    diffs: list[tuple[str, str, str]] = []
    checks = [
        ("Type", before.type_name(), after.type_name()),
        ("Name", before.display_name(), after.display_name()),
        ("Color", before.color_name(), after.color_name()),
        ("Alignment", f"{before.alignment:+.2f}", f"{after.alignment:+.2f}"),
        ("Stamina Lv", str(before.stamina_level), str(after.stamina_level)),
        (
            "Grades",
            f"{before.swim_grade}/{before.fly_grade}/{before.run_grade}/{before.power_grade}/{before.stamina_grade}",
            f"{after.swim_grade}/{after.fly_grade}/{after.run_grade}/{after.power_grade}/{after.stamina_grade}",
        ),
    ]
    for field_name, val_b, val_a in checks:
        if val_b != val_a:
            diffs.append((field_name, val_b, val_a))
    return diffs


def detect_file_kind(path: Path) -> str:
    """Auto-detect save container kind from extension and binary contents."""
    low = path.suffix.lower()
    size = path.stat().st_size
    if low == ".raw":
        raise ValueError(
            "Dolphin raw GameCube Memory Card (.raw) files are not edited directly for safety. "
            "In Dolphin, open Tools -> Memory Card Manager, select 'SONIC2B__ALF' "
            "(or 'SONICADVENTURE_DX_CHAOGARDEN'), click 'Export GCI', and open that .gci file in Chao Bridge."
        )
    if low == ".gcs":
        return "gc-gci"
    if low in (".sav", ".srm", ".sps", ".xps"):
        raw = path.read_bytes()
        if raw.startswith((GCS_HEADER_PREFIX, DATEL_HEADER_PREFIX)):
            return "gc-gci"
        if (
            is_ngf_container(raw)
            or (b"TCG2" in raw and find_latest_tcg2_record(raw) is not None)
            or (b"SNDV" in raw and find_latest_ngpc_record(raw) is not None)
        ):
            return "ngpc"
        return "gba"
    if low == ".ngc":
        raw = path.read_bytes()
        if (
            (b"TCG2" in raw and find_latest_tcg2_record(raw) is not None)
            or (b"SNDV" in raw and find_latest_ngpc_record(raw) is not None)
        ):
            return "ngpc"
        raise ValueError(
            f"No Sonic Devanced save journal found in {path.name}. "
            "Save once in-game in NgpCraftEmulator before opening this .ngc file in Chao Bridge."
        )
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
    if low == ".snc":
        raw = path.read_bytes()
        if is_pc_sadx_save(raw):
            return "pc-sadx"
    # Fallback sniff
    raw = path.read_bytes()
    if is_pc_sadx_save(raw):
        return "pc-sadx"
    if is_pc_sa2_save(raw):
        return "pc-sa2"
    if (b"TCG2" in raw and find_latest_tcg2_record(raw) is not None) or (b"SNDV" in raw and len(raw) >= 256):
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
        egg, _ = _read_gba_egg_safe(path)
        lines.append(
            f"GBA TCG: magic=0x{meta['magic']:04X} version={meta['save_version']} "
            f"rings={meta['rings']} sector={meta['sector_index']} (off=0x{meta['file_offset']:X})"
        )
        if chao is None:
            lines.append("  [Empty Chao slot]")
        else:
            for l in chao.summary_lines():
                lines.append("  " + l)
        if egg is not None:
            lines.append(f"  [Unhatched Egg] {egg.display_name()} ({egg.color_name()})")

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
        chao, egg, meta = _read_ngpc_slots_safe(path)
        if meta.get("is_devanced") and meta.get("has_tcg2"):
            hdr = f"NGPC Sonic Devanced Save (TCG2 + SNDV v{meta.get('sndv_version', 0)})"
        elif meta.get("is_devanced"):
            hdr = f"NGPC Sonic Devanced Save (SNDV v{meta.get('sndv_version', 0)})"
        else:
            hdr = "NGPC Tiny Chao Garden Save (TCG2)"
        lines.append(
            f"{hdr}: seq={meta.get('save_seq', 0)} "
            f"rings={meta.get('ring_bank', 0)} flags=0x{meta.get('chao_flags', 0):02X}"
        )
        if chao is None:
            lines.append("  [Empty Chao slot]")
        else:
            for l in chao.summary_lines():
                lines.append("  " + l)
        if egg is not None:
            lines.append(f"  [Unhatched Egg] {egg.display_name()} ({egg.color_name()})")

    elif kind == "gc-gci":
        raw = path.read_bytes()
        variant, slots = read_gc_chao_slots(raw)
        chk_ok = verify_gc_gci_checksum(raw)
        label = "GameCube SA2B (SONIC2B__ALF)" if variant == "gc-sa2b" else "GameCube SADX (CHAOGARDEN)"
        lines.append(f"{label}: {len(slots)} Chao, checksum={'OK' if chk_ok else 'BAD'}")
        for slot_idx, chao in slots:
            if chao.is_egg:
                lines.append(
                    f"  Slot {slot_idx:02d}: [Unhatched Egg] {chao.display_name()} ({chao.color_name()})"
                )
            else:
                lines.append(
                    f"  Slot {slot_idx:02d}: {chao.name or '(unnamed)'} [{chao.type_name()}] "
                    f"SWM:Lv{chao.swim_level:02d}+{chao.swim_exp:02d} FLY:Lv{chao.fly_level:02d}+{chao.fly_exp:02d} "
                    f"RUN:Lv{chao.run_level:02d}+{chao.run_exp:02d} POW:Lv{chao.power_level:02d}+{chao.power_exp:02d} "
                    f"STA:Lv{chao.stamina_level:02d}+{chao.stamina_exp:02d}"
                )

    elif kind == "pc-sa2":
        raw = path.read_bytes()
        slots = read_pc_sa2_slots(raw)
        chk_ok = verify_pc_sa2_checksum(raw)
        lines.append(f"PC (Steam) SA2 (SONIC2B__ALF): {len(slots)} entries, checksum={'OK' if chk_ok else 'BAD'}")
        for slot_idx, chao in slots:
            if chao.is_egg:
                lines.append(
                    f"  Slot {slot_idx:02d}: [Unhatched Egg] {chao.display_name()} ({chao.color_name()})"
                )
            else:
                lines.append(
                    f"  Slot {slot_idx:02d}: {chao.name or '(unnamed)'} [{chao.type_name()}] "
                    f"SWM:Lv{chao.swim_level:02d}+{chao.swim_exp:02d} FLY:Lv{chao.fly_level:02d}+{chao.fly_exp:02d} "
                    f"RUN:Lv{chao.run_level:02d}+{chao.run_exp:02d} POW:Lv{chao.power_level:02d}+{chao.power_exp:02d} "
                    f"STA:Lv{chao.stamina_level:02d}+{chao.stamina_exp:02d}"
                )

    elif kind == "pc-sadx":
        raw = path.read_bytes()
        slots = read_pc_sadx_slots(raw)
        chk_ok = verify_pc_sadx_checksum(raw)
        lines.append(f"PC (Steam) SADX (SonicAdventureChaoGarden.snc): {len(slots)} entries, checksum={'OK' if chk_ok else 'BAD'}")
        for slot_idx, chao in slots:
            if chao.is_egg:
                lines.append(
                    f"  Slot {slot_idx:02d}: [Unhatched Egg] {chao.display_name()} ({chao.color_name()})"
                )
            else:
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
    unlocked_gardens: set[int] | None = None


def list_save_slots(path: Path) -> SaveSummary:
    """Parse any supported save into a player-friendly SaveSummary with clickable slots."""
    kind = detect_file_kind(path)

    if kind == "gba":
        chao, meta = read_gba_chao(path)
        egg, _ = _read_gba_egg_safe(path)
        is_snap = bool(meta.get("is_snapshot"))
        game = (
            "Game Boy Advance - Sonic Advance"
            if meta["magic"] == 0x0817
            else "Game Boy Advance - Tiny Chao Garden"
        )
        sub = f"{meta['rings']:,} Rings" + (" (Snapshot - Read Only)" if is_snap else "")
        slot_label = f"{chao.display_name()} ({chao.type_name()})" if chao else "Empty Garden Spot"
        slots = [SlotInfo(0, "gba", slot_label, chao, writable=not is_snap)]
        if egg is not None:
            slots.append(SlotInfo(-1, "gba-egg", f"Egg: {egg.display_name()}", egg, writable=not is_snap))
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=sub,
            slots=slots,
            writable=not is_snap,
        )

    if kind == "ngpc":
        chao, egg, meta = _read_ngpc_slots_safe(path)
        rings = meta.get("ring_bank", 0)
        if meta.get("is_devanced"):
            game = "Neo Geo Pocket - Sonic Devanced"
            sndv_ver = meta.get("sndv_version", 0)
            if meta.get("has_tcg2"):
                sub = f"{rings:,} Rings | TCG2 + SNDV v{sndv_ver}"
            else:
                sub = f"{rings:,} Rings | SNDV v{sndv_ver}"
        else:
            game = "Neo Geo Pocket - Tiny Chao Garden"
            sub = f"{rings:,} Rings"
        slot_label = f"{chao.display_name()} ({chao.type_name()})" if chao else "Empty Garden Spot"
        slots = [SlotInfo(0, "ngpc", slot_label, chao, writable=True)]
        if egg is not None:
            slots.append(SlotInfo(-1, "ngpc-egg", f"Egg: {egg.display_name()}", egg, writable=True))
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=sub,
            slots=slots,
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
                lbl = (
                    f"SA2 Garden #{i + 1}: {c.name or '(Unnamed)'} [{garden_name(c.garden)}]"
                    if c
                    else f"SA2 Garden #{i + 1}: Empty Spot"
                )
                slots.append(SlotInfo(i, "dc-sa2-alf", lbl, c, writable=True))

        if has_sa1_alf:
            occ = {idx: c for idx, c in read_sa1_alf_slots(vmu.extract_file(VMU_NAME_SA1_ALF))}
            for i in range(24):
                c = occ.get(i)
                lbl = (
                    f"SA1 Garden #{i + 1}: {c.type_name()} [{garden_name(c.garden)}]"
                    if c
                    else f"SA1 Garden #{i + 1}: Empty Spot"
                )
                slots.append(SlotInfo(i, "dc-sa1-alf", lbl, c, writable=True))

        if not slots:
            slots.append(SlotInfo(0, "dc-sa2-vm", "Ready for Chao Transporter", None, writable=True))

        game = "Dreamcast Memory Card (VMU)"
        if has_sa2_alf or has_sa2_vm:
            game = "Dreamcast - Sonic Adventure 2"
        elif has_sa1_alf or has_sa1_vm:
            game = "Dreamcast - Sonic Adventure"
        unlocked_g: set[int] | None = None
        if has_sa2_alf:
            unlocked_g = detect_dc_sa2_unlocked_gardens(vmu.extract_file(VMU_NAME_SA2_ALF))
        elif has_sa1_alf:
            unlocked_g = detect_dc_sa1_unlocked_gardens(vmu.extract_file(VMU_NAME_SA1_ALF))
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
            unlocked_gardens=unlocked_g,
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
                lbl = (
                    f"SA2 Garden #{i + 1}: {c.name or '(Unnamed)'} [{garden_name(c.garden)}]"
                    if c
                    else f"SA2 Garden #{i + 1}: Empty Spot"
                )
                slots.append(SlotInfo(i, "dc-sa2-alf", lbl, c, True))
            game = "Dreamcast - Sonic Adventure 2 Garden"
        else:
            occ = {idx: c for idx, c in read_sa1_alf_slots(vms)}
            for i in range(24):
                c = occ.get(i)
                lbl = (
                    f"SA1 Garden #{i + 1}: {c.type_name()} [{garden_name(c.garden)}]"
                    if c
                    else f"SA1 Garden #{i + 1}: Empty Spot"
                )
                slots.append(SlotInfo(i, "dc-sa1-alf", lbl, c, True))
            game = "Dreamcast - Sonic Adventure Garden"

        unlocked_g: set[int] | None = None
        if fname == VMU_NAME_SA2_ALF:
            unlocked_g = detect_dc_sa2_unlocked_gardens(vms)
        elif fname == VMU_NAME_SA1_ALF:
            unlocked_g = detect_dc_sa1_unlocked_gardens(vms)

        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=f"{len(vms):,} bytes",
            slots=slots,
            writable=True,
            unlocked_gardens=unlocked_g,
        )

    if kind == "pc-sa2":
        raw_pc2 = path.read_bytes()
        found = read_pc_sa2_slots(raw_pc2)
        occ = {idx: c for idx, c in found}
        slots = []
        for i in range(24):
            c = occ.get(i)
            if c is None:
                lbl = f"PC SA2 #{i + 1}: Empty Spot"
            else:
                glabel = "Kindergarten" if is_pc_sa2_slot_in_kindergarten(raw_pc2, i) else garden_name(c.garden)
                if c.is_egg:
                    lbl = f"PC SA2 #{i + 1}: Egg - {c.display_name()} [{glabel}]"
                else:
                    lbl = f"PC SA2 #{i + 1}: {c.name or '(Unnamed)'} [{glabel}]"
            slots.append(SlotInfo(i, "pc-sa2", lbl, c, writable=True))
        egg_count = sum(1 for _, c in found if c.is_egg)
        chao_count = len(found) - egg_count
        sub = f"{chao_count} Chao, {egg_count} Egg(s) / 24" if egg_count else f"{len(found)} / 24 Chao"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game="PC (Steam) - Sonic Adventure 2",
            subtitle=sub,
            slots=slots,
            writable=True,
            unlocked_gardens=detect_pc_sa2_unlocked_gardens(raw_pc2),
        )

    if kind == "pc-sadx":
        raw_dx = path.read_bytes()
        found = read_pc_sadx_slots(raw_dx)
        occ = {idx: c for idx, c in found}
        slots = []
        for i in range(24):
            c = occ.get(i)
            if c is None:
                lbl = f"PC SADX #{i + 1}: Empty Spot"
            elif c.is_egg:
                lbl = f"PC SADX #{i + 1}: Egg - {c.display_name()} [{garden_name(c.garden)}]"
            else:
                lbl = f"PC SADX #{i + 1}: {c.name or '(Unnamed)'} [{garden_name(c.garden)}]"
            slots.append(SlotInfo(i, "pc-sadx", lbl, c, writable=True))
        egg_count = sum(1 for _, c in found if c.is_egg)
        chao_count = len(found) - egg_count
        sub = f"{chao_count} Chao, {egg_count} Egg(s) / 24" if egg_count else f"{len(found)} / 24 Chao"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game="PC (Steam) - Sonic Adventure DX",
            subtitle=sub,
            slots=slots,
            writable=True,
            unlocked_gardens=detect_pc_sadx_unlocked_gardens(raw_dx),
        )

    if kind == "gc-gci":
        raw_gc = path.read_bytes()
        variant, found = read_gc_chao_slots(raw_gc)
        occ = {idx: c for idx, c in found}
        tag = "SA2B" if variant == "gc-sa2b" else "SADX"
        game = (
            "GameCube - Sonic Adventure 2: Battle"
            if variant == "gc-sa2b"
            else "GameCube - Sonic Adventure DX"
        )
        slots = []
        for i in range(24):
            c = occ.get(i)
            if c is None:
                lbl = f"{tag} Garden #{i + 1}: Empty Spot"
            else:
                in_kg = variant == "gc-sa2b" and is_gc_sa2b_slot_in_kindergarten(raw_gc, i)
                glabel = "Kindergarten" if in_kg else garden_name(c.garden)
                if c.is_egg:
                    lbl = f"{tag} Garden #{i + 1}: Egg - {c.display_name()} [{glabel}]"
                else:
                    lbl = f"{tag} Garden #{i + 1}: {c.name or '(Unnamed)'} [{glabel}]"
            slots.append(SlotInfo(i, variant, lbl, c, writable=True))
        egg_count = sum(1 for _, c in found if c.is_egg)
        chao_count = len(found) - egg_count
        sub = f"{chao_count} Chao, {egg_count} Egg(s) / 24" if egg_count else f"{len(found)} / 24 Chao"
        return SaveSummary(
            path=path,
            kind=kind,
            friendly_game=game,
            subtitle=sub,
            slots=slots,
            writable=True,
            unlocked_gardens=detect_gc_unlocked_gardens(raw_gc),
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
    field_diffs: list[tuple[str, str, str]] = dataclasses.field(default_factory=list)
    dropped_traits: dict[str, Any] = dataclasses.field(default_factory=dict)
    auto_restored: list[str] = dataclasses.field(default_factory=list)
    is_experimental: bool = False
    in_use_warnings: list[inuse.InUseWarning] = dataclasses.field(default_factory=list)


def find_matching_sidecar(source: Path) -> Path | None:
    """Look for a .chao.json trait-memory file next to `source`."""
    cand = source.with_suffix(source.suffix + ".chao.json")
    return cand if cand.exists() else None


def _slot_in_kindergarten(path: Path, kind_or_target: str, slot_index: int | None) -> bool:
    """Return True if the specified SA2/SA2B slot appears enrolled in Kindergarten."""
    if slot_index is None or not path.is_file():
        return False
    try:
        if kind_or_target == "pc-sa2":
            return is_pc_sa2_slot_in_kindergarten(path.read_bytes(), slot_index)
        if kind_or_target in ("gc-sa2b", "gc-gci"):
            return is_gc_sa2b_slot_in_kindergarten(path.read_bytes(), slot_index)
    except Exception:
        return False
    return False


def _detect_dest_unlocked_gardens(dest: Path, target: str) -> set[int] | None:
    """Best-effort detection of unlocked/visited gardens in an existing destination save."""
    if not dest.is_file():
        return None
    try:
        if target == "pc-sadx":
            return detect_pc_sadx_unlocked_gardens(dest.read_bytes())
        if target == "pc-sa2":
            return detect_pc_sa2_unlocked_gardens(dest.read_bytes())
        if target in ("gc-sa2b", "gc-sadx"):
            return detect_gc_unlocked_gardens(dest.read_bytes())
        if target in ("dc-sa2-alf", "dc-sa1-alf"):
            is_sa2 = target == "dc-sa2-alf"
            vmu_fname = VMU_NAME_SA2_ALF if is_sa2 else VMU_NAME_SA1_ALF
            if dest.suffix.lower() == ".bin":
                vms = VmuImage.from_file(dest).extract_file(vmu_fname)
            elif dest.suffix.lower() == ".dci":
                _, vms = parse_dci(dest.read_bytes())
            else:
                vms = dest.read_bytes()
            return detect_dc_sa2_unlocked_gardens(vms) if is_sa2 else detect_dc_sa1_unlocked_gardens(vms)
    except Exception:
        return None
    return None


def _effective_adapt_target(dest: Path, target: str) -> str:
    """Use verbatim TCG2 rules when writing to a hybrid TCG2 + SNDV Sonic Devanced save."""
    if target == "devanced" and dest.is_file():
        try:
            if find_latest_tcg2_record(dest.read_bytes()) is not None:
                return "ngpc"
        except Exception:
            pass
    return target


def preview_transfer(
    source: Path,
    dest: Path,
    target: str,
    source_slot: int | None = None,
    source_container: str | None = None,
    copy_only: bool = False,
    source_egg: bool = False,
    auto_restore: bool = True,
    sidecar_restore: Path | None = None,
    check_in_use: bool = True,
    dest_garden: int | None = None,
) -> TransferPreview:
    """Compute warnings, diffs, trait restoration, and backup paths without modifying files."""
    chao, src_kind = load_source_chao(
        source,
        source_slot=source_slot,
        source_container=source_container,
        source_egg=source_egg,
    )
    auto_restored: list[str] = []
    sidecar = sidecar_restore if sidecar_restore is not None else find_matching_sidecar(source)
    working_chao = chao

    if auto_restore:
        if sidecar is not None and sidecar.exists():
            working_chao, restored = apply_sidecar_restore(working_chao, sidecar, target=target)
            auto_restored.extend(restored)
        else:
            dropped_hist, _ = history.find_passport_restore(working_chao, target)
            if dropped_hist:
                working_chao, restored = apply_dropped_traits(working_chao, dropped_hist, target=target)
                auto_restored.extend(restored)

    adapted, report = adapt_for_target(working_chao, _effective_adapt_target(dest, target))
    warnings = [w for w in report.warnings if not w.startswith("Garden mapped from ")]
    unlocked = _detect_dest_unlocked_gardens(dest, target)
    resolved_g, garden_note = resolve_dest_garden(
        working_chao.garden,
        target,
        dest_garden=dest_garden,
        unlocked_gardens=unlocked,
    )
    adapted.garden = resolved_g
    if garden_note:
        warnings.append(garden_note)
    if not copy_only and _slot_in_kindergarten(source, src_kind, source_slot):
        warnings.append(
            "Source Chao appears to be enrolled in SA2 Kindergarten. "
            "Pick it up in-game before moving it so Kindergarten classroom state stays clean."
        )
    dst_bak = dest.with_suffix(dest.suffix + ".bak") if dest.exists() else None
    src_bak = (
        source.with_suffix(source.suffix + ".bak")
        if (not copy_only and source.suffix.lower() not in (".sps", ".xps"))
        else None
    )
    in_use_warns: list[inuse.InUseWarning] = []
    if check_in_use:
        pairs: list[tuple[Path, str]] = [(dest, target)]
        if not copy_only:
            pairs.append((source, src_kind))
        in_use_warns = inuse.check_safe_to_write(pairs)

    return TransferPreview(
        chao=chao,
        target=target,
        warnings=warnings,
        detected_sidecar=sidecar,
        dest_backup=dst_bak,
        source_backup=src_bak,
        field_diffs=_compute_field_diffs(chao, adapted),
        dropped_traits=dict(report.dropped_traits),
        auto_restored=auto_restored,
        is_experimental=(target in EXPERIMENTAL_TARGETS),
        in_use_warnings=in_use_warns,
    )


def load_source_chao(
    source: Path,
    source_slot: int | None = None,
    source_container: str | None = None,
    source_egg: bool = False,
) -> tuple[CanonicalChao, str]:
    """Load one CanonicalChao or unhatched Egg from any supported source file."""
    kind = detect_file_kind(source)
    if kind == "gba":
        if source_egg or source_container == "gba-egg":
            egg, _ = _read_gba_egg_safe(source)
            if egg is None:
                raise ValueError(f"No unhatched Egg present in GBA save {source.name}.")
            return egg, "gba-egg"
        chao, _ = read_gba_chao(source)
        if chao is None:
            raise ValueError(f"No Chao present in GBA save {source.name}.")
        return chao, kind

    if kind == "ngpc":
        if source_egg or source_container == "ngpc-egg":
            _, egg, _ = _read_ngpc_slots_safe(source)
            if egg is None:
                raise ValueError(f"No unhatched Egg present in NGPC save {source.name}.")
            return egg, "ngpc-egg"
        chao, _, _ = _read_ngpc_slots_safe(source)
        if chao is None:
            raise ValueError(f"No Chao present in NGPC save {source.name}.")
        return chao, kind

    if kind == "pc-sa2":
        slots = read_pc_sa2_slots(source)
        if not slots:
            raise ValueError(f"No Chao present in PC Steam SA2 save {source.name}.")
        if source_slot is not None:
            for s_idx, c in slots:
                if s_idx == source_slot:
                    return c, "pc-sa2"
            raise ValueError(f"Slot {source_slot} is empty in {source.name}.")
        return slots[0][1], "pc-sa2"

    if kind == "pc-sadx":
        slots = read_pc_sadx_slots(source)
        if not slots:
            raise ValueError(f"No Chao present in PC Steam SADX save {source.name}.")
        if source_slot is not None:
            for s_idx, c in slots:
                if s_idx == source_slot:
                    return c, "pc-sadx"
            raise ValueError(f"Slot {source_slot} is empty in {source.name}.")
        return slots[0][1], "pc-sadx"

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


def _verify_destination_readback(
    dest: Path,
    target: str,
    expected: CanonicalChao,
    used_slot: int | None = None,
) -> None:
    """Verify destination checksum and parsed Chao/Egg match expected state."""
    if not dest.exists():
        raise RuntimeError(f"Read-back verification failed: destination missing ({dest}).")

    if target == "gba":
        if expected.is_egg:
            parsed, _ = _read_gba_egg_safe(dest)
            if parsed is None or not parsed.is_egg:
                raise RuntimeError("Read-back verification failed: GBA Egg slot could not be confirmed.")
        else:
            parsed, _ = read_gba_chao(dest)
            if parsed is None or (expected.name and parsed.name != expected.name):
                raise RuntimeError(
                    f"Read-back verification failed: GBA Chao mismatch "
                    f"(expected {expected.name!r}, got {parsed.name if parsed else None!r})."
                )
        return

    if target in ("ngpc", "devanced"):
        parsed_chao, parsed_egg, _ = _read_ngpc_slots_safe(dest)
        if expected.is_egg:
            if parsed_egg is None or not parsed_egg.is_egg:
                raise RuntimeError("Read-back verification failed: NGPC Egg slot could not be confirmed.")
        else:
            if parsed_chao is None or (expected.name and parsed_chao.name != expected.name):
                raise RuntimeError(
                    f"Read-back verification failed: NGPC Chao mismatch "
                    f"(expected {expected.name!r}, got {parsed_chao.name if parsed_chao else None!r})."
                )
        return

    if target == "pc-sa2":
        raw = dest.read_bytes()
        if not verify_pc_sa2_checksum(raw):
            raise RuntimeError("Read-back verification failed: PC Steam SA2 checksum invalid.")
        slots = read_pc_sa2_slots(raw)
        slot_map = {idx: c for idx, c in slots}
        if used_slot is None or used_slot not in slot_map:
            raise RuntimeError(
                f"Read-back verification failed: PC Steam SA2 slot {used_slot} missing after write."
            )
        parsed = slot_map[used_slot]
        if expected.is_egg and not parsed.is_egg:
            raise RuntimeError("Read-back verification failed: expected PC SA2 Egg in written slot.")
        return

    if target == "pc-sadx":
        raw = dest.read_bytes()
        if not verify_pc_sadx_checksum(raw):
            raise RuntimeError("Read-back verification failed: PC Steam SADX checksum invalid.")
        slots = read_pc_sadx_slots(raw)
        slot_map = {idx: c for idx, c in slots}
        if used_slot is None or used_slot not in slot_map:
            raise RuntimeError(
                f"Read-back verification failed: PC Steam SADX slot {used_slot} missing after write."
            )
        parsed = slot_map[used_slot]
        if expected.is_egg and not parsed.is_egg:
            raise RuntimeError("Read-back verification failed: expected PC SADX Egg in written slot.")
        return

    if target in ("gc-sa2b", "gc-sadx"):
        raw = dest.read_bytes()
        if not verify_gc_gci_checksum(raw):
            raise RuntimeError("Read-back verification failed: GameCube .gci checksum invalid.")
        _, slots = read_gc_chao_slots(raw)
        slot_map = {idx: c for idx, c in slots}
        if used_slot is None or used_slot not in slot_map:
            raise RuntimeError(
                f"Read-back verification failed: GameCube slot {used_slot} missing after write."
            )
        parsed = slot_map[used_slot]
        if expected.is_egg and not parsed.is_egg:
            raise RuntimeError("Read-back verification failed: expected GameCube Egg in written slot.")
        return

    if target in ("dc-sa2-vm", "dc-sa1-vm"):
        is_sa2 = target == "dc-sa2-vm"
        vmu_fname = VMU_NAME_SA2_VM if is_sa2 else VMU_NAME_SA1_VM
        if dest.suffix.lower() == ".bin":
            vmu = VmuImage.from_file(dest)
            vms = vmu.extract_file(vmu_fname)
        elif dest.suffix.lower() == ".dci":
            _, vms = parse_dci(dest.read_bytes())
        else:
            vms = dest.read_bytes()
        parsed = read_sa2_vm_capsule(vms) if is_sa2 else read_sa1_vm_capsule(vms)
        if parsed is None:
            raise RuntimeError(f"Read-back verification failed: {vmu_fname} capsule is empty.")
        return

    if target in ("dc-sa2-alf", "dc-sa1-alf"):
        is_sa2 = target == "dc-sa2-alf"
        vmu_fname = VMU_NAME_SA2_ALF if is_sa2 else VMU_NAME_SA1_ALF
        if dest.suffix.lower() == ".bin":
            vmu = VmuImage.from_file(dest)
            vms = vmu.extract_file(vmu_fname)
        elif dest.suffix.lower() == ".dci":
            _, vms = parse_dci(dest.read_bytes())
        else:
            vms = dest.read_bytes()
        slots = read_sa2_alf_slots(vms) if is_sa2 else read_sa1_alf_slots(vms)
        slot_map = {idx: c for idx, c in slots}
        if used_slot is None or used_slot not in slot_map:
            raise RuntimeError(f"Read-back verification failed: {vmu_fname} slot {used_slot} missing.")
        return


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
    source_egg: bool = False,
    allow_experimental: bool = False,
    ignore_in_use: bool = False,
    auto_restore: bool = True,
    dest_garden: int | None = None,
) -> list[str]:
    """Execute a Verified Move Transaction (D16) with backups, verification, Passport, and sidecar."""
    if source.resolve() == dest.resolve():
        raise ValueError(
            f"Refusing transfer: source and destination refer to the exact same file ({source})."
        )

    # Step 2: Experimental target gate
    if target in EXPERIMENTAL_TARGETS and not (force or allow_experimental):
        raise ValueError(
            f"Target '{target}' is marked EXPERIMENTAL (Dreamcast struct offsets not yet fully sourced). "
            "Pass --allow-experimental or --force (or allow_experimental=True / force=True) to opt in."
        )

    logs: list[str] = []
    if target in EXPERIMENTAL_TARGETS:
        logs.append(
            f"WARNING: Target '{target}' is EXPERIMENTAL; verify the resulting Dreamcast save in an emulator."
        )

    chao_before, src_kind = load_source_chao(
        source,
        source_slot=source_slot,
        source_container=source_container,
        source_egg=source_egg,
    )

    # Step 1b: SA2 Kindergarten classroom protection guard
    if not force:
        if not copy_only and _slot_in_kindergarten(source, src_kind, source_slot):
            raise ValueError(
                "Source Chao appears to be enrolled in SA2 Kindergarten. "
                "Pick it up from the Kindergarten classroom in-game first so nothing is erased "
                "(or pass --force / copy_only=True to override)."
            )
        if dest_slot is not None and _slot_in_kindergarten(dest, target, dest_slot):
            raise ValueError(
                f"Destination slot {dest_slot + 1} contains a Chao enrolled in SA2 Kindergarten. "
                "Pick another empty spot or pick it up in-game first."
            )

    # Step 1: File-lock and running-emulator safety check
    if not ignore_in_use:
        check_pairs: list[tuple[Path, str]] = [(dest, target)]
        if not copy_only:
            check_pairs.append((source, src_kind))
        in_use_warnings = inuse.check_safe_to_write(check_pairs)
        if in_use_warnings:
            reasons = "; ".join(w.reason for w in in_use_warnings)
            raise ValueError(
                f"Save file appears to be in use: {reasons} "
                "Close the emulator first or pass --ignore-in-use (ignore_in_use=True) to override."
            )

    logs.append(f"Loaded source ({src_kind}): {chao_before.display_name()} [{chao_before.type_name()}]")

    # Step 3: Auto-restore dropped traits from explicit sidecar, matching sidecar, or Passport history
    working_chao = chao_before
    effective_sidecar = (
        sidecar_restore
        if sidecar_restore is not None
        else (find_matching_sidecar(source) if auto_restore else None)
    )
    if effective_sidecar is not None and effective_sidecar.exists():
        working_chao, restored = apply_sidecar_restore(working_chao, effective_sidecar, target=target)
        if restored:
            logs.append(f"Restored from sidecar ({effective_sidecar.name}): {', '.join(restored)}")
    elif auto_restore:
        dropped_hist, _ = history.find_passport_restore(working_chao, target)
        if dropped_hist:
            working_chao, restored = apply_dropped_traits(working_chao, dropped_hist, target=target)
            if restored:
                logs.append(f"Restored from Chao Passport: {', '.join(restored)}")

    adapted, report = adapt_for_target(working_chao, _effective_adapt_target(dest, target))
    for w in report.warnings:
        if not w.startswith("Garden mapped from "):
            logs.append(f"WARNING: {w}")
    unlocked = _detect_dest_unlocked_gardens(dest, target)
    resolved_g, garden_note = resolve_dest_garden(
        working_chao.garden,
        target,
        dest_garden=dest_garden,
        unlocked_gardens=unlocked,
    )
    adapted.garden = resolved_g
    if garden_note:
        logs.append(f"WARNING: {garden_note}")

    # Step 4: Snapshot source & dest into history backup store + .bak (when dest exists)
    backup_entry = history.create_backup_entry(
        source_path=source,
        dest_path=dest,
        chao_label=chao_before.display_name(),
        target=target,
        copy_only=copy_only,
    )
    logs.append(f"Created undo snapshot: {backup_entry['backup_id']}")
    if dest.exists():
        bak = backup_file(dest)
        logs.append(f"Created destination backup: {bak}")

    # Step 5: Write destination atomically (supporting Egg-only writes on NGPC & GBA)
    used_slot: int | None = dest_slot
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
        if adapted.is_egg:
            patched_sav = _patch_gba_egg_safe(donor_path.read_bytes(), adapted)
            atomic_write_bytes(dest, patched_sav)
            logs.append(f"Wrote GBA Egg slot: {dest} ({len(patched_sav)} bytes)")
        else:
            patched_sav = patch_gba_chao(donor_path.read_bytes(), adapted)
            atomic_write_bytes(dest, patched_sav)
            logs.append(f"Wrote GBA Tiny Chao Garden save: {dest} ({len(patched_sav)} bytes)")

    elif target == "ngpc":
        if adapted.is_egg:
            patched_ngpc = _write_ngpc_egg_safe(dest, adapted)
            atomic_write_bytes(dest, patched_ngpc)
            logs.append(f"Wrote NGPC Egg slot: {dest} ({len(patched_ngpc)} bytes)")
        else:
            patched_ngpc = write_ngpc_chao(dest, adapted)
            atomic_write_bytes(dest, patched_ngpc)
            logs.append(f"Wrote NGPC Tiny Chao Garden save: {dest} ({len(patched_ngpc)} bytes)")

    elif target == "devanced":
        if adapted.is_egg:
            patched_ngpc = _write_ngpc_egg_safe(dest, adapted)
            atomic_write_bytes(dest, patched_ngpc)
            logs.append(f"Wrote Sonic Devanced NGPC Egg slot: {dest} ({len(patched_ngpc)} bytes)")
        else:
            patched_ngpc, dev_warns = write_devanced_chao(dest, adapted)
            for w in dev_warns:
                logs.append(f"WARNING: {w}")
            atomic_write_bytes(dest, patched_ngpc)
            logs.append(f"Wrote Sonic Devanced NGPC save: {dest} ({len(patched_ngpc)} bytes)")

    elif target == "pc-sa2":
        donor_path = donor if donor is not None else dest
        if not donor_path.exists():
            raise ValueError("Target 'pc-sa2' requires an existing donor PC Steam SA2 SONIC2B__ALF file.")
        patched_alf, used_slot = patch_pc_sa2_slot(
            donor_path.read_bytes(), adapted, slot_index=dest_slot
        )
        atomic_write_bytes(dest, patched_alf)
        logs.append(f"Wrote PC Steam SA2 SONIC2B__ALF (slot {used_slot}): {dest} ({len(patched_alf)} bytes)")

    elif target == "pc-sadx":
        donor_path = donor if donor is not None else dest
        if not donor_path.exists():
            raise ValueError("Target 'pc-sadx' requires an existing donor PC Steam SADX .snc file.")
        patched_snc, used_slot = patch_pc_sadx_slot(
            donor_path.read_bytes(), adapted, slot_index=dest_slot
        )
        atomic_write_bytes(dest, patched_snc)
        logs.append(f"Wrote PC Steam SADX .snc (slot {used_slot}): {dest} ({len(patched_snc)} bytes)")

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

    # Step 6: Read back & verify destination BEFORE mutating source!
    _verify_destination_readback(dest, target, adapted, used_slot=used_slot)
    logs.append("Verified destination read-back and checksum.")

    # Step 7: Authentic Move semantics (only after verification succeeds)
    if not copy_only:
        if src_kind == "gba-egg":
            if source.suffix.lower() in (".sps", ".xps"):
                logs.append("NOTE: Source is a read-only .sps/.xps snapshot; source file left untouched.")
            else:
                src_bak = backup_file(source)
                atomic_write_bytes(source, _clear_gba_egg_safe(source.read_bytes()))
                logs.append(f"Authentic Move: cleared source GBA Egg slot only (backup at {src_bak}).")
        elif src_kind == "gba":
            if source.suffix.lower() in (".sps", ".xps"):
                logs.append("NOTE: Source is a read-only .sps/.xps snapshot; source file left untouched.")
            else:
                src_bak = backup_file(source)
                atomic_write_bytes(source, clear_gba_chao(source.read_bytes()))
                logs.append(f"Authentic Move: cleared source GBA Chao slot (backup at {src_bak}).")
        elif src_kind == "ngpc-egg":
            src_bak = backup_file(source)
            atomic_write_bytes(source, _clear_ngpc_egg_safe(source))
            logs.append(f"Authentic Move: cleared NGPC Egg slot only (backup at {src_bak}).")
        elif src_kind == "ngpc":
            src_bak = backup_file(source)
            atomic_write_bytes(source, _clear_ngpc_chao_safe(source))
            logs.append(f"Authentic Move: cleared NGPC Chao slot (backup at {src_bak}).")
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
        elif src_kind == "pc-sa2":
            src_bak = backup_file(source)
            raw = source.read_bytes()
            slots = read_pc_sa2_slots(raw)
            idx = source_slot if source_slot is not None else slots[0][0]
            atomic_write_bytes(source, clear_pc_sa2_slot(raw, idx))
            logs.append(f"Authentic Move: cleared PC Steam SA2 slot {idx} (backup at {src_bak}).")
        elif src_kind == "pc-sadx":
            src_bak = backup_file(source)
            raw = source.read_bytes()
            slots = read_pc_sadx_slots(raw)
            idx = source_slot if source_slot is not None else slots[0][0]
            atomic_write_bytes(source, clear_pc_sadx_slot(raw, idx))
            logs.append(f"Authentic Move: cleared PC Steam SADX slot {idx} (backup at {src_bak}).")
        elif src_kind in ("gc-sa2b", "gc-sadx"):
            src_bak = backup_file(source)
            raw = source.read_bytes()
            _, slots = read_gc_chao_slots(raw)
            idx = source_slot if source_slot is not None else slots[0][0]
            atomic_write_bytes(source, clear_gc_chao_slot(raw, idx))
            logs.append(f"Authentic Move: cleared GameCube {src_kind} slot {idx} (backup at {src_bak}).")
        else:
            logs.append("NOTE: Source VMU capsule/DCI kept intact (Move clears writable garden saves).")

    # Step 8: Write JSON sidecar receipt and record Chao Passport + Undo entry
    sidecar = write_sidecar(dest, working_chao, report)
    logs.append(f"Wrote round-trip JSON sidecar: {sidecar}")

    transfer_id = history.record_transfer(
        chao_before=chao_before,
        chao_after=adapted,
        source_path=source,
        dest_path=dest,
        source_kind=src_kind,
        target=target,
        warnings=report.warnings,
        dropped_traits=report.dropped_traits,
        backup_entry=backup_entry,
    )
    logs.append(f"Recorded Chao Passport transfer: {transfer_id}")

    return logs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="chao-bridge",
        description="Bidirectional Chao transfer bridge for GBA Tiny Chao Garden, Sega Dreamcast, and NGPC.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_insp = sub.add_parser("inspect", help="Inspect a GBA, Dreamcast VMU/VMS/DCI, GameCube, or NGPC save file.")
    p_insp.add_argument("path", type=Path)

    p_conv = sub.add_parser("convert", help="Transfer a Chao or Egg between GBA, Dreamcast, GameCube, and NGPC saves.")
    p_conv.add_argument("--source", type=Path, required=True, help="Source save file.")
    p_conv.add_argument("--dest", type=Path, required=True, help="Destination save file or Flycast VMU .bin.")
    p_conv.add_argument(
        "--target",
        choices=["dc-sa2-vm", "dc-sa2-alf", "dc-sa1-vm", "dc-sa1-alf", "gba", "ngpc", "devanced", "gc-sa2b", "gc-sadx", "pc-sadx", "pc-sa2"],
        default="dc-sa2-vm",
        help="Target format (default: dc-sa2-vm Chao Adventure 2 Transporter capsule).",
    )
    p_conv.add_argument("--donor", type=Path, default=None, help="Optional clean donor template (.vms/.sav/.dci).")
    p_conv.add_argument("--source-slot", type=int, default=None, help="Source slot index for Dreamcast *_ALF or GameCube.")
    p_conv.add_argument("--source-egg", action="store_true", help="Read the coexisting unhatched Egg slot from source.")
    p_conv.add_argument("--dest-slot", type=int, default=None, help="Destination slot index for Dreamcast *_ALF or GameCube.")
    p_conv.add_argument("--copy", action="store_true", help="Copy without clearing source Chao slot (default is Move).")
    p_conv.add_argument("--sidecar", type=Path, default=None, help="Optional JSON sidecar to restore dropped traits.")
    p_conv.add_argument("--export-vmi-dci", type=Path, default=None, help="Also export .VMS/.VMI/.DCI to this folder.")
    p_conv.add_argument("--force", action="store_true", help="Allow experimental targets (Dreamcast SA2/SA1 capsule).")
    p_conv.add_argument(
        "--allow-experimental",
        action="store_true",
        help="Opt in to experimental targets (Dreamcast SA2/SA1 capsule).",
    )
    p_conv.add_argument(
        "--dest-garden",
        type=int,
        default=None,
        help="Optional destination garden ID (1-3 for SA1/SA2/SA2B, 4-6 for SADX).",
    )
    p_conv.add_argument(
        "--ignore-in-use",
        action="store_true",
        help="Skip file-lock and running-emulator checks before writing.",
    )

    sub.add_parser("undo", help="Undo the most recent transfer using the backup store.")
    sub.add_parser("backups", help="List transfer backup snapshots (newest first).")
    sub.add_parser("passport", help="List Chao Passport records and visit counts.")
    p_disc = sub.add_parser("discover", help="Scan emulator save folders for Chao saves.")
    p_disc.add_argument(
        "--extra-dir",
        action="append",
        default=[],
        help="Additional directory to scan (may be passed multiple times).",
    )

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

    p_art = sub.add_parser(
        "extract-art",
        help="Extract optional Chao & Egg sprite PNGs from any Sonic Advance / SA2 / Pinball Party GBA ROM.",
    )
    p_art.add_argument("--rom", "--oracle", dest="rom", type=Path, required=True, help="Path to any supported .gba ROM.")
    p_art.add_argument("--install", action="store_true", help="Install into user art folder.")
    p_art.add_argument("--out", type=Path, default=None, help="Output directory for extracted art pack.")
    p_art.add_argument("--zip", type=Path, default=None, help="Output zip path for extracted art pack.")
    p_art.add_argument("--scale", type=int, default=3, help="Nearest-neighbor upscale factor (default: 3).")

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
            source_egg=args.source_egg,
            allow_experimental=args.allow_experimental,
            ignore_in_use=args.ignore_in_use,
            dest_garden=args.dest_garden,
        )
        for line in logs:
            print(line)
        return 0

    if args.cmd == "undo":
        for line in history.undo_last_transfer():
            print(line)
        return 0

    if args.cmd == "backups":
        entries = history.list_backups()
        if not entries:
            print("No backup snapshots found.")
            return 0
        for e in entries:
            status = "UNDONE" if e.get("undone") else "ACTIVE"
            print(
                f"{e.get('backup_id')}  [{status}]  {e.get('timestamp_utc')}  "
                f"{e.get('chao_label')} -> {e.get('target')}"
            )
        return 0

    if args.cmd == "passport":
        records = history.list_passports()
        if not records:
            print("No Chao Passport records found.")
            return 0
        for r in records:
            visits = r.get("visits", [])
            kind_tag = "Egg" if r.get("is_egg") else "Chao"
            print(
                f"{r.get('fingerprint')}  [{kind_tag}]  {r.get('display_name')}  "
                f"({len(visits)} visit(s))"
            )
        return 0

    if args.cmd == "discover":
        found = discovery.discover_saves(extra_scan_dirs=args.extra_dir or None)
        if not found:
            print("No supported Chao saves discovered.")
            return 0
        for item in found:
            print(f"[{item.emulator}] {item.kind:6s}  {item.friendly_label}  -> {item.path}")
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

    if args.cmd == "extract-art":
        from .sprite_extractor import export_art_pack_zip, install_art_pack_from_rom

        if not args.install and args.out is None and args.zip is None:
            print("Specify at least one of --install, --out <dir>, or --zip <file>.")
            return 1
        if args.install:
            dest, count, label = install_art_pack_from_rom(args.rom, scale=args.scale)
            print(f"Installed {count} PNG sprites ({label}) to {dest}")
        if args.out is not None:
            dest, count, label = install_art_pack_from_rom(args.rom, dest_dir=args.out, scale=args.scale)
            print(f"Installed {count} PNG sprites ({label}) to {dest}")
        if args.zip is not None:
            count, label = export_art_pack_zip(args.rom, args.zip, scale=args.scale)
            print(f"Wrote {count} PNG sprites ({label}) to {args.zip}")
        return 0

    if args.cmd == "gui":
        from .gui import launch_gui

        launch_gui()
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
