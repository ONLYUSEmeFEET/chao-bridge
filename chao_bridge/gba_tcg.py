"""GBA Tiny Chao Garden (.sav / .srm / .sps / .xps) reader and donor patcher.

Verified directly against:
  - src/v2/tcg_core.h (canonical EU gSaveGameState offsets, base 0x03002FC0)
  - sa2-main/chao_garden/src/save.c, game.c, include/save.h, data/rom_data.bin
  - Real Sonic Advance 1 (.srm/.sps/.xps), Sonic Advance 2 (.sps/.xps), and
    Sonic Pinball Party (.srm/.sps) saves.

Flash layout (64 KiB FLASH_V / FLASH512_V):
  - Sectors 10..15 (offsets 0xA000..0xF000, stride 0x1000) hold 6 rotating
    backups of struct TCG_SaveSectorData (size 0x858 bytes).
  - +0x000 (u16 LE): CRC-16/X-25 over bytes +0x002..+0x857 (length 0x856).
  - +0x002 (u16 LE): Magic (0x0817 = Sonic Advance 1, 0x1965 = SA2 / Pinball Party).
  - +0x004 (u32 LE): Monotonic save_version (highest valid sector wins).
  - +0x008 (u32 LE): Last synced main-game ring counter.
  - +0x00C (u32 LE): Current TCG ring_bank (capped at 99999), mirrored BE at +0x064.
  - +0x01D..+0x01E: Active Chao X/Y position.
  - +0x01F..+0x020: Unhatched Egg X/Y position (default 0x58, 0x68).
  - +0x058 (u8): Active Chao presence (0x00 = present, 0xFF = empty even if stale bytes remain).
  - +0x059 (u8): Coexisting unhatched Egg ID (0xFF = empty, 0x00..0x0F = retail egg ID).
  - +0x058..+0x857 (0x800 bytes): Big-endian GameCube/SA2B-compatible Chao payload.
"""

from __future__ import annotations

import dataclasses
import datetime
import math
import os
import shutil
import struct
import tempfile
from pathlib import Path

from .checksums import crc16_x25
from .model import (
    CHAO_TYPE_EGG,
    CanonicalChao,
    capture_raw_name_bytes,
    decode_sa2_name,
    encode_sa2_name,
)

GBA_SAVE_SIZE = 0x10000  # 64 KiB
TCG_FIRST_SECTOR = 10
TCG_SECTOR_COUNT = 6
TCG_SECTOR_SIZE = 0x1000
TCG_STRUCT_SIZE = 0x858
TCG_CRC_PAYLOAD_LEN = TCG_STRUCT_SIZE - 2  # 0x856

# Canonical EU gSaveGameState offsets (src/v2/tcg_core.h)
TCG_OFF_EGG_X = 0x1F
TCG_OFF_EGG_Y = 0x20
TCG_OFF_CHAO_STATE = 0x58
TCG_OFF_EGG_STATE = 0x59
TCG_DEFAULT_EGG_X = 0x58
TCG_DEFAULT_EGG_Y = 0x68

MAGIC_SA1 = 0x0817
MAGIC_SA2_PINBALL = 0x1965
VALID_MAGICS = (MAGIC_SA1, MAGIC_SA2_PINBALL)


@dataclasses.dataclass
class GbaTcgSector:
    """Represents one validated 0x858-byte GBA Tiny Chao Garden sector."""

    sector_index: int  # 0..5 (physical flash sector 10..15) or -1 if unwrapped snapshot
    file_offset: int
    magic: int
    save_version: int
    rings: int
    raw_sector: bytes
    is_snapshot: bool = False

    @property
    def game_label(self) -> str:
        if self.magic == MAGIC_SA1:
            return "GBA_SA1"
        if self.magic == MAGIC_SA2_PINBALL:
            return "GBA_SA2_PINBALL"
        return f"GBA_0x{self.magic:04X}"


def _find_valid_sectors(data: bytes, is_snapshot: bool) -> list[GbaTcgSector]:
    found: list[GbaTcgSector] = []
    if not is_snapshot and len(data) >= GBA_SAVE_SIZE:
        for i in range(TCG_SECTOR_COUNT):
            off = (TCG_FIRST_SECTOR + i) * TCG_SECTOR_SIZE
            if off + TCG_STRUCT_SIZE > len(data):
                continue
            chk, magic, ver = struct.unpack_from("<HHI", data, off)
            if magic in VALID_MAGICS:
                calc = crc16_x25(data[off + 2 : off + TCG_STRUCT_SIZE])
                if calc == chk:
                    rings = struct.unpack_from("<I", data, off + 0x0C)[0]
                    found.append(
                        GbaTcgSector(
                            sector_index=i,
                            file_offset=off,
                            magic=magic,
                            save_version=ver,
                            rings=rings,
                            raw_sector=data[off : off + TCG_STRUCT_SIZE],
                            is_snapshot=False,
                        )
                    )
        if found:
            return found

    # Fallback / snapshot scan (.sps / .xps / wrapped dumps): scan for valid magic + CRC
    for magic_val in VALID_MAGICS:
        magic_bytes = struct.pack("<H", magic_val)
        idx = 0
        while True:
            pos = data.find(magic_bytes, idx)
            if pos < 0:
                break
            if pos >= 2 and pos - 2 + TCG_STRUCT_SIZE <= len(data):
                off = pos - 2
                chk, magic, ver = struct.unpack_from("<HHI", data, off)
                if crc16_x25(data[off + 2 : off + TCG_STRUCT_SIZE]) == chk:
                    rings = struct.unpack_from("<I", data, off + 0x0C)[0]
                    found.append(
                        GbaTcgSector(
                            sector_index=-1,
                            file_offset=off,
                            magic=magic,
                            save_version=ver,
                            rings=rings,
                            raw_sector=data[off : off + TCG_STRUCT_SIZE],
                            is_snapshot=True,
                        )
                    )
            idx = pos + 1
    return found


def find_active_tcg_sector(path: Path) -> GbaTcgSector:
    """Locate and return the highest-version valid TCG sector in a GBA save or snapshot."""
    data = path.read_bytes()
    is_snap = path.suffix.lower() in (".sps", ".xps")
    sectors = _find_valid_sectors(data, is_snapshot=is_snap)
    if not sectors:
        raise ValueError(
            f"No valid GBA Tiny Chao Garden sector (magic 0x0817/0x1965 + CRC-16/X-25) found in {path.name}."
        )
    return max(sectors, key=lambda s: s.save_version)


def _safe_float(val: float, default: float = 0.0) -> float:
    if math.isnan(val) or math.isinf(val) or abs(val) > 10.0:
        return default
    return val


def parse_sa2b_chao_block(c: bytes, origin: str, endian: str = ">") -> CanonicalChao | None:
    """Parse one 0x800-byte SA2B/SADX/GBA-TCG Chao struct.

    Use endian=">" (default) for GameCube/GBA big-endian saves and endian="<"
    for PC Steam little-endian saves.

    Offsets verified against src/v2/tcg_core.h and real SA2B/SADX/GBA saves:
      +0x12..+0x18: 7-byte SA2 name (EU charset)
      +0x1A: egg_color (TCG_SAV_OFF_CHAO_EGG_CLR - 0x58 = 0x72 - 0x58)
      +0x1B: mood (0..200)
      +0x1C: belly (0..200)
      +0x20..+0x24: stat EXP bars (0..99)
      +0x28..+0x2C: active stat grades (0..5)
      +0x30..+0x34: stat levels (0..99)
      +0x38..+0x41: big-endian u16 stat points (0..9999)
      +0x80: chao_type (0x00=empty, 0x01=egg, 0x02=child, ...)
      +0x81: garden
      +0x82..+0x83: happiness (s16)
      +0x86..+0x8F: clock, age, lifespan1, lifespan2, reincarnations (5x u16)
      +0xA8/+0xAC/+0xB0/+0xC0: run_power, swim_fly, alignment, magnitude (f32)
      +0xD8..+0xDB: active color, monotone, jewel, shiny
      +0x494..+0x49D: AL_GENE stat grade allele pairs (Swim, Fly, Run, Power, Stamina)
    """
    if len(c) < 0x800:
        raise ValueError(f"Expected 0x800-byte SA2B/GBA Chao block, got {len(c)}.")

    raw_name = c[0x12:0x19]
    name = decode_sa2_name(raw_name)
    chao_type = c[0x80]
    has_chao = bool(name) or chao_type != 0x00
    if not has_chao:
        return None

    egg_color_raw = c[0x1A]
    mood_raw = c[0x1B]
    belly_raw = c[0x1C]
    swim_exp, fly_exp, run_exp, power_exp, stamina_exp = struct.unpack_from("<5B", c, 0x20)
    g0, g1, g2, g3, g4 = struct.unpack_from("<5B", c, 0x28)
    swim_lvl, fly_lvl, run_lvl, power_lvl, stamina_lvl = struct.unpack_from("<5B", c, 0x30)
    swim_pts, fly_pts, run_pts, power_pts, stamina_pts = struct.unpack_from(f"{endian}5H", c, 0x38)

    garden = c[0x81]
    happiness = struct.unpack_from(f"{endian}h", c, 0x82)[0]
    clock, age, lifespan1, lifespan2, reincarnations = struct.unpack_from(f"{endian}5H", c, 0x86)

    run_power = _safe_float(struct.unpack_from(f"{endian}f", c, 0xA8)[0], 0.0)
    swim_fly = _safe_float(struct.unpack_from(f"{endian}f", c, 0xAC)[0], 0.0)
    alignment = _safe_float(struct.unpack_from(f"{endian}f", c, 0xB0)[0], 0.0)
    magnitude = _safe_float(struct.unpack_from(f"{endian}f", c, 0xC0)[0], 0.0)

    # Active grades (+0x28..+0x2C), with AL_GENE (+0x494..+0x49D) fallback
    gene = c[0x494:0x4D0]
    if any((g0, g1, g2, g3, g4)):
        swim_grade, fly_grade, run_grade, power_grade, stamina_grade = (
            min(5, g0), min(5, g1), min(5, g2), min(5, g3), min(5, g4)
        )
    else:
        swim_grade = min(5, gene[0x00]) if len(gene) > 0x09 else 0
        fly_grade = min(5, gene[0x02]) if len(gene) > 0x09 else 0
        run_grade = min(5, gene[0x04]) if len(gene) > 0x09 else 0
        power_grade = min(5, gene[0x06]) if len(gene) > 0x09 else 0
        stamina_grade = min(5, gene[0x08]) if len(gene) > 0x09 else 0

    # Active appearance at +0xD8..+0xDB (verified against real SA2B 2440/24820 GCI saves)
    color = c[0xD8]
    monotone = c[0xD9]
    jewel = c[0xDA]
    shiny = c[0xDB]

    effective_type = chao_type if chao_type != 0x00 else 0x02
    is_egg = effective_type == CHAO_TYPE_EGG
    egg_color = egg_color_raw if egg_color_raw else color
    if is_egg:
        color = color or egg_color
        egg_color = egg_color or color

    return CanonicalChao(
        name="" if is_egg else (name or "CHAO"),
        chao_type=effective_type,
        garden=garden if garden != 0 else 1,
        happiness=0 if is_egg else max(-100, min(100, happiness)),
        belly=100 if is_egg else min(100, belly_raw // 2),
        mood=100 if is_egg else min(100, mood_raw // 2),
        swim_level=0 if is_egg else min(99, swim_lvl),
        fly_level=0 if is_egg else min(99, fly_lvl),
        run_level=0 if is_egg else min(99, run_lvl),
        power_level=0 if is_egg else min(99, power_lvl),
        stamina_level=0 if is_egg else min(99, stamina_lvl),
        swim_exp=0 if is_egg else min(99, swim_exp),
        fly_exp=0 if is_egg else min(99, fly_exp),
        run_exp=0 if is_egg else min(99, run_exp),
        power_exp=0 if is_egg else min(99, power_exp),
        stamina_exp=0 if is_egg else min(99, stamina_exp),
        swim_points=0 if is_egg else min(9999, swim_pts),
        fly_points=0 if is_egg else min(9999, fly_pts),
        run_points=0 if is_egg else min(9999, run_pts),
        power_points=0 if is_egg else min(9999, power_pts),
        stamina_points=0 if is_egg else min(9999, stamina_pts),
        swim_grade=swim_grade,
        fly_grade=fly_grade,
        run_grade=run_grade,
        power_grade=power_grade,
        stamina_grade=stamina_grade,
        alignment=0.0 if is_egg else max(-1.0, min(1.0, alignment)),
        run_power=0.0 if is_egg else max(-1.0, min(1.0, run_power)),
        swim_fly=0.0 if is_egg else max(-1.0, min(1.0, swim_fly)),
        magnitude=0.0 if is_egg else max(0.0, min(1.2, magnitude)),
        age=0 if is_egg else age,
        clock=0 if is_egg else clock,
        lifespan1=lifespan1 if lifespan1 else 3500,
        lifespan2=lifespan2 if lifespan2 else (lifespan1 or 3500),
        reincarnations=0 if is_egg else reincarnations,
        color=color,
        monotone=monotone,
        jewel=jewel,
        shiny=shiny,
        egg_color=egg_color,
        origin=origin,
        extra={} if is_egg else {"raw_name_bytes": capture_raw_name_bytes(raw_name, 7)},
    )


def patch_sa2b_chao_block(donor_block: bytes, chao: CanonicalChao, endian: str = ">") -> bytes:
    """Patch a CanonicalChao (or unhatched Egg) into a 0x800-byte SA2B/SADX/GBA-TCG block."""
    was_empty = (len(donor_block) < 0x800) or (donor_block[0x80] == 0x00)
    buf = bytearray(donor_block[:0x800]) if len(donor_block) >= 0x800 else bytearray(0x800)

    if chao.is_egg:
        buf[0x12:0x19] = b"\x00" * 7
        egg_col = (chao.egg_color or chao.color) & 0xFF
        buf[0x1A] = egg_col
        buf[0x1B] = 100
        buf[0x1C] = 100
        buf[0x20:0x25] = b"\x00" * 5
        buf[0x30:0x35] = b"\x00" * 5
        buf[0x38:0x42] = b"\x00" * 10
        buf[0x80] = CHAO_TYPE_EGG
        buf[0x81] = (chao.garden if chao.garden else 1) & 0xFF
        struct.pack_into(f"{endian}h", buf, 0x82, 0)
        buf[0x84] = 0xFF
        struct.pack_into(f"{endian}5H", buf, 0x86, 0, 0, 3500, 3500, 0)
        struct.pack_into(f"{endian}f", buf, 0xA8, 0.0)
        struct.pack_into(f"{endian}f", buf, 0xAC, 0.0)
        struct.pack_into(f"{endian}f", buf, 0xB0, 0.0)
        struct.pack_into(f"{endian}f", buf, 0xC0, 0.0)
        buf[0xD8] = egg_col
        buf[0xD9] = chao.monotone & 0xFF
        buf[0xDA] = chao.jewel & 0xFF
        buf[0xDB] = chao.shiny & 0xFF
        buf[0x438] = 0x01
        if was_empty:
            buf[0x11C:0x124] = b"\xFF" * 8
        grades = (
            max(0, min(5, int(chao.swim_grade))),
            max(0, min(5, int(chao.fly_grade))),
            max(0, min(5, int(chao.run_grade))),
            max(0, min(5, int(chao.power_grade))),
            max(0, min(5, int(chao.stamina_grade))),
        )
        struct.pack_into("<5B", buf, 0x28, *grades)
        gbase = 0x494
        for i, gv in enumerate(grades):
            buf[gbase + i * 2] = gv
            buf[gbase + i * 2 + 1] = gv
        return bytes(buf)

    raw_fb = chao.extra.get("raw_name_bytes")
    fb_bytes = bytes(raw_fb) if isinstance(raw_fb, (list, bytes, bytearray)) else None
    buf[0x12:0x19] = encode_sa2_name(chao.name, 7, raw_fallback=fb_bytes)
    buf[0x1A] = (chao.egg_color or chao.color) & 0xFF
    buf[0x1B] = max(0, min(200, int(chao.mood) * 2))
    buf[0x1C] = max(0, min(200, int(chao.belly) * 2))

    # +0x20..+0x24: Stat EXP bars (0..99)
    struct.pack_into(
        "<5B",
        buf,
        0x20,
        max(0, min(99, chao.swim_exp)),
        max(0, min(99, chao.fly_exp)),
        max(0, min(99, chao.run_exp)),
        max(0, min(99, chao.power_exp)),
        max(0, min(99, chao.stamina_exp)),
    )
    # +0x28..+0x2C: Active Stat Grades (0..5)
    grades = (
        max(0, min(5, int(chao.swim_grade))),
        max(0, min(5, int(chao.fly_grade))),
        max(0, min(5, int(chao.run_grade))),
        max(0, min(5, int(chao.power_grade))),
        max(0, min(5, int(chao.stamina_grade))),
    )
    struct.pack_into("<5B", buf, 0x28, *grades)
    # +0x30..+0x34: Real Stat Levels (0..99)
    struct.pack_into(
        "<5B",
        buf,
        0x30,
        max(0, min(99, chao.swim_level)),
        max(0, min(99, chao.fly_level)),
        max(0, min(99, chao.run_level)),
        max(0, min(99, chao.power_level)),
        max(0, min(99, chao.stamina_level)),
    )
    # +0x38..+0x41: 16-bit Big-Endian Stat Points (0..9999)
    pts = (
        max(0, min(9999, chao.swim_points if chao.swim_points else chao.swim_level * 100 + chao.swim_exp)),
        max(0, min(9999, chao.fly_points if chao.fly_points else chao.fly_level * 100 + chao.fly_exp)),
        max(0, min(9999, chao.run_points if chao.run_points else chao.run_level * 100 + chao.run_exp)),
        max(0, min(9999, chao.power_points if chao.power_points else chao.power_level * 100 + chao.power_exp)),
        max(0, min(9999, chao.stamina_points if chao.stamina_points else chao.stamina_level * 100 + chao.stamina_exp)),
    )
    struct.pack_into(f"{endian}5H", buf, 0x38, *pts)

    buf[0x80] = (chao.chao_type if chao.chao_type else 0x02) & 0xFF
    buf[0x81] = (chao.garden if chao.garden else 1) & 0xFF
    struct.pack_into(f"{endian}h", buf, 0x82, max(-100, min(100, chao.happiness)))
    buf[0x84] = 0xFF
    l1 = chao.lifespan1 if chao.lifespan1 > 0 else 3500
    l2 = chao.lifespan2 if chao.lifespan2 > 0 else l1
    age_val = max(0, min(65535, int(chao.age)))
    clk_val = max(age_val, min(65535, int(chao.clock)))
    reinc_val = max(0, min(65535, int(chao.reincarnations)))
    struct.pack_into(f"{endian}5H", buf, 0x86, clk_val, age_val, l1 & 0xFFFF, l2 & 0xFFFF, reinc_val)

    struct.pack_into(f"{endian}f", buf, 0xA8, float(chao.run_power))
    struct.pack_into(f"{endian}f", buf, 0xAC, float(chao.swim_fly))
    struct.pack_into(f"{endian}f", buf, 0xB0, float(chao.alignment))
    struct.pack_into(f"{endian}f", buf, 0xC0, float(chao.magnitude))

    # Active appearance (+0xD8..+0xDB), verified against real SA2B saves
    buf[0xD8] = chao.color & 0xFF
    buf[0xD9] = chao.monotone & 0xFF
    buf[0xDA] = chao.jewel & 0xFF
    buf[0xDB] = chao.shiny & 0xFF
    buf[0x438] = 0x01
    if was_empty:
        buf[0x11C:0x124] = b"\xFF" * 8

    # Sync verified AL_GENE stat grade allele pairs (+0x494..+0x49D).
    # Do not overwrite +0x4A4..+0x4AB: real SA2B saves confirm those bytes
    # are not active color/monotone/jewel/shiny.
    gbase = 0x494
    for i, gv in enumerate(grades):
        buf[gbase + i * 2] = gv
        buf[gbase + i * 2 + 1] = gv
    return bytes(buf)


def _gba_egg_id_to_canonical(egg_id: int, origin: str) -> CanonicalChao | None:
    egg_id = int(egg_id) & 0xFF
    if egg_id == 0xFF:
        return None
    if egg_id in (0x00, 0x01):
        color, shiny = 0, 0
    elif 0x02 <= egg_id <= 0x0E:
        color, shiny = egg_id - 1, 0
    elif egg_id == 0x0F:
        color, shiny = 0, 1
    else:
        color, shiny = 0, 0
    return CanonicalChao(
        name="",
        chao_type=CHAO_TYPE_EGG,
        garden=1,
        happiness=0,
        belly=100,
        mood=100,
        lifespan1=2000,
        lifespan2=2000,
        color=color,
        egg_color=color,
        shiny=shiny,
        origin=origin,
        extra={"gba_egg_id": egg_id},
    )


def _canonical_to_gba_egg_id(egg: CanonicalChao) -> int:
    raw_id = egg.extra.get("gba_egg_id")
    if isinstance(raw_id, int) and 0x00 <= raw_id <= 0x0F:
        return raw_id
    if egg.shiny:
        return 0x0F
    col = int(egg.egg_color or egg.color)
    if 1 <= col <= 13:
        return col + 1
    return 0x00


def parse_gba_egg(sector: GbaTcgSector) -> CanonicalChao | None:
    """Parse a coexisting unhatched Egg from sector[0x059] of a GBA TCG sector."""
    return _gba_egg_id_to_canonical(sector.raw_sector[TCG_OFF_EGG_STATE], origin=sector.game_label)


def parse_gba_tcg_sector(sector: GbaTcgSector) -> tuple[CanonicalChao | None, dict[str, int]]:
    """Parse a validated 0x858-byte GBA TCG sector into (CanonicalChao | None, metadata).

    Per retail GBA Tiny Chao Garden saves (e.g. sonic-advance-2.2529.sps),
    sector[0x058] == 0xFF ALWAYS means the active Chao slot is empty even when
    stale name/stat bytes remain at 0x06A..0x0D8.
    """
    sec = sector.raw_sector
    meta = {
        "magic": sector.magic,
        "save_version": sector.save_version,
        "rings": sector.rings,
        "sector_index": sector.sector_index,
        "file_offset": sector.file_offset,
        "is_snapshot": int(sector.is_snapshot),
        "egg_present": int(sec[TCG_OFF_EGG_STATE] != 0xFF),
        "egg_id": int(sec[TCG_OFF_EGG_STATE]),
    }
    if sec[TCG_OFF_CHAO_STATE] == 0xFF:
        return None, meta
    chao = parse_sa2b_chao_block(sec[TCG_OFF_CHAO_STATE:0x858], origin=sector.game_label)
    return chao, meta


def read_gba_egg(path: Path) -> tuple[CanonicalChao | None, dict[str, int]]:
    """Read a coexisting unhatched Egg and metadata from a GBA .sav/.srm/.sps/.xps file."""
    sector = find_active_tcg_sector(path)
    _, meta = parse_gba_tcg_sector(sector)
    return parse_gba_egg(sector), meta


def read_gba_chao(path: Path) -> tuple[CanonicalChao | None, dict[str, int]]:
    """Read the active Chao and metadata from a GBA .sav, .srm, .sps, or .xps file."""
    sector = find_active_tcg_sector(path)
    return parse_gba_tcg_sector(sector)


def _write_next_tcg_sector(sav_bytes: bytes, active: GbaTcgSector, new_sector_body: bytearray) -> bytes:
    """Commit an updated 0x858-byte TCG sector into the next rotating flash sector."""
    if active.is_snapshot or active.sector_index < 0:
        raise ValueError(
            "Cannot write directly to a .sps/.xps GameShark snapshot. Use a raw 64 KiB .sav or .srm file."
        )
    if len(sav_bytes) < GBA_SAVE_SIZE:
        raise ValueError(f"Expected at least {GBA_SAVE_SIZE} bytes for GBA Flash save, got {len(sav_bytes)}.")

    next_ver = (active.save_version + 1) & 0xFFFFFFFF
    struct.pack_into("<HI", new_sector_body, 0x002, active.magic, next_ver)
    chk = crc16_x25(new_sector_body[0x002:TCG_STRUCT_SIZE])
    struct.pack_into("<H", new_sector_body, 0x000, chk)

    next_slot = (active.sector_index + 1) % TCG_SECTOR_COUNT
    dst_off = (TCG_FIRST_SECTOR + next_slot) * TCG_SECTOR_SIZE

    out = bytearray(sav_bytes)
    out[dst_off : dst_off + TCG_STRUCT_SIZE] = new_sector_body
    return bytes(out)


def patch_gba_chao(
    donor_sav_bytes: bytes,
    chao: CanonicalChao,
    rings_override: int | None = None,
) -> bytes:
    """Inject a CanonicalChao into a donor 64 KiB GBA .sav/.srm file."""
    sectors = _find_valid_sectors(donor_sav_bytes, is_snapshot=False)
    if not sectors:
        raise ValueError("Donor GBA .sav/.srm has no initialized Tiny Chao Garden sector.")
    active = max(sectors, key=lambda s: s.save_version)

    sec = bytearray(active.raw_sector)
    if rings_override is not None:
        rings = max(0, min(99999, int(rings_override)))
        struct.pack_into("<I", sec, 0x00C, rings)
        struct.pack_into(">I", sec, 0x064, rings)

    # Patch the 0x800-byte big-endian Chao block at sec[0x58:0x858]
    sec[TCG_OFF_CHAO_STATE:0x858] = patch_sa2b_chao_block(bytes(sec[TCG_OFF_CHAO_STATE:0x858]), chao)
    sec[TCG_OFF_CHAO_STATE] = 0x00

    return _write_next_tcg_sector(donor_sav_bytes, active, sec)


def patch_gba_egg(
    donor_sav_bytes: bytes,
    egg: CanonicalChao,
    rings_override: int | None = None,
) -> bytes:
    """Place an unhatched Egg at sector[0x059] without modifying active Chao sector[0x058]."""
    sectors = _find_valid_sectors(donor_sav_bytes, is_snapshot=False)
    if not sectors:
        raise ValueError("Donor GBA .sav/.srm has no initialized Tiny Chao Garden sector.")
    active = max(sectors, key=lambda s: s.save_version)

    sec = bytearray(active.raw_sector)
    if rings_override is not None:
        rings = max(0, min(99999, int(rings_override)))
        struct.pack_into("<I", sec, 0x00C, rings)
        struct.pack_into(">I", sec, 0x064, rings)

    sec[TCG_OFF_EGG_STATE] = _canonical_to_gba_egg_id(egg)
    if sec[TCG_OFF_EGG_X] == 0 and sec[TCG_OFF_EGG_Y] == 0:
        sec[TCG_OFF_EGG_X] = TCG_DEFAULT_EGG_X
        sec[TCG_OFF_EGG_Y] = TCG_DEFAULT_EGG_Y

    return _write_next_tcg_sector(donor_sav_bytes, active, sec)


def clear_gba_egg(sav_bytes: bytes) -> bytes:
    """Clear ONLY the unhatched Egg slot (sector[0x059] = 0xFF), preserving active Chao."""
    sectors = _find_valid_sectors(sav_bytes, is_snapshot=False)
    if not sectors:
        raise ValueError("Source GBA .sav/.srm has no initialized Tiny Chao Garden sector.")
    active = max(sectors, key=lambda s: s.save_version)

    sec = bytearray(active.raw_sector)
    sec[TCG_OFF_EGG_STATE] = 0xFF
    return _write_next_tcg_sector(sav_bytes, active, sec)


def clear_gba_chao(sav_bytes: bytes) -> bytes:
    """Clear the active Chao slot (sector[0x058] = 0xFF), preserving any coexisting Egg."""
    sectors = _find_valid_sectors(sav_bytes, is_snapshot=False)
    if not sectors:
        raise ValueError("Source GBA .sav/.srm has no initialized Tiny Chao Garden sector.")
    active = max(sectors, key=lambda s: s.save_version)

    sec = bytearray(active.raw_sector)
    sec[TCG_OFF_CHAO_STATE] = 0xFF
    # Preserve TCG metadata, egg byte (0x59), and ring counters (0x00..0x69)
    for off in range(0x6A, TCG_STRUCT_SIZE):
        sec[off] = 0x00
    return _write_next_tcg_sector(sav_bytes, active, sec)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to `path` via temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text to `path`."""
    atomic_write_bytes(path, text.encode(encoding))


def backup_file(path: Path) -> Path:
    """Create a timestamped .bak copy next to `path` if it exists (never clobbers older backups)."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = path.with_name(f"{path.name}.{stamp}.bak")
    counter = 1
    while bak.exists():
        bak = path.with_name(f"{path.name}.{stamp}_{counter}.bak")
        counter += 1
    if path.exists():
        shutil.copy2(path, bak)
    return bak
