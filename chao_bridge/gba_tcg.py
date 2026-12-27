"""GBA Tiny Chao Garden (.sav / .srm / .sps / .xps) reader and donor patcher.

Verified directly against:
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
from .model import CanonicalChao, decode_sa2_name, encode_sa2_name

GBA_SAVE_SIZE = 0x10000  # 64 KiB
TCG_FIRST_SECTOR = 10
TCG_SECTOR_COUNT = 6
TCG_SECTOR_SIZE = 0x1000
TCG_STRUCT_SIZE = 0x858
TCG_CRC_PAYLOAD_LEN = TCG_STRUCT_SIZE - 2  # 0x856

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


def parse_sa2b_chao_block(c: bytes, origin: str) -> CanonicalChao | None:
    """Parse one 0x800-byte big-endian SA2B/SADX/GBA-TCG Chao struct."""
    if len(c) < 0x800:
        raise ValueError(f"Expected 0x800-byte SA2B/GBA Chao block, got {len(c)}.")

    name = decode_sa2_name(c[0x12:0x19])
    chao_type = c[0x80]
    has_chao = bool(name) or chao_type != 0x00
    if not has_chao:
        return None

    mood_raw = c[0x1B]
    belly_raw = c[0x1C]
    swim_exp, fly_exp, run_exp, power_exp, stamina_exp = struct.unpack_from("<5B", c, 0x20)
    g0, g1, g2, g3, g4 = struct.unpack_from("<5B", c, 0x28)
    swim_lvl, fly_lvl, run_lvl, power_lvl, stamina_lvl = struct.unpack_from("<5B", c, 0x30)
    swim_pts, fly_pts, run_pts, power_pts, stamina_pts = struct.unpack_from(">5H", c, 0x38)

    garden = c[0x81]
    happiness = struct.unpack_from(">h", c, 0x82)[0]
    lifespan1, lifespan2 = struct.unpack_from(">HH", c, 0x8A)

    run_power = _safe_float(struct.unpack_from(">f", c, 0xA8)[0], 0.0)
    swim_fly = _safe_float(struct.unpack_from(">f", c, 0xAC)[0], 0.0)
    alignment = _safe_float(struct.unpack_from(">f", c, 0xB0)[0], 0.0)
    magnitude = _safe_float(struct.unpack_from(">f", c, 0xC0)[0], 0.0)

    # Active appearance at +0xD8..+0xDB, with AL_GENE (+0x494) fallback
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

    color = c[0xD8]
    monotone = c[0xD9]
    jewel = c[0xDA]
    shiny = c[0xDB]
    if not any((color, monotone, jewel, shiny)) and len(gene) > 0x16:
        color = gene[0x10]
        monotone = gene[0x12]
        jewel = gene[0x14]
        shiny = gene[0x16]

    effective_type = chao_type if chao_type != 0x00 else 0x02

    return CanonicalChao(
        name=name or "CHAO",
        chao_type=effective_type,
        garden=garden if garden != 0 else 1,
        happiness=max(-100, min(100, happiness)),
        belly=min(100, belly_raw // 2),
        mood=min(100, mood_raw // 2),
        swim_level=min(99, swim_lvl),
        fly_level=min(99, fly_lvl),
        run_level=min(99, run_lvl),
        power_level=min(99, power_lvl),
        stamina_level=min(99, stamina_lvl),
        swim_exp=min(99, swim_exp),
        fly_exp=min(99, fly_exp),
        run_exp=min(99, run_exp),
        power_exp=min(99, power_exp),
        stamina_exp=min(99, stamina_exp),
        swim_points=min(9999, swim_pts),
        fly_points=min(9999, fly_pts),
        run_points=min(9999, run_pts),
        power_points=min(9999, power_pts),
        stamina_points=min(9999, stamina_pts),
        swim_grade=swim_grade,
        fly_grade=fly_grade,
        run_grade=run_grade,
        power_grade=power_grade,
        stamina_grade=stamina_grade,
        alignment=max(-1.0, min(1.0, alignment)),
        run_power=max(-1.0, min(1.0, run_power)),
        swim_fly=max(-1.0, min(1.0, swim_fly)),
        magnitude=max(0.0, min(1.2, magnitude)),
        lifespan1=lifespan1 or 2000,
        lifespan2=lifespan2 or 2000,
        color=color,
        monotone=monotone,
        jewel=jewel,
        shiny=shiny,
        origin=origin,
    )


def patch_sa2b_chao_block(donor_block: bytes, chao: CanonicalChao) -> bytes:
    """Patch a CanonicalChao into a 0x800-byte big-endian SA2B/SADX/GBA-TCG Chao struct."""
    buf = bytearray(donor_block[:0x800]) if len(donor_block) >= 0x800 else bytearray(0x800)

    buf[0x12:0x19] = encode_sa2_name(chao.name, 7)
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
    struct.pack_into(">5H", buf, 0x38, *pts)

    buf[0x80] = (chao.chao_type if chao.chao_type else 0x02) & 0xFF
    buf[0x81] = (chao.garden if chao.garden else 1) & 0xFF
    struct.pack_into(">h", buf, 0x82, max(-100, min(100, chao.happiness)))
    buf[0x84] = 0xFF
    struct.pack_into(">HH", buf, 0x8A, chao.lifespan1 & 0xFFFF, chao.lifespan2 & 0xFFFF)

    struct.pack_into(">f", buf, 0xA8, float(chao.run_power))
    struct.pack_into(">f", buf, 0xAC, float(chao.swim_fly))
    struct.pack_into(">f", buf, 0xB0, float(chao.alignment))
    struct.pack_into(">f", buf, 0xC0, float(chao.magnitude))

    # Active appearance (+0xD8..+0xDB)
    buf[0xD8] = chao.color & 0xFF
    buf[0xD9] = chao.monotone & 0xFF
    buf[0xDA] = chao.jewel & 0xFF
    buf[0xDB] = chao.shiny & 0xFF

    # Sync AL_GENE traits (+0x494)
    gbase = 0x494
    for i, gv in enumerate(grades):
        buf[gbase + i * 2] = gv
        buf[gbase + i * 2 + 1] = gv
    buf[gbase + 0x10] = buf[gbase + 0x11] = chao.color & 0xFF
    buf[gbase + 0x12] = buf[gbase + 0x13] = chao.monotone & 0xFF
    buf[gbase + 0x14] = buf[gbase + 0x15] = chao.jewel & 0xFF
    buf[gbase + 0x16] = buf[gbase + 0x17] = chao.shiny & 0xFF
    return bytes(buf)


def parse_gba_tcg_sector(sector: GbaTcgSector) -> tuple[CanonicalChao | None, dict[str, int]]:
    """Parse a validated 0x858-byte GBA TCG sector into (CanonicalChao | None, metadata)."""
    sec = sector.raw_sector
    meta = {
        "magic": sector.magic,
        "save_version": sector.save_version,
        "rings": sector.rings,
        "sector_index": sector.sector_index,
        "file_offset": sector.file_offset,
        "is_snapshot": int(sector.is_snapshot),
    }
    chao = parse_sa2b_chao_block(sec[0x58:0x858], origin=sector.game_label)
    return chao, meta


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
    sec[0x58:0x858] = patch_sa2b_chao_block(bytes(sec[0x58:0x858]), chao)

    return _write_next_tcg_sector(donor_sav_bytes, active, sec)


def clear_gba_chao(sav_bytes: bytes) -> bytes:
    """Clear the Chao slot in a 64 KiB GBA .sav/.srm (for authentic Move semantics)."""
    sectors = _find_valid_sectors(sav_bytes, is_snapshot=False)
    if not sectors:
        raise ValueError("Source GBA .sav/.srm has no initialized Tiny Chao Garden sector.")
    active = max(sectors, key=lambda s: s.save_version)

    sec = bytearray(active.raw_sector)
    # Preserve TCG metadata + ring counters (0x00..0x69), clear Chao record (0x6A..0x857)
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
