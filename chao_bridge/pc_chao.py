"""PC Steam Sonic Adventure DX (SonicAdventureChaoGarden.snc) codec.

Verified bit-exact against a real Steam SADX save file:
  - File size: 51,232 bytes (0xC820, headerless Chao Garden data block; no 0x3040
    GameCube banner/icon header).
  - Checksum: exact Sega "chao" (0x6368616F) / "hoge" (0x686F6765) CRC-32 over
    raw[0x0000:0xC820] with sum bytes interleaved at (0xC81D, 0xC818, 0xC81F,
    0xC81A) and pad byte 0xC81B zeroed during calculation.
  - Slots: 24 x 0x800-byte little-endian Chao structs starting at 0x0818
    (matching GC SADX 0x3858 - 0x3040).
  - Garden ID: raw[0x0000:0x0004] stamped into slot[0x90:0x94] on write.

Note: Both PC Steam Sonic Adventure DX (SonicAdventureChaoGarden.snc, 51,232 B LE)
and PC Steam Sonic Adventure 2 (SONIC2B__ALF, 65,536 B LE) are verified bit-exact
against real user Steam saves.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .gba_tcg import parse_sa2b_chao_block, patch_sa2b_chao_block
from .gc_chao import (
    _GC_CHAO_CRC_TABLE,
    _GC_SUM_AT,
    _GC_SUM_PAD,
    compute_gc_chao_checksum,
    fix_gc_chao_checksum,
    read_gc_chao_checksum,
)
from .model import CanonicalChao, normalize_garden_for_target

PC_SADX_SIZE = 0xC820  # 51,232 bytes
PC_SADX_SLOTS_BASE = 0x0818  # 0x3858 - 0x3040
PC_SA2_SIZE = 0x10000  # 65,536 bytes (no 0x40 .gci header)
PC_SA2_SUM_OFF = 0x24C
PC_SA2_SLOTS_BASE = 0x3AA4
PC_SLOT_SIZE = 0x800
PC_SLOT_COUNT = 24


def compute_pc_sadx_checksum(raw: bytes | bytearray) -> int:
    """Compute the Sega PC Steam SADX 32-bit 'chao'/'hoge' checksum."""
    if len(raw) < PC_SADX_SIZE:
        raise ValueError(f"Expected {PC_SADX_SIZE}-byte PC SADX save, got {len(raw)} bytes.")
    z = bytearray(raw[:PC_SADX_SIZE])
    for k in (*_GC_SUM_AT, _GC_SUM_PAD):
        z[k] = 0
    v = 0x6368616F  # "chao"
    for b in z[:PC_SADX_SIZE]:
        v = _GC_CHAO_CRC_TABLE[(b ^ v) & 0xFF] ^ (v >> 8)
    return (0x686F6765 ^ v) & 0xFFFFFFFF  # "hoge"


def read_pc_sadx_checksum(raw: bytes | bytearray) -> int:
    """Read the 4 interleaved checksum bytes from a PC Steam SADX save."""
    if len(raw) < PC_SADX_SIZE:
        raise ValueError(f"Expected {PC_SADX_SIZE}-byte PC SADX save, got {len(raw)} bytes.")
    return sum(raw[_GC_SUM_AT[i]] << (8 * i) for i in range(4))


def fix_pc_sadx_checksum(buf: bytearray) -> None:
    """Recalculate and store the Sega PC Steam SADX checksum in place."""
    val = compute_pc_sadx_checksum(buf)
    for i, k in enumerate(_GC_SUM_AT):
        buf[k] = (val >> (8 * i)) & 0xFF


def verify_pc_sadx_checksum(raw: bytes | bytearray) -> bool:
    """Return True if raw is a 51,232-byte PC Steam SADX save with a valid checksum."""
    if len(raw) != PC_SADX_SIZE:
        return False
    return compute_pc_sadx_checksum(raw) == read_pc_sadx_checksum(raw)


def is_pc_sadx_save(raw: bytes | bytearray) -> bool:
    """Strict magic/size/CRC check for PC Steam SonicAdventureChaoGarden.snc."""
    return verify_pc_sadx_checksum(raw)


def read_pc_sadx_slots(path_or_bytes: Path | bytes) -> list[tuple[int, CanonicalChao]]:
    """Read all occupied (slot_index, CanonicalChao) entries from a PC Steam SADX save."""
    raw = path_or_bytes.read_bytes() if isinstance(path_or_bytes, Path) else path_or_bytes
    if not verify_pc_sadx_checksum(raw):
        raise ValueError("Invalid PC Steam SADX Chao Garden save (bad size or checksum).")
    found: list[tuple[int, CanonicalChao]] = []
    for i in range(PC_SLOT_COUNT):
        off = PC_SADX_SLOTS_BASE + i * PC_SLOT_SIZE
        chao = parse_sa2b_chao_block(raw[off : off + PC_SLOT_SIZE], origin="PC_SADX", endian="<")
        if chao is not None:
            found.append((i, chao))
    return found


def detect_pc_sadx_unlocked_gardens(raw: bytes) -> set[int]:
    """Return the set of SADX gardens (0x04..0x06) that appear unlocked/visited."""
    unlocked: set[int] = {0x04}
    if len(raw) < PC_SADX_SIZE:
        return unlocked
    for i in range(PC_SLOT_COUNT):
        off = PC_SADX_SLOTS_BASE + i * PC_SLOT_SIZE
        chao_type = raw[off + 0x80]
        garden = raw[off + 0x81]
        init_flag = raw[off + 0x84]
        if chao_type != 0x00 and init_flag == 0xFF and garden in (0x04, 0x05, 0x06):
            unlocked.add(garden)
    return unlocked


def patch_pc_sadx_slot(
    donor_raw: bytes,
    chao: CanonicalChao,
    slot_index: int | None = None,
) -> tuple[bytes, int]:
    """Inject a CanonicalChao or Egg into a PC Steam SADX .snc and fix its checksum."""
    if not verify_pc_sadx_checksum(donor_raw):
        raise ValueError("Invalid PC Steam SADX donor save (bad size or checksum).")
    out = bytearray(donor_raw)

    if slot_index is None:
        for i in range(PC_SLOT_COUNT):
            off = PC_SADX_SLOTS_BASE + i * PC_SLOT_SIZE
            if out[off + 0x80] == 0x00:
                slot_index = i
                break
        if slot_index is None:
            raise ValueError("All 24 PC Steam SADX Chao slots are occupied; specify --dest-slot.")
    if not (0 <= slot_index < PC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")

    off = PC_SADX_SLOTS_BASE + slot_index * PC_SLOT_SIZE
    old_block = bytes(out[off : off + PC_SLOT_SIZE])
    was_empty = old_block[0x80] == 0x00
    patched = bytearray(patch_sa2b_chao_block(old_block, chao, endian="<"))

    patched[0x81] = normalize_garden_for_target(chao.garden, "pc-sadx")

    # Stamp this garden's ID (raw[0:4]) into slot[0x90:0x94] and ensure non-zero Chao ID
    patched[0x90:0x94] = out[0x00:0x04]
    patched[0x94:0x98] = b"\x00\x00\x00\x00"
    if patched[0x98:0x9C] == b"\x00\x00\x00\x00":
        struct.pack_into("<I", patched, 0x98, 0x6E000001 + slot_index)

    if was_empty:
        patched[0x4E4:0x4EC] = b"\xFF" * 8
        if not chao.is_egg:
            struct.pack_into("<I", patched, 0x4DC, 0xFF)

    out[off : off + PC_SLOT_SIZE] = patched
    fix_pc_sadx_checksum(out)
    return bytes(out), slot_index


def clear_pc_sadx_slot(raw: bytes, slot_index: int) -> bytes:
    """Clear a Chao/Egg slot in a PC Steam SADX .snc and fix its checksum (Move semantics)."""
    if not verify_pc_sadx_checksum(raw):
        raise ValueError("Invalid PC Steam SADX save (bad size or checksum).")
    if not (0 <= slot_index < PC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")
    out = bytearray(raw)
    off = PC_SADX_SLOTS_BASE + slot_index * PC_SLOT_SIZE
    out[off : off + PC_SLOT_SIZE] = b"\x00" * PC_SLOT_SIZE
    fix_pc_sadx_checksum(out)
    return bytes(out)


# ---------------------------------------------------------------------------
# PC Steam Sonic Adventure 2 (SONIC2B__ALF, 65,536 B Little-Endian)
# ---------------------------------------------------------------------------


def verify_pc_sa2_checksum(raw: bytes | bytearray) -> bool:
    """Return True if raw is a 65,536-byte PC Steam SA2 SONIC2B__ALF with a valid checksum."""
    if len(raw) != PC_SA2_SIZE:
        return False
    return compute_gc_chao_checksum(raw, PC_SA2_SUM_OFF) == read_gc_chao_checksum(raw, PC_SA2_SUM_OFF)


def is_pc_sa2_save(raw: bytes | bytearray) -> bool:
    """Strict magic/size/CRC check for PC Steam SONIC2B__ALF."""
    if len(raw) != PC_SA2_SIZE:
        return False
    if not raw[:32].startswith(b"SONIC ADVENTURE 2"):
        return False
    return verify_pc_sa2_checksum(raw)


def read_pc_sa2_slots(path_or_bytes: Path | bytes) -> list[tuple[int, CanonicalChao]]:
    """Read all occupied (slot_index, CanonicalChao) entries from a PC Steam SA2 SONIC2B__ALF."""
    raw = path_or_bytes.read_bytes() if isinstance(path_or_bytes, Path) else path_or_bytes
    if not verify_pc_sa2_checksum(raw):
        raise ValueError("Invalid PC Steam SA2 SONIC2B__ALF save (bad size or checksum).")
    found: list[tuple[int, CanonicalChao]] = []
    for i in range(PC_SLOT_COUNT):
        off = PC_SA2_SLOTS_BASE + i * PC_SLOT_SIZE
        chao = parse_sa2b_chao_block(raw[off : off + PC_SLOT_SIZE], origin="PC_SA2", endian="<")
        if chao is not None:
            found.append((i, chao))
    return found


def detect_pc_sa2_unlocked_gardens(raw: bytes) -> set[int]:
    """Return the set of PC Steam SA2 gardens (0x01..0x03) that appear unlocked/visited."""
    unlocked: set[int] = {0x01}
    if len(raw) < PC_SA2_SIZE:
        return unlocked
    flags = struct.unpack_from("<I", raw, 0x304C)[0]
    if flags & 0x10:
        unlocked.add(0x02)
    if flags & 0x40:
        unlocked.add(0x03)
    for i in range(PC_SLOT_COUNT):
        off = PC_SA2_SLOTS_BASE + i * PC_SLOT_SIZE
        chao_type = raw[off + 0x80]
        garden = raw[off + 0x81]
        init_flag = raw[off + 0x84]
        if chao_type != 0x00 and init_flag == 0xFF and garden in (0x01, 0x02, 0x03):
            unlocked.add(garden)
    return unlocked


def patch_pc_sa2_slot(
    donor_raw: bytes,
    chao: CanonicalChao,
    slot_index: int | None = None,
) -> tuple[bytes, int]:
    """Inject a CanonicalChao or Egg into a PC Steam SA2 SONIC2B__ALF and fix its checksum."""
    if not verify_pc_sa2_checksum(donor_raw):
        raise ValueError("Invalid PC Steam SA2 SONIC2B__ALF donor save (bad size or checksum).")
    out = bytearray(donor_raw)

    if slot_index is None:
        for i in range(PC_SLOT_COUNT):
            off = PC_SA2_SLOTS_BASE + i * PC_SLOT_SIZE
            if out[off + 0x80] == 0x00:
                slot_index = i
                break
        if slot_index is None:
            raise ValueError("All 24 PC Steam SA2 Chao slots are occupied; specify --dest-slot.")
    if not (0 <= slot_index < PC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")

    off = PC_SA2_SLOTS_BASE + slot_index * PC_SLOT_SIZE
    old_block = bytes(out[off : off + PC_SLOT_SIZE])
    patched = bytearray(patch_sa2b_chao_block(old_block, chao, endian="<"))

    patched[0x81] = normalize_garden_for_target(chao.garden, "pc-sa2")

    # Stamp this garden's ID (raw[0x3044:0x3048]) into slot[0x90:0x94]
    patched[0x90:0x94] = out[0x3044:0x3048]
    patched[0x94:0x98] = b"\x00\x00\x00\x00"
    if patched[0x98:0x9C] == b"\x00\x00\x00\x00" and any(out[0x3044:0x3048]):
        struct.pack_into("<I", patched, 0x98, 0x6E000001 + slot_index)

    out[off : off + PC_SLOT_SIZE] = patched
    fix_gc_chao_checksum(out, PC_SA2_SUM_OFF)
    return bytes(out), slot_index


def is_pc_sa2_slot_in_kindergarten(raw: bytes, slot_index: int) -> bool:
    """Return True if the specified PC Steam SA2 slot appears enrolled in Kindergarten."""
    if not (0 <= slot_index < PC_SLOT_COUNT) or len(raw) < PC_SA2_SIZE:
        return False
    off = PC_SA2_SLOTS_BASE + slot_index * PC_SLOT_SIZE
    slot = raw[off : off + PC_SLOT_SIZE]
    if slot[0x80] == 0x00:
        return False
    if slot[0x81] == 0x09:
        return True
    uid = slot[0x98:0x9C]
    if any(uid) and uid in raw[0x3058:PC_SA2_SLOTS_BASE]:
        return True
    return False


def clear_pc_sa2_slot(raw: bytes, slot_index: int) -> bytes:
    """Clear a Chao/Egg slot in a PC Steam SA2 SONIC2B__ALF and fix its checksum (Move semantics)."""
    if not verify_pc_sa2_checksum(raw):
        raise ValueError("Invalid PC Steam SA2 SONIC2B__ALF save (bad size or checksum).")
    if not (0 <= slot_index < PC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")
    out = bytearray(raw)
    off = PC_SA2_SLOTS_BASE + slot_index * PC_SLOT_SIZE
    out[off : off + PC_SLOT_SIZE] = b"\x00" * PC_SLOT_SIZE
    fix_gc_chao_checksum(out, PC_SA2_SUM_OFF)
    return bytes(out)
