"""Sonic Devanced (2M / 4M NGPC cart) save adapter built on the unified v2 SNDV journal."""

from __future__ import annotations

from pathlib import Path

from .model import CanonicalChao
from .ngpc_tcg import (
    NGPC_RECORD_SIZE,
    NGPC_VERSION_V2,
    NGPC_VERSION_V3,
    NGPC_VERSION_V4,
    build_ngpc_record,
    find_latest_ngpc_record,
    find_latest_tcg2_record,
    parse_ngpc_egg,
    parse_ngpc_record,
    parse_tcg2_egg,
    parse_tcg2_record,
    write_ngpc_chao,
    write_ngpc_egg,
)


def inspect_devanced_flash(path: Path) -> tuple[CanonicalChao | None, dict[str, int], list[str]]:
    """Inspect a Sonic Devanced .flash/.ngf save (hybrid TCG2 + SNDV or SNDV-only)."""
    warnings: list[str] = []
    data = path.read_bytes()
    rec = find_latest_ngpc_record(data)
    rec2 = find_latest_tcg2_record(data)
    if rec is None:
        raise ValueError(f"No valid Sonic Devanced SNDV journal record found in {path.name}.")
    if rec.version < NGPC_VERSION_V2:
        warnings.append(
            f"Save record in {path.name} is SNDV v{rec.version} (pre-Chao). "
            "Transferring a Chao will upgrade it to SNDV v2 while preserving main-game progress."
        )
    if rec2 is not None:
        chao = parse_tcg2_record(rec2)
        meta = {
            "offset": rec2.offset,
            "version": rec2.version,
            "save_seq": rec2.save_seq,
            "ring_bank": rec2.ring_bank,
            "chao_flags": rec2.chao_flags,
            "is_devanced": 1,
            "has_tcg2": 1,
            "sndv_version": rec.version,
            "sndv_seq": rec.save_seq,
        }
        return chao, meta, warnings
    chao = parse_ngpc_record(rec)
    meta = {
        "offset": rec.offset,
        "version": rec.version,
        "save_seq": rec.save_seq,
        "ring_bank": rec.ring_bank,
        "chao_flags": rec.chao_flags,
        "is_devanced": 1,
        "has_tcg2": 0,
        "sndv_version": rec.version,
        "sndv_seq": rec.save_seq,
    }
    return chao, meta, warnings


def write_devanced_chao(
    path: Path,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
) -> tuple[bytes, list[str]]:
    """Write a Chao into a Sonic Devanced .flash/.ngf save (header-safe, hybrid-synced)."""
    warnings: list[str] = []
    if path.exists():
        raw = path.read_bytes()
        rec = find_latest_ngpc_record(raw)
        if rec is not None and rec.version < NGPC_VERSION_V2:
            warnings.append(
                f"Upgrading {path.name} from SNDV v{rec.version} to SNDV v2 (main-game bytes 0x05..0x17 preserved)."
            )
        # Preserve all bytes outside the journal slots (including emulator .flash headers & story data)
        out = write_ngpc_chao(path, chao, ring_bank=ring_bank)
        return out, warnings
    return build_ngpc_record(chao, base_record=None, ring_bank=ring_bank, version=NGPC_VERSION_V3), warnings


def inspect_devanced_slots(
    path: Path,
) -> tuple[CanonicalChao | None, CanonicalChao | None, dict[str, int], list[str]]:
    """Inspect a Sonic Devanced .flash/.ngf save and return (chao, egg, meta, warnings)."""
    chao, meta, warnings = inspect_devanced_flash(path)
    data = path.read_bytes()
    rec2 = find_latest_tcg2_record(data)
    if rec2 is not None:
        return chao, parse_tcg2_egg(rec2), meta, warnings
    rec = find_latest_ngpc_record(data)
    egg = parse_ngpc_egg(rec) if rec is not None else None
    return chao, egg, meta, warnings


def write_devanced_egg(
    path: Path,
    egg: CanonicalChao,
    ring_bank: int | None = None,
) -> tuple[bytes, list[str]]:
    """Place an unhatched Egg in a Sonic Devanced .flash/.ngf save without touching active Chao."""
    warnings: list[str] = []
    rec = find_latest_ngpc_record(path.read_bytes())
    if rec is not None and rec.version < NGPC_VERSION_V2:
        warnings.append(
            f"Upgrading {path.name} from SNDV v{rec.version} to SNDV v2 (main-game bytes 0x05..0x17 preserved)."
        )
    return write_ngpc_egg(path, egg, ring_bank=ring_bank), warnings
