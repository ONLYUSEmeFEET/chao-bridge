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

from .checksums import crc16_ccitt_ngpc
from .model import CanonicalChao

NGPC_RECORD_SIZE = 256
NGPC_MAGIC = b"SNDV"
NGPC_CHAO_MAGIC = b"CHAO"
NGPC_VERSION_V2 = 2
NGPC_VERSION_V3 = 3
NGPC_SAVE_TAG = 0x4A
NGPC_COMMIT_BYTE = 0x00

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


def find_latest_ngpc_record(data: bytes) -> NgpcJournalRecord | None:
    """Scan a raw NGPC .ngf or flash dump for the highest-sequence valid SNDV record."""
    best: NgpcJournalRecord | None = None
    idx = 0
    while True:
        pos = data.find(NGPC_MAGIC, idx)
        if pos < 0:
            break
        if pos + NGPC_RECORD_SIZE <= len(data):
            rec = data[pos : pos + NGPC_RECORD_SIZE]
            if _is_valid_record(rec):
                seq = struct.unpack_from("<I", rec, 0xF8)[0]
                ver = rec[4]
                rings = struct.unpack_from("<I", rec, 0x18)[0] if ver >= 2 else 0
                flags = rec[0x20] if (ver >= 2 and rec[0x1C:0x20] == NGPC_CHAO_MAGIC) else 0
                if best is None or _seq_is_newer(seq, best.save_seq):
                    best = NgpcJournalRecord(
                        offset=pos,
                        version=ver,
                        save_seq=seq,
                        ring_bank=rings,
                        chao_flags=flags,
                        raw=rec,
                    )
        idx = pos + 1
    return best


def parse_ngpc_record(record: NgpcJournalRecord) -> CanonicalChao | None:
    """Decode ChaoExport128 from a validated v2 NGPC journal record."""
    rec = record.raw
    if record.version < 2 or rec[0x1C:0x20] != NGPC_CHAO_MAGIC:
        return None
    flags = rec[0x20]
    if not (flags & FLAG_CHAO_PRESENT):
        return None

    c = rec[0x21:0xA1]  # 128-byte ChaoExport128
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


def build_ngpc_record(
    chao: CanonicalChao | None,
    base_record: NgpcJournalRecord | None = None,
    ring_bank: int | None = None,
    version: int | None = None,
) -> bytes:
    """Build a valid 256-byte v2/v3 NGPC journal record, preserving v3 version and story header 0x05..0x17."""
    buf = bytearray(base_record.raw) if base_record is not None else bytearray(b"\xff" * NGPC_RECORD_SIZE)
    if base_record is None:
        for i in range(0x05, 0xF8):
            buf[i] = 0x00

    buf[0:4] = NGPC_MAGIC
    if version is not None:
        buf[4] = int(version) & 0xFF
    elif base_record is not None and base_record.version >= NGPC_VERSION_V3:
        buf[4] = base_record.version
    else:
        buf[4] = NGPC_VERSION_V2
    rings = ring_bank if ring_bank is not None else (base_record.ring_bank if base_record else 0)
    struct.pack_into("<I", buf, 0x18, max(0, min(99999, int(rings))))
    buf[0x1C:0x20] = NGPC_CHAO_MAGIC

    if chao is None:
        buf[0x20] = buf[0x20] & ~FLAG_CHAO_PRESENT
        buf[0x21:0xA1] = b"\x00" * 128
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


def read_ngpc_chao(path: Path) -> tuple[CanonicalChao | None, dict[str, int]]:
    data = path.read_bytes()
    rec = find_latest_ngpc_record(data)
    if rec is None:
        raise ValueError(f"No valid NGPC SNDV/CHAO journal record found in {path.name}.")
    return parse_ngpc_record(rec), {
        "offset": rec.offset,
        "version": rec.version,
        "save_seq": rec.save_seq,
        "ring_bank": rec.ring_bank,
        "chao_flags": rec.chao_flags,
    }


def _is_blank_bytes(data: bytes | bytearray) -> bool:
    return all(b in (0x00, 0xFF) for b in data)


def write_ngpc_chao(
    path: Path,
    chao: CanonicalChao | None,
    ring_bank: int | None = None,
) -> bytes:
    """Update an existing NGPC flash/save file safely (never clobbers emulator .flash headers)."""
    if path.exists():
        raw = bytearray(path.read_bytes())
        rec = find_latest_ngpc_record(bytes(raw))
        new_rec = build_ngpc_record(chao, base_record=rec, ring_bank=ring_bank)
        if rec is not None and rec.offset + NGPC_RECORD_SIZE <= len(raw):
            raw[rec.offset : rec.offset + NGPC_RECORD_SIZE] = new_rec
            return bytes(raw)
        if len(raw) == NGPC_RECORD_SIZE and _is_blank_bytes(raw):
            return new_rec
        raise ValueError(
            f"Refusing to overwrite {path.name}: no valid SNDV journal record found "
            "(the file may have an emulator .flash header or be uninitialized). "
            "Save once in-game first before transferring."
        )
    return build_ngpc_record(chao, base_record=None, ring_bank=ring_bank)
