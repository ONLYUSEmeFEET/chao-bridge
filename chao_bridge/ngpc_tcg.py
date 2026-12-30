"""NGPC Sonic Devanced / Tiny Chao Garden unified 256-byte v2 flash save adapter.

Matches the shared 256-byte 2-bank journal record contract (tcg_api.h / ngpc_save.c):
  - 0x00..0x03: magic[4] = "SNDV"
  - 0x04      : version = 0x02
  - 0x05..0x17: Sonic Devanced main-game progression (19 bytes)
  - 0x18..0x1B: ring_bank (u32 LE, 0..99999)
  - 0x1C..0x1F: chao_magic[4] = "CHAO"
  - 0x20      : chao_flags (bit 0=CHAO_PRESENT, bit 1=EXPORT_PENDING, bit 2=EGG_PRESENT)
  - 0x21..0xA0: ChaoExport128 (128 bytes)
  - 0xA1..0xF7: garden_local (87 bytes)
  - 0xF8..0xFB: save_seq (u32 LE, monotonic sequence)
  - 0xFC..0xFD: crc16 (u16 LE, CRC16-CCITT init=0xFFFF over 0x00..0xFB)
  - 0xFE      : tag (0x4A)
  - 0xFF      : commit (0x00)
"""

from __future__ import annotations

import dataclasses
import struct
from pathlib import Path

from .checksums import crc16_ccitt_ngpc, crc16_x25
from .gba_tcg import MAGIC_SA1, TCG_STRUCT_SIZE, parse_sa2b_chao_block, patch_sa2b_chao_block
from .model import (
    CHAO_TYPE_EGG,
    CanonicalChao,
    capture_raw_name_bytes,
    decode_sa2_name,
    encode_sa2_name,
)

# Standalone v2 2-bank ping-pong flash journal (src/v2/tcg_save_v2.h):
#   0x078000 / 0x07A000 (2 x 8 KiB erase blocks, 3 records/bank, stride 0x900)
#   +0x000..+0x003: 'TCG2'
#   +0x004..+0x005: version (2)
#   +0x006..+0x007: payload size (0x0858)
#   +0x008..+0x00B: save_seq (u32 LE)
#   +0x00C..+0x00D: header+payload CRC-16/X-25 (u16 LE)
#   +0x00E: tag (0x4A)
#   +0x00F: commit (0x00)
#   +0x010..+0x867: verbatim EU 0x858-byte retail save sector (src/v2/tcg_core.h)
#   +0x868..+0x8FF: reserved 0xFF padding (152 B)

NGPC_RECORD_SIZE = 256
NGPC_MAGIC = b"SNDV"
NGPC_CHAO_MAGIC = b"CHAO"
NGPC_VERSION_V2 = 2
NGPC_VERSION_V3 = 3
NGPC_VERSION_V4 = 4
NGPC_SAVE_TAG = 0x4A
NGPC_COMMIT_BYTE = 0x00

# Standalone v2 2-bank ping-pong flash journal (tcg_save_v2.h / tcg_save_v2.c)
TCG2_MAGIC = b"TCG2"
TCG2_VERSION = 2
TCG2_HEADER_SIZE = 16
TCG2_PAYLOAD_SIZE = TCG_STRUCT_SIZE  # 0x0858 (2,136 B verbatim EU sector)
TCG2_RECORD_SIZE = TCG2_HEADER_SIZE + TCG2_PAYLOAD_SIZE  # 0x0868 (2,152 B)
TCG2_STRIDE = 2304  # 9 x 256 B pages (0x0900) in 8 KiB flash erase block
TCG2_SAVE_TAG = 0x4A
TCG2_COMMIT_BYTE = 0x00

# Verbatim EU sector offsets (src/v2/tcg_core.h)
_SEC_EGG_X = 0x1F
_SEC_EGG_Y = 0x20
_SEC_CHAO_STATE = 0x58
_SEC_EGG_STATE = 0x59
_DEFAULT_EGG_X = 0x58
_DEFAULT_EGG_Y = 0x68

FLAG_CHAO_PRESENT = 1 << 0
FLAG_EXPORT_PENDING = 1 << 1
FLAG_EGG_PRESENT = 1 << 2

ORIGIN_MAP_TO_STR = {
    0: "NGPC",
    1: "DC_SA1",
    2: "DC_SA2",
    3: "GBA_TCG",
    4: "GC_TAILS",
}
ORIGIN_MAP_FROM_STR = {v: k for k, v in ORIGIN_MAP_TO_STR.items()}


@dataclasses.dataclass
class NgpcJournalRecord:
    offset: int
    version: int
    save_seq: int
    ring_bank: int
    chao_flags: int
    raw: bytes


def _is_valid_record(rec: bytes) -> bool:
    if len(rec) != NGPC_RECORD_SIZE:
        return False
    if rec[0:4] != NGPC_MAGIC or rec[0xFE] != NGPC_SAVE_TAG or rec[0xFF] != NGPC_COMMIT_BYTE:
        return False
    stored_crc = struct.unpack_from("<H", rec, 0xFC)[0]
    return crc16_ccitt_ngpc(rec[:0xFC]) == stored_crc


def _seq_is_newer(seq: int, best_seq: int) -> bool:
    """Wrap-aware monotonic sequence check matching tcg_save.c / sn_save_v2.c."""
    delta = (seq - best_seq) & 0xFFFFFFFF
    return 0 < delta < 0x80000000


NGF_VERSION = 0x0053


def is_ngf_container(data: bytes) -> bool:
    """Return True if `data` is a valid Beetle NeoPop / Mednafen / Ares NGF delta container."""
    if len(data) < 16:
        return False
    ver, nblk, flen = struct.unpack_from("<HHI", data, 0)
    if ver != NGF_VERSION or nblk == 0 or flen not in (len(data), len(data) - 8):
        return False
    off = 8
    for _ in range(nblk):
        if off + 8 > len(data):
            return False
        _addr, blen = struct.unpack_from("<II", data, off)
        off += 8
        if blen == 0 or off + blen > len(data):
            return False
        off += blen
    return off == len(data)


def parse_ngf_regions(data: bytes) -> list[tuple[int, bytearray]]:
    """Replay NGF delta blocks in file order into sorted, coalesced (base_addr, buf) regions."""
    _ver, nblk, _flen = struct.unpack_from("<HHI", data, 0)
    blocks: list[tuple[int, bytes]] = []
    off = 8
    for _ in range(nblk):
        addr, blen = struct.unpack_from("<II", data, off)
        off += 8
        blocks.append((addr, data[off : off + blen]))
        off += blen

    # Build sorted non-overlapping address spans first.
    spans = sorted((addr, addr + len(payload)) for addr, payload in blocks)
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    regions: list[tuple[int, bytearray]] = [(s, bytearray(b"\xff" * (e - s))) for s, e in merged]
    # Replay blocks in original file order so later writes overwrite earlier bytes at same address.
    for addr, payload in blocks:
        for base, buf in regions:
            if base <= addr < base + len(buf):
                rel = addr - base
                buf[rel : rel + len(payload)] = payload
                break
    return regions


def build_ngf_container(regions: list[tuple[int, bytearray | bytes]]) -> bytes:
    """Serialize sorted (base_addr, buf) regions back into a valid NGF v0x0053 container."""
    ordered = sorted(regions, key=lambda item: item[0])
    total_len = 8 + sum(8 + len(buf) for _addr, buf in ordered)
    out = bytearray()
    out.extend(struct.pack("<HHI", NGF_VERSION, len(ordered), total_len))
    for addr, buf in ordered:
        out.extend(struct.pack("<II", addr, len(buf)))
        out.extend(buf)
    return bytes(out)


def _scan_ngpc_in_buffer(
    buf: bytes,
    base_offset: int,
    best: NgpcJournalRecord | None,
) -> NgpcJournalRecord | None:
    idx = 0
    while True:
        pos = buf.find(NGPC_MAGIC, idx)
        if pos < 0:
            break
        if pos + NGPC_RECORD_SIZE <= len(buf):
            rec = buf[pos : pos + NGPC_RECORD_SIZE]
            if _is_valid_record(rec):
                seq = struct.unpack_from("<I", rec, 0xF8)[0]
                ver = rec[4]
                rings = struct.unpack_from("<I", rec, 0x18)[0] if ver >= 2 else 0
                flags = rec[0x20] if (ver >= 2 and rec[0x1C:0x20] == NGPC_CHAO_MAGIC) else 0
                if best is None or _seq_is_newer(seq, best.save_seq):
                    best = NgpcJournalRecord(
                        offset=base_offset + pos,
                        version=ver,
                        save_seq=seq,
                        ring_bank=rings,
                        chao_flags=flags,
                        raw=rec,
                    )
        idx = pos + 1
    return best


def find_latest_ngpc_record(data: bytes) -> NgpcJournalRecord | None:
    """Scan a linear flash dump or NGF delta container for the newest valid SNDV record."""
    if is_ngf_container(data):
        best: NgpcJournalRecord | None = None
        for base_addr, reg in parse_ngf_regions(data):
            best = _scan_ngpc_in_buffer(bytes(reg), base_addr, best)
        return best
    return _scan_ngpc_in_buffer(data, 0, None)


def is_sonic_devanced_save(data: bytes) -> bool:
    """Return True if raw bytes contain a valid Sonic Devanced SNDV journal record."""
    return b"SNDV" in data and find_latest_ngpc_record(data) is not None


def _egg_id_to_canonical(egg_id: int, origin: str) -> CanonicalChao | None:
    """Convert a 1-byte retail GBA egg ID (sector[0x059]) to a CanonicalChao egg."""
    egg_id = int(egg_id) & 0xFF
    if egg_id == 0xFF:
        return None
    if egg_id in (0x00, 0x01):
        color = 0
        shiny = 0
    elif 0x02 <= egg_id <= 0x0E:
        color = egg_id - 1  # 0x02 -> 1 (Yellow) .. 0x0E -> 13 (Black)
        shiny = 0
    elif egg_id == 0x0F:
        color = 0
        shiny = 1
    else:
        color = 0
        shiny = 0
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


def _canonical_to_egg_id(egg: CanonicalChao) -> int:
    """Convert a CanonicalChao egg to a 1-byte retail GBA egg ID (0x00..0x0F)."""
    raw_id = egg.extra.get("gba_egg_id")
    if isinstance(raw_id, int) and 0x00 <= raw_id <= 0x0F:
        return raw_id
    if egg.shiny:
        return 0x0F
    col = int(egg.egg_color or egg.color)
    if 1 <= col <= 13:
        return col + 1  # 1 (Yellow) -> 0x02 .. 13 (Black) -> 0x0E
    return 0x00


def parse_ngpc_record(record: NgpcJournalRecord) -> CanonicalChao | None:
    """Decode Chao record from a validated v2/v3 or v4 NGPC journal record."""
    rec = record.raw
    if record.version < 2 or rec[0x1C:0x20] != NGPC_CHAO_MAGIC:
        return None
    flags = rec[0x20]
    if not (flags & FLAG_CHAO_PRESENT):
        return None

    c = rec[0x21:0xA1]  # 128-byte chao payload

    if record.version >= NGPC_VERSION_V4:
        raw_name = c[0x00:0x07]
        name = decode_sa2_name(raw_name) or "CHAO"
        mood_raw = c[0x07]
        belly_raw = c[0x08]
        swim_e, fly_e, run_e, power_e, stamina_e = struct.unpack_from("<5B", c, 0x09)
        g0, g1, g2, g3, g4 = struct.unpack_from("<5B", c, 0x0E)
        swim_l, fly_l, run_l, power_l, stamina_l = struct.unpack_from("<5B", c, 0x13)
        swim_p, fly_p, run_p, power_p, stamina_p = struct.unpack_from(">5H", c, 0x18)
        chao_type = c[0x26]
        garden = c[0x27]
        happiness = struct.unpack_from(">h", c, 0x28)[0]
        lifespan1, lifespan2 = struct.unpack_from(">HH", c, 0x2A)
        run_power = struct.unpack_from(">f", c, 0x2E)[0]
        swim_fly = struct.unpack_from(">f", c, 0x32)[0]
        alignment = struct.unpack_from(">f", c, 0x36)[0]
        magnitude = struct.unpack_from(">f", c, 0x3A)[0]
        color = c[0x3E]
        monotone = c[0x3F]
        jewel = c[0x40]
        shiny = c[0x41]
        origin_tag = ORIGIN_MAP_TO_STR.get(c[0x42], "NGPC")

        return CanonicalChao(
            name=name,
            chao_type=chao_type if chao_type else 0x02,
            garden=garden if garden else 1,
            happiness=max(-100, min(100, happiness)),
            belly=min(100, belly_raw // 2),
            mood=min(100, mood_raw // 2),
            swim_level=min(99, swim_l),
            fly_level=min(99, fly_l),
            run_level=min(99, run_l),
            power_level=min(99, power_l),
            stamina_level=min(99, stamina_l),
            swim_exp=min(99, swim_e),
            fly_exp=min(99, fly_e),
            run_exp=min(99, run_e),
            power_exp=min(99, power_e),
            stamina_exp=min(99, stamina_e),
            swim_points=min(9999, swim_p),
            fly_points=min(9999, fly_p),
            run_points=min(9999, run_p),
            power_points=min(9999, power_p),
            stamina_points=min(9999, stamina_p),
            swim_grade=min(5, g0),
            fly_grade=min(5, g1),
            run_grade=min(5, g2),
            power_grade=min(5, g3),
            stamina_grade=min(5, g4),
            alignment=max(-1.0, min(1.0, alignment)),
            run_power=max(-1.0, min(1.0, run_power)),
            swim_fly=max(-1.0, min(1.0, swim_fly)),
            magnitude=max(0.0, min(1.2, magnitude)),
            lifespan1=lifespan1 or 3500,
            lifespan2=lifespan2 or 3500,
            color=color,
            monotone=monotone,
            jewel=jewel,
            shiny=shiny,
            origin=origin_tag,
            extra={"raw_name_bytes": capture_raw_name_bytes(raw_name, 7)},
        )

    # Legacy SNDV v2/v3 ChaoExport128 layout
    name = c[0:7].decode("ascii", errors="ignore").rstrip("\x00 ") or "CHAO"
    chao_type = c[7]
    color = c[8]
    origin_tag = ORIGIN_MAP_TO_STR.get(c[9], "NGPC")
    align_i8 = struct.unpack_from("<b", c, 10)[0]
    happiness = c[11]
    belly = c[12]
    swim_l, fly_l, run_l, power_l, stamina_l = struct.unpack_from("<5B", c, 13)
    swim_e, fly_e, run_e, power_e, stamina_e = struct.unpack_from("<5B", c, 18)
    g0, g1, g2, g3, g4 = struct.unpack_from("<5B", c, 23)
    shiny = c[28]
    monotone = c[29]
    jewel = c[30]

    return CanonicalChao(
        name=name,
        chao_type=chao_type if chao_type else 0x02,
        garden=1,
        happiness=max(-100, min(100, int(happiness) - 100)),
        belly=min(100, belly),
        swim_level=min(99, swim_l),
        fly_level=min(99, fly_l),
        run_level=min(99, run_l),
        power_level=min(99, power_l),
        stamina_level=min(99, stamina_l),
        swim_exp=min(99, swim_e),
        fly_exp=min(99, fly_e),
        run_exp=min(99, run_e),
        power_exp=min(99, power_e),
        stamina_exp=min(99, stamina_e),
        swim_points=min(9999, swim_l * 100 + swim_e),
        fly_points=min(9999, fly_l * 100 + fly_e),
        run_points=min(9999, run_l * 100 + run_e),
        power_points=min(9999, power_l * 100 + power_e),
        stamina_points=min(9999, stamina_l * 100 + stamina_e),
        swim_grade=min(5, g0),
        fly_grade=min(5, g1),
        run_grade=min(5, g2),
        power_grade=min(5, g3),
        stamina_grade=min(5, g4),
        alignment=max(-1.0, min(1.0, align_i8 / 100.0)),
        color=color,
        shiny=shiny,
        monotone=monotone,
        jewel=jewel,
        origin=origin_tag,
    )


def parse_ngpc_egg(record: NgpcJournalRecord) -> CanonicalChao | None:
    """Decode a coexisting unhatched Egg from an SNDV v2/v3 or v4 journal record."""
    rec = record.raw
    if record.version < 2 or rec[0x1C:0x20] != NGPC_CHAO_MAGIC:
        return None
    if not (rec[0x20] & FLAG_EGG_PRESENT):
        return None
    egg_off = (0xA1 + 0x0C) if record.version >= NGPC_VERSION_V4 else (0xA1 + 0x05)
    egg_id = rec[egg_off]
    if egg_id == 0xFF:
        egg_id = 0x00
    return _egg_id_to_canonical(egg_id, origin="NGPC")


def gba_sector_to_sndv_v4(
    sector: bytes,
    base_record: NgpcJournalRecord | None = None,
    origin: str | None = None,
) -> bytes:
    """Convert a 0x858-byte GBA TCG sector into a byte-exact 256-byte SNDV v4 record."""
    if len(sector) < 0x858:
        raise ValueError(f"Expected 0x858-byte GBA sector, got {len(sector)}")

    buf = bytearray(base_record.raw) if base_record is not None else bytearray(NGPC_RECORD_SIZE)
    buf[0:4] = NGPC_MAGIC
    buf[4] = NGPC_VERSION_V4
    wallet = struct.unpack_from("<I", sector, 0x00C)[0]
    struct.pack_into("<I", buf, 0x18, min(99999, wallet))
    buf[0x1C:0x20] = NGPC_CHAO_MAGIC

    flags = 0
    if sector[0x058] == 0x00:
        flags |= FLAG_CHAO_PRESENT
    if sector[0x059] != 0xFF:
        flags |= FLAG_EGG_PRESENT
    buf[0x20] = flags

    c_src = sector[0x058:0x858]
    c_dst = bytearray(128)
    c_dst[0x00:0x07] = c_src[0x12:0x19]
    c_dst[0x07] = c_src[0x1B]
    c_dst[0x08] = c_src[0x1C]
    c_dst[0x09:0x0E] = c_src[0x20:0x25]
    c_dst[0x0E:0x13] = c_src[0x28:0x2D]
    c_dst[0x13:0x18] = c_src[0x30:0x35]
    c_dst[0x18:0x22] = c_src[0x38:0x42]
    c_dst[0x22:0x26] = c_src[0x78:0x7C]  # age_frames (+0xD0)
    c_dst[0x26] = c_src[0x80]
    c_dst[0x27] = c_src[0x81]
    c_dst[0x28:0x2A] = c_src[0x82:0x84]
    c_dst[0x2A:0x2E] = c_src[0x8A:0x8E]
    c_dst[0x2E:0x32] = c_src[0xA8:0xAC]
    c_dst[0x32:0x36] = c_src[0xAC:0xB0]
    c_dst[0x36:0x3A] = c_src[0xB0:0xB4]
    c_dst[0x3A:0x3E] = c_src[0xC0:0xC4]
    c_dst[0x3E:0x42] = c_src[0xD8:0xDC]
    orig_code = ORIGIN_MAP_FROM_STR["GBA_TCG"]
    if origin:
        for key, code in ORIGIN_MAP_FROM_STR.items():
            if origin.startswith(key):
                orig_code = code
                break
    c_dst[0x42] = orig_code
    buf[0x21:0xA1] = c_dst

    g_dst = bytearray(87)
    g_dst[0x00:0x04] = sector[0x008:0x00C]  # score_hwm
    g_dst[0x04:0x08] = sector[0x018:0x01C]  # rng_state
    g_dst[0x08] = sector[0x01D]
    g_dst[0x09] = sector[0x01E]
    g_dst[0x0A] = sector[0x01F]
    g_dst[0x0B] = sector[0x020]
    g_dst[0x0C] = sector[0x059]
    g_dst[0x0D] = sector[0x05A]
    g_dst[0x0E:0x14] = sector[0x030:0x036]
    g_dst[0x14:0x34] = sector[0x036:0x056]
    g_dst[0x34:0x3A] = sector[0x05E:0x064]
    g_dst[0x3A:0x40] = sector[0x002:0x008]  # magic + save_version
    buf[0xA1:0xF8] = g_dst

    next_seq = ((base_record.save_seq if base_record else 0) + 1) & 0xFFFFFFFF
    struct.pack_into("<I", buf, 0xF8, next_seq)
    crc = crc16_ccitt_ngpc(buf[:0xFC])
    struct.pack_into("<H", buf, 0xFC, crc)
    buf[0xFE] = NGPC_SAVE_TAG
    buf[0xFF] = NGPC_COMMIT_BYTE
    return bytes(buf)


def sndv_v4_to_gba_sector(rec_bytes: bytes, donor_sector: bytes | None = None) -> bytes:
    """Reconstruct a 0x858-byte GBA TCG sector byte-identically from an SNDV v4 record."""
    if not _is_valid_record(rec_bytes) or rec_bytes[4] < NGPC_VERSION_V4:
        raise ValueError("Expected a valid SNDV v4 record")

    sec = bytearray(donor_sector[:0x858]) if donor_sector else bytearray(0x858)
    g = rec_bytes[0xA1:0xF8]
    c = rec_bytes[0x21:0xA1]
    flags = rec_bytes[0x20]
    wallet = struct.unpack_from("<I", rec_bytes, 0x18)[0]

    sec[0x002:0x008] = g[0x3A:0x40]
    sec[0x008:0x00C] = g[0x00:0x04]
    struct.pack_into("<I", sec, 0x00C, wallet)
    sec[0x018:0x01C] = g[0x04:0x08]
    sec[0x01D] = g[0x08]
    sec[0x01E] = g[0x09]
    sec[0x01F] = g[0x0A]
    sec[0x020] = g[0x0B]
    sec[0x030:0x036] = g[0x0E:0x14]
    sec[0x036:0x056] = g[0x14:0x34]
    sec[0x058] = 0x00 if (flags & FLAG_CHAO_PRESENT) else 0xFF
    sec[0x059] = g[0x0C] if (flags & FLAG_EGG_PRESENT) else 0xFF
    sec[0x05A] = g[0x0D]
    sec[0x05E:0x064] = g[0x34:0x3A]
    struct.pack_into(">I", sec, 0x064, wallet)

    base = 0x058
    sec[base + 0x12 : base + 0x19] = c[0x00:0x07]
    sec[base + 0x1B] = c[0x07]
    sec[base + 0x1C] = c[0x08]
    sec[base + 0x20 : base + 0x25] = c[0x09:0x0E]
    sec[base + 0x28 : base + 0x2D] = c[0x0E:0x13]
    sec[base + 0x30 : base + 0x35] = c[0x13:0x18]
    sec[base + 0x38 : base + 0x42] = c[0x18:0x22]
    sec[base + 0x78 : base + 0x7C] = c[0x22:0x26]
    sec[base + 0x80] = c[0x26]
    sec[base + 0x81] = c[0x27]
    sec[base + 0x82 : base + 0x84] = c[0x28:0x2A]
    sec[base + 0x8A : base + 0x8E] = c[0x2A:0x2E]
    sec[base + 0xA8 : base + 0xAC] = c[0x2E:0x32]
    sec[base + 0xAC : base + 0xB0] = c[0x32:0x36]
    sec[base + 0xB0 : base + 0xB4] = c[0x36:0x3A]
    sec[base + 0xC0 : base + 0xC4] = c[0x3A:0x3E]
    sec[base + 0xD8 : base + 0xDC] = c[0x3E:0x42]

    chk = crc16_x25(bytes(sec[2:0x858]))
    struct.pack_into("<H", sec, 0, chk)
    return bytes(sec)


def migrate_v3_to_v4(v3_rec: bytes) -> bytes:
    """Migrate a valid 256-byte SNDV v3 record to SNDV v4 with 0 story-progress loss."""
    if not _is_valid_record(v3_rec) or v3_rec[4] != NGPC_VERSION_V3:
        raise ValueError("Expected a valid SNDV v3 record")
    parsed = NgpcJournalRecord(
        offset=0,
        version=v3_rec[4],
        save_seq=struct.unpack_from("<I", v3_rec, 0xF8)[0],
        ring_bank=struct.unpack_from("<I", v3_rec, 0x18)[0],
        chao_flags=v3_rec[0x20],
        raw=v3_rec,
    )
    chao = parse_ngpc_record(parsed)
    return build_ngpc_record(chao, base_record=parsed, ring_bank=parsed.ring_bank, version=NGPC_VERSION_V4)


def build_ngpc_record(
    chao: CanonicalChao | None,
    base_record: NgpcJournalRecord | None = None,
    ring_bank: int | None = None,
    version: int | None = None,
    egg: CanonicalChao | None = None,
    clear_egg_only: bool = False,
    keep_chao: bool = False,
) -> bytes:
    """Build a valid 256-byte v2/v3/v4 NGPC journal record, preserving story header 0x05..0x17."""
    buf = bytearray(base_record.raw) if base_record is not None else bytearray(b"\xff" * NGPC_RECORD_SIZE)
    if base_record is None:
        for i in range(0x05, 0xF8):
            buf[i] = 0x00

    buf[0:4] = NGPC_MAGIC
    if version is not None:
        target_ver = int(version) & 0xFF
    elif base_record is not None and base_record.version >= NGPC_VERSION_V3:
        target_ver = base_record.version
    else:
        target_ver = NGPC_VERSION_V2
    buf[4] = target_ver
    rings = ring_bank if ring_bank is not None else (base_record.ring_bank if base_record else 0)
    struct.pack_into("<I", buf, 0x18, max(0, min(99999, int(rings))))
    buf[0x1C:0x20] = NGPC_CHAO_MAGIC

    egg_off = (0xA1 + 0x0C) if target_ver >= NGPC_VERSION_V4 else (0xA1 + 0x05)
    if clear_egg_only:
        buf[0x20] = buf[0x20] & ~FLAG_EGG_PRESENT
        buf[egg_off] = 0xFF
    elif egg is not None:
        buf[0x20] = (buf[0x20] | FLAG_EGG_PRESENT) & 0xFF
        buf[egg_off] = _canonical_to_egg_id(egg)

    if keep_chao or clear_egg_only:
        pass
    elif chao is None:
        buf[0x20] = buf[0x20] & ~FLAG_CHAO_PRESENT
        buf[0x21:0xA1] = b"\x00" * 128
    elif target_ver >= NGPC_VERSION_V4:
        buf[0x20] = (buf[0x20] | FLAG_CHAO_PRESENT) & 0xFF
        c = bytearray(128)
        raw_fb = chao.extra.get("raw_name_bytes")
        fb_bytes = bytes(raw_fb) if isinstance(raw_fb, (list, bytes, bytearray)) else None
        c[0x00:0x07] = encode_sa2_name(chao.name, 7, raw_fallback=fb_bytes)
        c[0x07] = max(0, min(200, int(chao.mood) * 2))
        c[0x08] = max(0, min(200, int(chao.belly) * 2))
        struct.pack_into(
            "<5B", c, 0x09,
            max(0, min(99, chao.swim_exp)),
            max(0, min(99, chao.fly_exp)),
            max(0, min(99, chao.run_exp)),
            max(0, min(99, chao.power_exp)),
            max(0, min(99, chao.stamina_exp)),
        )
        struct.pack_into(
            "<5B", c, 0x0E,
            max(0, min(5, chao.swim_grade)),
            max(0, min(5, chao.fly_grade)),
            max(0, min(5, chao.run_grade)),
            max(0, min(5, chao.power_grade)),
            max(0, min(5, chao.stamina_grade)),
        )
        struct.pack_into(
            "<5B", c, 0x13,
            max(0, min(99, chao.swim_level)),
            max(0, min(99, chao.fly_level)),
            max(0, min(99, chao.run_level)),
            max(0, min(99, chao.power_level)),
            max(0, min(99, chao.stamina_level)),
        )
        struct.pack_into(
            ">5H", c, 0x18,
            max(0, min(9999, chao.swim_points)),
            max(0, min(9999, chao.fly_points)),
            max(0, min(9999, chao.run_points)),
            max(0, min(9999, chao.power_points)),
            max(0, min(9999, chao.stamina_points)),
        )
        struct.pack_into("<I", c, 0x22, 216000)
        c[0x26] = (chao.chao_type if chao.chao_type else 0x02) & 0xFF
        c[0x27] = (chao.garden if chao.garden else 1) & 0xFF
        struct.pack_into(">h", c, 0x28, max(-100, min(100, int(chao.happiness))))
        struct.pack_into(
            ">HH",
            c,
            0x2A,
            max(0, min(65535, chao.lifespan1 or 3500)),
            max(0, min(65535, chao.lifespan2 or 3500)),
        )
        struct.pack_into(">f", c, 0x2E, float(chao.run_power))
        struct.pack_into(">f", c, 0x32, float(chao.swim_fly))
        struct.pack_into(">f", c, 0x36, float(chao.alignment))
        struct.pack_into(">f", c, 0x3A, float(chao.magnitude))
        c[0x3E] = chao.color & 0xFF
        c[0x3F] = chao.monotone & 0xFF
        c[0x40] = chao.jewel & 0xFF
        c[0x41] = chao.shiny & 0xFF
        orig_code = 0
        for key, code in ORIGIN_MAP_FROM_STR.items():
            if chao.origin.startswith(key):
                orig_code = code
                break
        c[0x42] = orig_code
        buf[0x21:0xA1] = c
    else:
        buf[0x20] = (buf[0x20] | FLAG_CHAO_PRESENT) & 0xFF
        c = bytearray(128)
        c[0:7] = chao.name.encode("ascii", errors="replace").ljust(7, b"\x00")[:7]
        c[7] = (chao.chao_type if chao.chao_type else 0x02) & 0xFF
        c[8] = chao.color & 0xFF
        orig_code = 0
        for key, code in ORIGIN_MAP_FROM_STR.items():
            if chao.origin.startswith(key):
                orig_code = code
                break
        c[9] = orig_code
        align_i8 = max(-100, min(100, int(round(chao.alignment * 100.0))))
        struct.pack_into("<b", c, 10, align_i8)
        c[11] = max(0, min(200, chao.happiness + 100))
        c[12] = max(0, min(100, chao.belly))
        struct.pack_into(
            "<5B",
            c,
            13,
            max(0, min(99, chao.swim_level)),
            max(0, min(99, chao.fly_level)),
            max(0, min(99, chao.run_level)),
            max(0, min(99, chao.power_level)),
            max(0, min(99, chao.stamina_level)),
        )
        struct.pack_into(
            "<5B",
            c,
            18,
            max(0, min(99, chao.swim_exp)),
            max(0, min(99, chao.fly_exp)),
            max(0, min(99, chao.run_exp)),
            max(0, min(99, chao.power_exp)),
            max(0, min(99, chao.stamina_exp)),
        )
        struct.pack_into(
            "<5B",
            c,
            23,
            max(0, min(5, chao.swim_grade)),
            max(0, min(5, chao.fly_grade)),
            max(0, min(5, chao.run_grade)),
            max(0, min(5, chao.power_grade)),
            max(0, min(5, chao.stamina_grade)),
        )
        c[28] = chao.shiny & 0xFF
        c[29] = chao.monotone & 0xFF
        c[30] = chao.jewel & 0xFF
        buf[0x21:0xA1] = c

    next_seq = ((base_record.save_seq if base_record else 0) + 1) & 0xFFFFFFFF
    struct.pack_into("<I", buf, 0xF8, next_seq)
    crc = crc16_ccitt_ngpc(buf[:0xFC])
    struct.pack_into("<H", buf, 0xFC, crc)
    buf[0xFE] = NGPC_SAVE_TAG
    buf[0xFF] = NGPC_COMMIT_BYTE
    return bytes(buf)


@dataclasses.dataclass
class Tcg2JournalRecord:
    offset: int
    version: int
    save_seq: int
    ring_bank: int
    chao_flags: int
    sector: bytes
    raw: bytes


def _is_valid_tcg2_record(rec: bytes) -> bool:
    if len(rec) != TCG2_RECORD_SIZE:
        return False
    if rec[0:4] != TCG2_MAGIC or rec[14] != TCG2_SAVE_TAG or rec[15] != TCG2_COMMIT_BYTE:
        return False
    ver, pay_sz = struct.unpack_from("<HH", rec, 4)
    if ver != TCG2_VERSION or pay_sz != TCG2_PAYLOAD_SIZE:
        return False
    stored_crc = struct.unpack_from("<H", rec, 12)[0]
    if crc16_x25(rec[0:12] + rec[16:TCG2_RECORD_SIZE]) != stored_crc:
        return False
    sec = rec[16:TCG2_RECORD_SIZE]
    sec_crc, sec_magic = struct.unpack_from("<HH", sec, 0)
    if sec_magic != MAGIC_SA1:
        return False
    return crc16_x25(sec[2:TCG2_PAYLOAD_SIZE]) == sec_crc


def _scan_tcg2_in_buffer(
    buf: bytes,
    base_offset: int,
    best: Tcg2JournalRecord | None,
) -> Tcg2JournalRecord | None:
    idx = 0
    while True:
        pos = buf.find(TCG2_MAGIC, idx)
        if pos < 0:
            break
        if pos + TCG2_RECORD_SIZE <= len(buf):
            rec = buf[pos : pos + TCG2_RECORD_SIZE]
            if _is_valid_tcg2_record(rec):
                ver = struct.unpack_from("<H", rec, 4)[0]
                seq = struct.unpack_from("<I", rec, 8)[0]
                sec = rec[16:TCG2_RECORD_SIZE]
                rings = struct.unpack_from("<I", sec, 0x0C)[0]
                flags = 0
                if sec[0x58] != 0xFF:
                    flags |= FLAG_CHAO_PRESENT
                if sec[0x59] != 0xFF:
                    flags |= FLAG_EGG_PRESENT
                if best is None or _seq_is_newer(seq, best.save_seq):
                    best = Tcg2JournalRecord(
                        offset=base_offset + pos,
                        version=ver,
                        save_seq=seq,
                        ring_bank=rings,
                        chao_flags=flags,
                        sector=sec,
                        raw=rec,
                    )
        idx = pos + 1
    return best


def find_latest_tcg2_record(data: bytes) -> Tcg2JournalRecord | None:
    """Scan a linear save dump or NGF delta container for the newest valid TCG2 record."""
    if is_ngf_container(data):
        best: Tcg2JournalRecord | None = None
        for base_addr, reg in parse_ngf_regions(data):
            best = _scan_tcg2_in_buffer(bytes(reg), base_addr, best)
        return best
    return _scan_tcg2_in_buffer(data, 0, None)


def parse_tcg2_record(record: Tcg2JournalRecord) -> CanonicalChao | None:
    """Decode Chao from a validated TCG2 standalone journal record."""
    sec = record.sector
    if sec[_SEC_CHAO_STATE] == 0xFF:
        return None
    return parse_sa2b_chao_block(sec[_SEC_CHAO_STATE:0x858], origin="NGPC")


def parse_tcg2_egg(record: Tcg2JournalRecord) -> CanonicalChao | None:
    """Decode a coexisting unhatched Egg from sector[0x059] of a TCG2 record."""
    sec = record.sector
    egg_id = sec[_SEC_EGG_STATE]
    if egg_id == 0xFF:
        return None
    return _egg_id_to_canonical(egg_id, origin="NGPC")


def build_tcg2_record(
    chao: CanonicalChao | None,
    base_record: Tcg2JournalRecord | None = None,
    ring_bank: int | None = None,
    egg: CanonicalChao | None = None,
    clear_egg_only: bool = False,
    keep_chao: bool = False,
) -> bytes:
    """Build a valid 0x868-byte TCG2 record embedding a CRC-verified 0x858-byte EU sector.

    Moving/clearing an egg with `clear_egg_only=True` sets ONLY sector[0x059] = 0xFF
    without mutating sector[0x058] or any active Chao fields.
    """
    sec = bytearray(base_record.sector) if base_record is not None else bytearray(TCG2_PAYLOAD_SIZE)
    struct.pack_into("<H", sec, 0x02, MAGIC_SA1)
    save_cnt = struct.unpack_from("<I", sec, 0x04)[0]
    struct.pack_into("<I", sec, 0x04, (save_cnt + 1) & 0xFFFFFFFF)
    if base_record is None:
        sec[_SEC_CHAO_STATE] = 0xFF
        sec[_SEC_EGG_STATE] = 0xFF
    rings = ring_bank if ring_bank is not None else (base_record.ring_bank if base_record else 0)
    rings = max(0, min(99999, int(rings)))
    struct.pack_into("<I", sec, 0x0C, rings)
    struct.pack_into(">I", sec, 0x64, rings)

    if clear_egg_only:
        sec[_SEC_EGG_STATE] = 0xFF
    elif egg is not None:
        sec[_SEC_EGG_STATE] = _canonical_to_egg_id(egg)
        if sec[_SEC_EGG_X] == 0 and sec[_SEC_EGG_Y] == 0:
            sec[_SEC_EGG_X] = _DEFAULT_EGG_X
            sec[_SEC_EGG_Y] = _DEFAULT_EGG_Y

    if keep_chao or clear_egg_only:
        pass
    elif chao is None:
        sec[_SEC_CHAO_STATE] = 0xFF
    else:
        sec[_SEC_CHAO_STATE] = 0x00
        if sec[0x1D] == 0 and sec[0x1E] == 0:
            sec[0x1D] = _DEFAULT_EGG_X
            sec[0x1E] = _DEFAULT_EGG_Y
        sec[_SEC_CHAO_STATE:0x858] = patch_sa2b_chao_block(bytes(sec[_SEC_CHAO_STATE:0x858]), chao)
        sec[_SEC_CHAO_STATE] = 0x00
        sec[0x72] = (chao.egg_color or chao.color) & 0xFF
        struct.pack_into(">I", sec, 0x64, rings)

    sec_crc = crc16_x25(bytes(sec[2:TCG2_PAYLOAD_SIZE]))
    struct.pack_into("<H", sec, 0x00, sec_crc)

    next_seq = ((base_record.save_seq if base_record else 0) + 1) & 0xFFFFFFFF
    hdr = bytearray(TCG2_HEADER_SIZE)
    hdr[0:4] = TCG2_MAGIC
    struct.pack_into("<HHI", hdr, 4, TCG2_VERSION, TCG2_PAYLOAD_SIZE, next_seq)
    outer_crc = crc16_x25(bytes(hdr[0:12]) + bytes(sec))
    struct.pack_into("<H", hdr, 12, outer_crc)
    hdr[14] = TCG2_SAVE_TAG
    hdr[15] = TCG2_COMMIT_BYTE
    return bytes(hdr) + bytes(sec)


def read_ngpc_slots(path: Path) -> tuple[CanonicalChao | None, CanonicalChao | None, dict[str, int]]:
    """Read (active_chao, unhatched_egg, metadata) from a TCG2, SNDV, or hybrid NGPC save."""
    data = path.read_bytes()
    rec2 = find_latest_tcg2_record(data)
    rec = find_latest_ngpc_record(data)
    if rec2 is not None:
        return parse_tcg2_record(rec2), parse_tcg2_egg(rec2), {
            "offset": rec2.offset,
            "version": rec2.version,
            "save_seq": rec2.save_seq,
            "ring_bank": rec2.ring_bank,
            "chao_flags": rec2.chao_flags,
            "is_devanced": int(rec is not None),
            "has_tcg2": 1,
            "sndv_version": rec.version if rec is not None else 0,
            "sndv_seq": rec.save_seq if rec is not None else 0,
        }
    if rec is None:
        raise ValueError(f"No valid NGPC TCG2 or SNDV/CHAO journal record found in {path.name}.")
    return parse_ngpc_record(rec), parse_ngpc_egg(rec), {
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


def read_ngpc_chao(path: Path) -> tuple[CanonicalChao | None, dict[str, int]]:
    chao, _, meta = read_ngpc_slots(path)
    return chao, meta


def _is_blank_bytes(data: bytes | bytearray) -> bool:
    return all(b in (0x00, 0xFF) for b in data)


def _find_in_regions(
    regions: list[tuple[int, bytearray]],
) -> tuple[tuple[int, int, Tcg2JournalRecord] | None, tuple[int, int, NgpcJournalRecord] | None]:
    best_tcg2: tuple[int, int, Tcg2JournalRecord] | None = None
    best_sndv: tuple[int, int, NgpcJournalRecord] | None = None
    for ridx, (base_addr, reg) in enumerate(regions):
        buf = bytes(reg)
        prev2 = best_tcg2[2] if best_tcg2 is not None else None
        cand2 = _scan_tcg2_in_buffer(buf, base_addr, prev2)
        if cand2 is not None and cand2 is not prev2:
            best_tcg2 = (ridx, cand2.offset - base_addr, cand2)
        prevs = best_sndv[2] if best_sndv is not None else None
        cands = _scan_ngpc_in_buffer(buf, base_addr, prevs)
        if cands is not None and cands is not prevs:
            best_sndv = (ridx, cands.offset - base_addr, cands)
    return best_tcg2, best_sndv


def _sync_sibling_sndv_record(
    raw: bytearray,
    rec_offset: int,
    rec: NgpcJournalRecord,
    new_rec2: bytes,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
    egg: CanonicalChao | None = None,
    clear_egg_only: bool = False,
    keep_chao: bool = False,
) -> None:
    """Sync sibling SNDV record inside a hybrid TCG2 + SNDV Sonic Devanced save."""
    if rec_offset < 0 or rec_offset + NGPC_RECORD_SIZE > len(raw):
        return
    if rec.version >= NGPC_VERSION_V4:
        origin = chao.origin if chao is not None else "NGPC"
        new_rec = gba_sector_to_sndv_v4(
            new_rec2[TCG2_HEADER_SIZE:], base_record=rec, origin=origin
        )
    else:
        new_rec = build_ngpc_record(
            chao,
            base_record=rec,
            ring_bank=ring_bank,
            egg=egg,
            clear_egg_only=clear_egg_only,
            keep_chao=keep_chao,
        )
    raw[rec_offset : rec_offset + NGPC_RECORD_SIZE] = new_rec


def _patch_ngf_save(
    raw_bytes: bytes,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
    egg: CanonicalChao | None = None,
    clear_egg_only: bool = False,
    keep_chao: bool = False,
    allow_missing_msg: str = "No valid TCG2 or SNDV journal record found.",
) -> bytes:
    regions = parse_ngf_regions(raw_bytes)
    best_tcg2, best_sndv = _find_in_regions(regions)
    if best_tcg2 is not None:
        r2_idx, r2_off, rec2 = best_tcg2
        new_rec2 = build_tcg2_record(
            chao,
            base_record=rec2,
            ring_bank=ring_bank,
            egg=egg,
            clear_egg_only=clear_egg_only,
            keep_chao=keep_chao,
        )
        regions[r2_idx][1][r2_off : r2_off + TCG2_RECORD_SIZE] = new_rec2
        if best_sndv is not None:
            rs_idx, rs_off, rec = best_sndv
            sync_chao = parse_tcg2_record(rec2) if (keep_chao or clear_egg_only) else chao
            _sync_sibling_sndv_record(
                regions[rs_idx][1],
                rs_off,
                rec,
                new_rec2,
                chao=sync_chao,
                ring_bank=ring_bank,
                egg=egg,
                clear_egg_only=clear_egg_only,
                keep_chao=keep_chao,
            )
        return build_ngf_container(regions)
    if best_sndv is not None:
        rs_idx, rs_off, rec = best_sndv
        new_rec = build_ngpc_record(
            chao,
            base_record=rec,
            ring_bank=ring_bank,
            egg=egg,
            clear_egg_only=clear_egg_only,
            keep_chao=keep_chao,
        )
        regions[rs_idx][1][rs_off : rs_off + NGPC_RECORD_SIZE] = new_rec
        return build_ngf_container(regions)
    raise ValueError(allow_missing_msg)


def write_ngpc_chao(
    path: Path,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
) -> bytes:
    """Update an existing NGPC flash/save file safely (NGF delta or linear, hybrid-synced)."""
    if path.exists():
        raw_bytes = path.read_bytes()
        if is_ngf_container(raw_bytes):
            return _patch_ngf_save(
                raw_bytes,
                chao,
                ring_bank=ring_bank,
                allow_missing_msg=(
                    f"Refusing to overwrite {path.name}: no valid TCG2 or SNDV journal record found "
                    "(the file may be uninitialized). Save once in-game first before transferring."
                ),
            )
        raw = bytearray(raw_bytes)
        rec2 = find_latest_tcg2_record(raw_bytes)
        rec = find_latest_ngpc_record(raw_bytes)
        if rec2 is not None and rec2.offset + TCG2_RECORD_SIZE <= len(raw):
            new_rec2 = build_tcg2_record(chao, base_record=rec2, ring_bank=ring_bank)
            raw[rec2.offset : rec2.offset + TCG2_RECORD_SIZE] = new_rec2
            if rec is not None:
                _sync_sibling_sndv_record(
                    raw, rec.offset, rec, new_rec2, chao=chao, ring_bank=ring_bank
                )
            return bytes(raw)
        new_rec = build_ngpc_record(chao, base_record=rec, ring_bank=ring_bank)
        if rec is not None and rec.offset + NGPC_RECORD_SIZE <= len(raw):
            raw[rec.offset : rec.offset + NGPC_RECORD_SIZE] = new_rec
            return bytes(raw)
        if len(raw) == NGPC_RECORD_SIZE and _is_blank_bytes(raw):
            return new_rec
        raise ValueError(
            f"Refusing to overwrite {path.name}: no valid TCG2 or SNDV journal record found "
            "(the file may have an emulator .flash header or be uninitialized). "
            "Save once in-game first before transferring."
        )
    return build_ngpc_record(chao, base_record=None, ring_bank=ring_bank)


def write_ngpc_egg(
    path: Path,
    egg: CanonicalChao,
    ring_bank: int | None = None,
) -> bytes:
    """Place an unhatched Egg in an existing NGPC TCG2 or SNDV save without touching active Chao."""
    raw_bytes = path.read_bytes()
    if is_ngf_container(raw_bytes):
        return _patch_ngf_save(
            raw_bytes,
            None,
            ring_bank=ring_bank,
            egg=egg,
            keep_chao=True,
            allow_missing_msg=(
                f"Refusing to overwrite {path.name}: no valid TCG2 or SNDV journal record found."
            ),
        )
    raw = bytearray(raw_bytes)
    rec2 = find_latest_tcg2_record(raw_bytes)
    rec = find_latest_ngpc_record(raw_bytes)
    if rec2 is not None and rec2.offset + TCG2_RECORD_SIZE <= len(raw):
        new_rec2 = build_tcg2_record(
            None, base_record=rec2, ring_bank=ring_bank, egg=egg, keep_chao=True
        )
        raw[rec2.offset : rec2.offset + TCG2_RECORD_SIZE] = new_rec2
        if rec is not None:
            existing_chao = parse_tcg2_record(rec2)
            _sync_sibling_sndv_record(
                raw,
                rec.offset,
                rec,
                new_rec2,
                chao=existing_chao,
                ring_bank=ring_bank,
                egg=egg,
                keep_chao=True,
            )
        return bytes(raw)
    if rec is not None and rec.offset + NGPC_RECORD_SIZE <= len(raw):
        new_rec = build_ngpc_record(
            None, base_record=rec, ring_bank=ring_bank, egg=egg, keep_chao=True
        )
        raw[rec.offset : rec.offset + NGPC_RECORD_SIZE] = new_rec
        return bytes(raw)
    raise ValueError(
        f"Refusing to overwrite {path.name}: no valid TCG2 or SNDV journal record found."
    )


def clear_ngpc_egg(path: Path) -> bytes:
    """Clear ONLY the unhatched Egg slot (sector[0x059] / FLAG_EGG_PRESENT) in an NGPC save."""
    raw_bytes = path.read_bytes()
    if is_ngf_container(raw_bytes):
        return _patch_ngf_save(
            raw_bytes,
            None,
            clear_egg_only=True,
            allow_missing_msg=f"No valid TCG2 or SNDV journal record found in {path.name}.",
        )
    raw = bytearray(raw_bytes)
    rec2 = find_latest_tcg2_record(raw_bytes)
    rec = find_latest_ngpc_record(raw_bytes)
    if rec2 is not None and rec2.offset + TCG2_RECORD_SIZE <= len(raw):
        new_rec2 = build_tcg2_record(None, base_record=rec2, clear_egg_only=True)
        raw[rec2.offset : rec2.offset + TCG2_RECORD_SIZE] = new_rec2
        if rec is not None:
            existing_chao = parse_tcg2_record(rec2)
            _sync_sibling_sndv_record(
                raw,
                rec.offset,
                rec,
                new_rec2,
                chao=existing_chao,
                clear_egg_only=True,
            )
        return bytes(raw)
    if rec is not None and rec.offset + NGPC_RECORD_SIZE <= len(raw):
        new_rec = build_ngpc_record(None, base_record=rec, clear_egg_only=True)
        raw[rec.offset : rec.offset + NGPC_RECORD_SIZE] = new_rec
        return bytes(raw)
    raise ValueError(f"No valid TCG2 or SNDV journal record found in {path.name}.")


def clear_ngpc_chao(path: Path) -> bytes:
    """Clear ONLY the active Chao slot (sector[0x058] / FLAG_CHAO_PRESENT), preserving any Egg."""
    return write_ngpc_chao(path, None)
