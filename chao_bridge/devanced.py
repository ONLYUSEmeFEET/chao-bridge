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
    parse_ngpc_record,
    write_ngpc_chao,
)


def inspect_devanced_flash(path: Path) -> tuple[CanonicalChao | None, dict[str, int], list[str]]:
    """Inspect a Sonic Devanced .flash/.ngf save and report v1->v2 upgrade notices."""
    warnings: list[str] = []
    data = path.read_bytes()
    rec = find_latest_ngpc_record(data)
    if rec is None:
        raise ValueError(f"No valid Sonic Devanced SNDV journal record found in {path.name}.")
    if rec.version < NGPC_VERSION_V2:
        warnings.append(
            f"Save record in {path.name} is SNDV v{rec.version} (pre-Chao). "
            "Transferring a Chao will upgrade it to SNDV v2 while preserving main-game progress."
        )
    chao = parse_ngpc_record(rec)
    meta = {
        "offset": rec.offset,
        "version": rec.version,
        "save_seq": rec.save_seq,
        "ring_bank": rec.ring_bank,
        "chao_flags": rec.chao_flags,
    }
    return chao, meta, warnings


def write_devanced_chao(
    path: Path,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
) -> tuple[bytes, list[str]]:
    """Write a Chao into a Sonic Devanced .flash/.ngf save (header-safe, v1->v2 preserving)."""
    warnings: list[str] = []
    if path.exists():
        raw = path.read_bytes()
        rec = find_latest_ngpc_record(raw)
        if rec is not None and rec.version < NGPC_VERSION_V2:
            warnings.append(
                f"Upgrading {path.name} from SNDV v{rec.version} to SNDV v2 (main-game bytes 0x05..0x17 preserved)."
            )
        # Preserve all bytes outside the 256-byte journal slot (including emulator .flash headers)
        out = write_ngpc_chao(path, chao, ring_bank=ring_bank)
        return out, warnings
    return build_ngpc_record(chao, base_record=None, ring_bank=ring_bank, version=NGPC_VERSION_V3), warnings
