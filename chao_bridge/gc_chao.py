"""GameCube Sonic Adventure 2: Battle (SONIC2B__ALF) & Sonic Adventure DX
(SONICADVENTURE_DX_CHAOGARDEN) .gci Chao Garden save codec.

Verified bit-exact against 6 real GameCube .gci saves (3 SA2B + 3 SADX):
  - File size: 65,600 bytes (0x40-byte GCI header + 0x10000-byte save payload)
  - SA2B (SONIC2B__ALF):
      * Checksum offset = 0x24C (span 0x3040..0xFAAC, 4 sum bytes interleaved at 0xFAA4..0xFAAB)
      * 24 Chao slots of 0x800 bytes starting at payload + 0x3AA4 (file + 0x3AE4)
  - SADX (SONICADVENTURE_DX_CHAOGARDEN):
      * Checksum offset = 0x000 (span 0x3040..0xF860, 4 sum bytes interleaved at 0xF858..0xF85F)
      * 24 Chao slots of 0x800 bytes starting at payload + 0x3858 (file + 0x3898)
  - Unhatched Eggs are stored directly in any slot with chao_type == 0x01 at +0x80;
    both parsing and patching delegate to gba_tcg.parse_sa2b_chao_block /
    gba_tcg.patch_sa2b_chao_block (preserving raw_name_bytes for active Chao).
"""

from __future__ import annotations

import struct
from pathlib import Path

from .gba_tcg import parse_sa2b_chao_block, patch_sa2b_chao_block
from .model import CanonicalChao, normalize_garden_for_target

GCI_HEADER_SIZE = 0x40
GCI_PAYLOAD_SIZE = 0x10000
GCI_TOTAL_SIZE = GCI_HEADER_SIZE + GCI_PAYLOAD_SIZE
GCS_HEADER_PREFIX = b"GCSAVE\x00"
GCS_GCI_OFFSET = 0x110
DATEL_HEADER_PREFIX = b"DATELGC_SAVE\x00"
DATEL_GCI_OFFSET = 0x80

GC_DATA_BASE = 0x3040
GC_SLOT_SIZE = 0x800
GC_SLOT_COUNT = 24

GC_SA2B_SUM_OFF = 0x24C
GC_SA2B_SLOTS_BASE = 0x3AA4

GC_SADX_SUM_OFF = 0x000
GC_SADX_SLOTS_BASE = 0x3858

_GC_SUM_AT = (0xC81D, 0xC818, 0xC81F, 0xC81A)
_GC_SUM_PAD = 0xC81B

_GC_CHAO_CRC_TABLE: tuple[int, ...] = (
    0x00000000, 0xC9073096, 0x920E612C, 0xA50951BA, 0xFF6DC419, 0xCA6AF48F, 0x9163A535, 0xA66495A3,
    0xFEDB8832, 0xCFDCB8A4, 0x94D5E91E, 0xA3D2D988, 0xF9B64C2B, 0xCCB17CBD, 0x97B82D07, 0xA0BF1D91,
    0xFDB71064, 0xC4B020F2, 0x9FB97148, 0xA8BE41DE, 0xF2DAD47D, 0xC7DDE4EB, 0x9CD4B551, 0xABD385C7,
    0xF36C9856, 0xC26BA8C0, 0x9962F97A, 0xAE65C9EC, 0xF4015C4F, 0xC1066CD9, 0x9A0F3D63, 0xAD080DF5,
    0xFB6E20C8, 0xD269105E, 0x896041E4, 0xBE677172, 0xE403E4D1, 0xD104D447, 0x8A0D85FD, 0xBD0AB56B,
    0xE5B5A8FA, 0xD4B2986C, 0x8FBBC9D6, 0xB8BCF940, 0xE2D86CE3, 0xD7DF5C75, 0x8CD60DCF, 0xBBD13D59,
    0xE6D930AC, 0xDFDE003A, 0x84D75180, 0xB3D06116, 0xE9B4F4B5, 0xDCB3C423, 0x87BA9599, 0xB0BDA50F,
    0xE802B89E, 0xD9058808, 0x820CD9B2, 0xB50BE924, 0xEF6F7C87, 0xDA684C11, 0x81611DAB, 0xB6662D3D,
    0xF6DC4190, 0xFFDB7106, 0xA4D220BC, 0x93D5102A, 0xC9B18589, 0xFCB6B51F, 0xA7BFE4A5, 0x90B8D433,
    0xC807C9A2, 0xF900F934, 0xA209A88E, 0x950E9818, 0xCF6A0DBB, 0xFA6D3D2D, 0xA1646C97, 0x96635C01,
    0xCB6B51F4, 0xF26C6162, 0xA96530D8, 0x9E62004E, 0xC40695ED, 0xF101A57B, 0xAA08F4C1, 0x9D0FC457,
    0xC5B0D9C6, 0xF4B7E950, 0xAFBEB8EA, 0x98B9887C, 0xC2DD1DDF, 0xF7DA2D49, 0xACD37CF3, 0x9BD44C65,
    0xCDB26158, 0xE4B551CE, 0xBFBC0074, 0x88BB30E2, 0xD2DFA541, 0xE7D895D7, 0xBCD1C46D, 0x8BD6F4FB,
    0xD369E96A, 0xE26ED9FC, 0xB9678846, 0x8E60B8D0, 0xD4042D73, 0xE1031DE5, 0xBA0A4C5F, 0x8D0D7CC9,
    0xD005713C, 0xE90241AA, 0xB20B1010, 0x850C2086, 0xDF68B525, 0xEA6F85B3, 0xB166D409, 0x8661E49F,
    0xDEDEF90E, 0xEFD9C998, 0xB4D09822, 0x83D7A8B4, 0xD9B33D17, 0xECB40D81, 0xB7BD5C3B, 0x80BA6CAD,
    0xEDB88320, 0xA4BFB3B6, 0xFFB6E20C, 0xC8B1D29A, 0x92D54739, 0xA7D277AF, 0xFCDB2615, 0xCBDC1683,
    0x93630B12, 0xA2643B84, 0xF96D6A3E, 0xCE6A5AA8, 0x940ECF0B, 0xA109FF9D, 0xFA00AE27, 0xCD079EB1,
    0x900F9344, 0xA908A3D2, 0xF201F268, 0xC506C2FE, 0x9F62575D, 0xAA6567CB, 0xF16C3671, 0xC66B06E7,
    0x9ED41B76, 0xAFD32BE0, 0xF4DA7A5A, 0xC3DD4ACC, 0x99B9DF6F, 0xACBEEFF9, 0xF7B7BE43, 0xC0B08ED5,
    0x96D6A3E8, 0xBFD1937E, 0xE4D8C2C4, 0xD3DFF252, 0x89BB67F1, 0xBCBC5767, 0xE7B506DD, 0xD0B2364B,
    0x880D2BDA, 0xB90A1B4C, 0xE2034AF6, 0xD5047A60, 0x8F60EFC3, 0xBA67DF55, 0xE16E8EEF, 0xD669BE79,
    0x8B61B38C, 0xB266831A, 0xE96FD2A0, 0xDE68E236, 0x840C7795, 0xB10B4703, 0xEA0216B9, 0xDD05262F,
    0x85BA3BBE, 0xB4BD0B28, 0xEFB45A92, 0xD8B36A04, 0x82D7FFA7, 0xB7D0CF31, 0xECD99E8B, 0xDBDEAE1D,
    0x9B64C2B0, 0x9263F226, 0xC96AA39C, 0xFE6D930A, 0xA40906A9, 0x910E363F, 0xCA076785, 0xFD005713,
    0xA5BF4A82, 0x94B87A14, 0xCFB12BAE, 0xF8B61B38, 0xA2D28E9B, 0x97D5BE0D, 0xCCDCEFB7, 0xFBDBDF21,
    0xA6D3D2D4, 0x9FD4E242, 0xC4DDB3F8, 0xF3DA836E, 0xA9BE16CD, 0x9CB9265B, 0xC7B077E1, 0xF0B74777,
    0xA8085AE6, 0x990F6A70, 0xC2063BCA, 0xF5010B5C, 0xAF659EFF, 0x9A62AE69, 0xC16BFFD3, 0xF66CCF45,
    0xA00AE278, 0x890DD2EE, 0xD2048354, 0xE503B3C2, 0xBF672661, 0x8A6016F7, 0xD169474D, 0xE66E77DB,
    0xBED16A4A, 0x8FD65ADC, 0xD4DF0B66, 0xE3D83BF0, 0xB9BCAE53, 0x8CBB9EC5, 0xD7B2CF7F, 0xE0B5FFE9,
    0xBDBDF21C, 0x84BAC28A, 0xDFB39330, 0xE8B4A3A6, 0xB2D03605, 0x87D70693, 0xDCDE5729, 0xEBD967BF,
    0xB3667A2E, 0x82614AB8, 0xD9681B02, 0xEE6F2B94, 0xB40BBE37, 0x810C8EA1, 0xDA05DF1B, 0xED02EF8D,
)


def compute_gc_chao_checksum(payload: bytes | bytearray, sum_off: int) -> int:
    """Compute the Sega GameCube SA2B/SADX Chao Garden 32-bit checksum."""
    z = bytearray(payload)
    for k in (*_GC_SUM_AT, _GC_SUM_PAD):
        z[GC_DATA_BASE + sum_off + k] = 0
    v = 0x6368616F  # "chao"
    end = GC_DATA_BASE + 0xC820 + sum_off
    for b in z[GC_DATA_BASE:end]:
        v = _GC_CHAO_CRC_TABLE[(b ^ v) & 0xFF] ^ (v >> 8)
    return (0x686F6765 ^ v) & 0xFFFFFFFF  # "hoge"


def read_gc_chao_checksum(payload: bytes | bytearray, sum_off: int) -> int:
    """Read the 4 interleaved checksum bytes from a GameCube Chao Garden payload."""
    return sum(payload[GC_DATA_BASE + sum_off + _GC_SUM_AT[i]] << (8 * i) for i in range(4))


def fix_gc_chao_checksum(payload: bytearray, sum_off: int) -> None:
    """Recalculate and store the Sega GameCube SA2B/SADX Chao Garden checksum in place."""
    val = compute_gc_chao_checksum(payload, sum_off)
    for i, k in enumerate(_GC_SUM_AT):
        payload[GC_DATA_BASE + sum_off + k] = (val >> (8 * i)) & 0xFF


def detect_gc_variant(raw: bytes) -> tuple[str, int, int, int]:
    """Identify a GameCube .gci, .gcs, Datel .sav, or raw 64 KiB Chao Garden save.

    Returns (variant_name, header_size, sum_off, slots_base).
    variant_name is 'gc-sa2b' or 'gc-sadx'.
    """
    gci_base: int | None = None
    if raw.startswith(GCS_HEADER_PREFIX):
        gci_base = GCS_GCI_OFFSET
        hdr = GCS_GCI_OFFSET + GCI_HEADER_SIZE
    elif raw.startswith(DATEL_HEADER_PREFIX):
        gci_base = DATEL_GCI_OFFSET
        hdr = DATEL_GCI_OFFSET + GCI_HEADER_SIZE
    elif len(raw) == GCI_TOTAL_SIZE or (
        len(raw) >= 0x40 and (b"SONIC2B" in raw[8:40] or b"SONICADVENTURE" in raw[8:40])
    ):
        gci_base = 0
        hdr = GCI_HEADER_SIZE
    elif len(raw) == GCI_PAYLOAD_SIZE:
        hdr = 0
    else:
        raise ValueError(f"Expected 65600-byte .gci or 65536-byte Chao Garden file, got {len(raw)} bytes.")

    if gci_base is not None and len(raw) >= gci_base + GCI_HEADER_SIZE:
        fname = raw[gci_base + 8 : gci_base + 40].split(b"\x00")[0].decode("ascii", errors="ignore")
        if len(raw) != hdr + GCI_PAYLOAD_SIZE:
            if "SONIC2B__S" in fname or (fname.startswith("SONIC2B") and "ALF" not in fname):
                raise ValueError(
                    f"'{fname}' is a Sonic Adventure 2: Battle Main Story save, not a Chao Garden save. "
                    "In Dolphin's Memory Card Manager, export the 64 KiB 'SONIC2B__ALF' Chao Garden file as .gci instead."
                )
            raise ValueError(
                "Expected a 64 KiB GameCube Chao Garden file (SONIC2B__ALF or SONICADVENTURE_DX_CHAOGARDEN), "
                f"got '{fname or 'unknown'}' ({len(raw):,} bytes)."
            )
        payload = raw[hdr : hdr + GCI_PAYLOAD_SIZE]
        if "SONIC2B" in fname:
            return "gc-sa2b", hdr, GC_SA2B_SUM_OFF, GC_SA2B_SLOTS_BASE
        if "CHAOGARDEN" in fname or "SONICADVENTURE_DX" in fname:
            return "gc-sadx", hdr, GC_SADX_SUM_OFF, GC_SADX_SLOTS_BASE
    elif len(raw) == hdr + GCI_PAYLOAD_SIZE:
        payload = raw[hdr : hdr + GCI_PAYLOAD_SIZE]
    else:
        raise ValueError(f"Expected 65600-byte .gci or 65536-byte Chao Garden file, got {len(raw)} bytes.")

    if compute_gc_chao_checksum(payload, GC_SA2B_SUM_OFF) == read_gc_chao_checksum(payload, GC_SA2B_SUM_OFF):
        return "gc-sa2b", hdr, GC_SA2B_SUM_OFF, GC_SA2B_SLOTS_BASE
    if compute_gc_chao_checksum(payload, GC_SADX_SUM_OFF) == read_gc_chao_checksum(payload, GC_SADX_SUM_OFF):
        return "gc-sadx", hdr, GC_SADX_SUM_OFF, GC_SADX_SLOTS_BASE
    raise ValueError("Unrecognized GameCube Chao Garden file (neither SA2B nor SADX checksum matched).")


def verify_gc_gci_checksum(raw: bytes) -> bool:
    """Return True if the GameCube .gci file has a valid SA2B or SADX Chao checksum."""
    try:
        _, hdr, sum_off, _ = detect_gc_variant(raw)
        payload = raw[hdr:]
        return compute_gc_chao_checksum(payload, sum_off) == read_gc_chao_checksum(payload, sum_off)
    except ValueError:
        return False


def read_gc_chao_slots(path_or_bytes: Path | bytes) -> tuple[str, list[tuple[int, CanonicalChao]]]:
    """Read all occupied (slot_index, CanonicalChao) entries from a GameCube SA2B or SADX .gci."""
    raw = path_or_bytes.read_bytes() if isinstance(path_or_bytes, Path) else path_or_bytes
    variant, hdr, _, slots_base = detect_gc_variant(raw)
    payload = raw[hdr:]
    origin = "GC_SA2B" if variant == "gc-sa2b" else "GC_SADX"
    found: list[tuple[int, CanonicalChao]] = []
    for i in range(GC_SLOT_COUNT):
        off = slots_base + i * GC_SLOT_SIZE
        chao = parse_sa2b_chao_block(payload[off : off + GC_SLOT_SIZE], origin=origin)
        if chao is not None:
            found.append((i, chao))
    return variant, found


def detect_gc_unlocked_gardens(raw: bytes) -> set[int]:
    """Return the set of GameCube SA2B (0x01..0x03) or SADX (0x04..0x06) unlocked gardens."""
    variant, hdr, _, slots_base = detect_gc_variant(raw)
    payload = raw[hdr:]
    if variant == "gc-sa2b":
        unlocked: set[int] = {0x01}
        valid = (0x01, 0x02, 0x03)
        flags = struct.unpack_from(">I", payload, 0x304C)[0]
        if flags & 0x10:
            unlocked.add(0x02)
        if flags & 0x40:
            unlocked.add(0x03)
    else:
        unlocked = {0x04}
        valid = (0x04, 0x05, 0x06)
    for i in range(GC_SLOT_COUNT):
        off = slots_base + i * GC_SLOT_SIZE
        chao_type = payload[off + 0x80]
        garden = payload[off + 0x81]
        init_flag = payload[off + 0x84]
        if chao_type != 0x00 and init_flag == 0xFF and garden in valid:
            unlocked.add(garden)
    return unlocked


def patch_gc_chao_slot(
    donor_raw: bytes,
    chao: CanonicalChao,
    slot_index: int | None = None,
) -> tuple[bytes, int, str]:
    """Inject a CanonicalChao into a GameCube SA2B/SADX .gci and fix its checksum."""
    variant, hdr, sum_off, slots_base = detect_gc_variant(donor_raw)
    out = bytearray(donor_raw)
    payload = bytearray(out[hdr:])

    if slot_index is None:
        for i in range(GC_SLOT_COUNT):
            off = slots_base + i * GC_SLOT_SIZE
            if payload[off + 0x80] == 0x00:
                slot_index = i
                break
        if slot_index is None:
            raise ValueError("All 24 GameCube Chao slots are occupied; specify --dest-slot.")
    if not (0 <= slot_index < GC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")

    off = slots_base + slot_index * GC_SLOT_SIZE
    old_block = bytes(payload[off : off + GC_SLOT_SIZE])
    was_empty = old_block[0x80] == 0x00
    patched = bytearray(patch_sa2b_chao_block(old_block, chao))

    patched[0x81] = normalize_garden_for_target(chao.garden, variant)

    # Stamp this garden's ID so SA2B/SADX recognizes the Chao as home here
    gid_off = 0x3044 if variant == "gc-sa2b" else 0x3040
    patched[0x90:0x94] = payload[gid_off : gid_off + 4]
    patched[0x94:0x98] = b"\x00\x00\x00\x00"
    if patched[0x98:0x9C] == b"\x00\x00\x00\x00":
        struct.pack_into(">I", patched, 0x98, 0x6E000001 + slot_index)

    if variant == "gc-sadx" and was_empty:
        patched[0x4E4:0x4EC] = b"\xFF" * 8
        if not chao.is_egg:
            struct.pack_into(">I", patched, 0x4DC, 0xFF)

    payload[off : off + GC_SLOT_SIZE] = patched
    fix_gc_chao_checksum(payload, sum_off)
    out[hdr:] = payload
    return bytes(out), slot_index, variant


def is_gc_sa2b_slot_in_kindergarten(raw: bytes, slot_index: int) -> bool:
    """Return True if the specified GameCube SA2B slot appears enrolled in Kindergarten."""
    if not (0 <= slot_index < GC_SLOT_COUNT):
        return False
    try:
        variant, hdr, _, slots_base = detect_gc_variant(raw)
    except ValueError:
        return False
    if variant != "gc-sa2b":
        return False
    payload = raw[hdr:]
    off = slots_base + slot_index * GC_SLOT_SIZE
    slot = payload[off : off + GC_SLOT_SIZE]
    if slot[0x80] == 0x00:
        return False
    if slot[0x81] == 0x09:
        return True
    uid = slot[0x98:0x9C]
    if any(uid) and uid in payload[0x3058:GC_SA2B_SLOTS_BASE]:
        return True
    return False


def clear_gc_chao_slot(raw: bytes, slot_index: int) -> bytes:
    """Clear a Chao slot in a GameCube SA2B/SADX .gci and fix its checksum (Move semantics)."""
    _, hdr, sum_off, slots_base = detect_gc_variant(raw)
    if not (0 <= slot_index < GC_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")
    out = bytearray(raw)
    payload = bytearray(out[hdr:])
    off = slots_base + slot_index * GC_SLOT_SIZE
    payload[off : off + GC_SLOT_SIZE] = b"\x00" * GC_SLOT_SIZE
    fix_gc_chao_checksum(payload, sum_off)
    out[hdr:] = payload
    return bytes(out)
