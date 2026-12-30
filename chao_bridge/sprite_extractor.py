"""Universal pure-stdlib GBA Tiny Chao Garden sprite extractor & art pack importer.

Supports every region and revision of:
  - Sonic Advance (USA / Europe / Japan / Rev 1)
  - Sonic Advance 2 (USA / Europe / Japan)
  - Sonic Pinball Party (USA / Europe / Japan)
  - Sonic Advance + Sonic Pinball Party (2-in-1 combo)
  - Standalone GameCube Tiny Chao Garden multiboot ROMs (SA2B, SADX, PSO)

Locates assets structurally via standard GBA BIOS LZ77 length headers (zero hardcoded
ROM offsets and zero copyrighted bytes stored in source code).
"""

from __future__ import annotations

import json
import os
import posixpath
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any, Sequence

# Standard GBA BIOS LZ77 headers (type 0x10 + uncompressed byte size).
# 659 tiles * 32 B = 0x5260; 192 tiles * 32 B = 0x1800.
CHAO_TILES_BYTE_LEN = 0x5260
UI_OBJ_TILES_BYTE_LEN = 0x1800
CHAO_TILES_LZ_HDR = struct.pack("<I", (CHAO_TILES_BYTE_LEN << 8) | 0x10)
UI_OBJ_TILES_LZ_HDR = struct.pack("<I", (UI_OBJ_TILES_BYTE_LEN << 8) | 0x10)

# 24x24 Chao frame base tile indices (9 tiles per frame)
CHAO_IDLE_BASES = [56, 65, 74]
CHAO_BALL_TILE = 2  # Retail circular emotion ball tile in chao_tiles
CHAO_BALL_BOB = [0, -1, 0]

# 16x16 Egg tile ranges in UI/Object sheet (2x2 tiles)
EGG_NORM_BASE = 44     # White spotted egg (Normal)
EGG_TWOTONE_BASE = 48  # Solid colored / two-tone egg

CANON_COLOR_TO_CHAO_PAL: dict[int, int] = {
    0x00: 0,   # Normal (cyan + yellow tips)
    0x01: 1,   # Yellow
    0x02: 2,   # White
    0x03: 13,  # Brown
    0x04: 7,   # Sky Blue
    0x05: 3,   # Pink
    0x06: 4,   # Blue
    0x07: 12,  # Grey / Silver
    0x08: 5,   # Green
    0x09: 8,   # Red
    0x0A: 10,  # Lime Green
    0x0B: 6,   # Purple
    0x0C: 11,  # Orange
    0x0D: 9,   # Black
}

CANON_COLOR_TO_EGG_PAL: dict[int, int] = {
    0x01: 1,   # Yellow
    0x02: 2,   # White
    0x04: 7,   # Sky Blue
    0x05: 3,   # Pink
    0x06: 4,   # Blue
    0x08: 5,   # Green
    0x09: 8,   # Red
    0x0A: 10,  # Lime Green
    0x0B: 6,   # Purple
    0x0C: 11,  # Orange
    0x0D: 9,   # Black
}

COLOR_NAMES = [
    "Normal",
    "Yellow",
    "White",
    "Brown",
    "Sky Blue",
    "Pink",
    "Blue",
    "Grey",
    "Green",
    "Red",
    "Lime Green",
    "Purple",
    "Orange",
    "Black",
]

JEWEL_BASE_RGB: dict[int, tuple[str, tuple[int, int, int]]] = {
    0x01: ("Yellow Jewel", (250, 204, 21)),
    0x02: ("White Jewel", (241, 245, 249)),
    0x03: ("Pink Jewel", (244, 114, 182)),
    0x04: ("Blue Jewel", (59, 130, 246)),
    0x05: ("Grey Jewel", (148, 163, 184)),
    0x06: ("Green Jewel", (34, 197, 94)),
    0x07: ("Red Jewel", (239, 68, 68)),
    0x08: ("Sky Blue Jewel", (56, 189, 248)),
    0x09: ("Purple Jewel", (168, 85, 247)),
    0x0A: ("Orange Jewel", (251, 146, 60)),
    0x0B: ("Black Jewel", (71, 85, 105)),
    0x0C: ("Gold", (250, 204, 21)),
    0x0D: ("Silver", (203, 213, 225)),
    0x0E: ("Ruby", (225, 29, 72)),
    0x0F: ("Sapphire", (37, 99, 235)),
    0x10: ("Emerald", (16, 185, 129)),
    0x11: ("Amethyst", (147, 51, 234)),
    0x12: ("Aquamarine", (45, 212, 191)),
    0x13: ("Garnet", (185, 28, 28)),
    0x14: ("Onyx", (51, 65, 85)),
    0x15: ("Peridot", (163, 230, 53)),
    0x16: ("Topaz", (245, 158, 11)),
    0x17: ("Pearl", (248, 250, 252)),
    0x18: ("Metal 1", (161, 130, 98)),
    0x19: ("Metal 2", (130, 145, 165)),
    0x1A: ("Glass", (186, 230, 253)),
}


def default_art_pack_dir() -> Path:
    """Return the default per-user external art pack directory."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "ChaoBridge" / "art"
    return Path.home() / ".chao_bridge" / "art"


def _gba_lz77_try(
    buf: bytes,
    off: int,
    expected_len: int | None = None,
    min_len: int = 1,
    max_len: int = 0x50000,
    allow_tag_01: bool = False,
) -> bytes | None:
    """Attempt GBA BIOS SWI 0x11 LZ77 decompression; return None on invalid stream."""
    if off < 0 or off + 4 > len(buf):
        return None
    hdr = struct.unpack_from("<I", buf, off)[0]
    tag = hdr & 0xFF
    if tag != 0x10 and not (allow_tag_01 and tag == 0x01):
        return None
    dlen = hdr >> 8
    if expected_len is not None and dlen != expected_len:
        return None
    if not (min_len <= dlen <= max_len):
        return None
    p = off + 4
    buf_len = len(buf)
    out = bytearray()
    while len(out) < dlen:
        if p >= buf_len:
            return None
        flags = buf[p]
        p += 1
        for bit in range(7, -1, -1):
            if len(out) >= dlen:
                break
            if (flags >> bit) & 1:
                if p + 2 > buf_len:
                    return None
                b1 = buf[p]
                b2 = buf[p + 1]
                p += 2
                cnt = (b1 >> 4) + 3
                disp = (((b1 & 0x0F) << 8) | b2) + 1
                if disp > len(out):
                    return None
                for _ in range(cnt):
                    if len(out) >= dlen:
                        break
                    out.append(out[-disp])
            else:
                if p >= buf_len:
                    return None
                out.append(buf[p])
                p += 1
    return bytes(out)


def _find_assets_in_tcg_image(img: bytes) -> tuple[bytes, bytes, bytes, bytes] | None:
    """Locate (chao_pal_raw, egg_pal_raw, chao_tiles, ui_obj_tiles) inside a TCG image."""
    idx = 0
    while True:
        ct = img.find(CHAO_TILES_LZ_HDR, idx)
        if ct < 0:
            return None
        if ct >= 0x340:
            # Structural check: Normal Chao palette slot 1 is black (0x0000), slot 2 is white (0x7FFF)
            p0 = struct.unpack_from("<16H", img, ct - 0x340)
            if (p0[1] & 0x7FFF) == 0x0000 and (p0[2] & 0x7FFF) == 0x7FFF:
                chao_tiles = _gba_lz77_try(img, ct, expected_len=CHAO_TILES_BYTE_LEN)
                if chao_tiles is not None:
                    ut = img.find(UI_OBJ_TILES_LZ_HDR, ct + 0x1000, min(len(img), ct + 0x4000))
                    if ut >= 0:
                        ui_tiles = _gba_lz77_try(img, ut, expected_len=UI_OBJ_TILES_BYTE_LEN)
                        if ui_tiles is not None:
                            chao_pal_raw = img[ct - 0x340 : ct - 0x180]
                            egg_pal_raw = img[ct - 0x180 : ct]
                            return chao_pal_raw, egg_pal_raw, chao_tiles, ui_tiles
        idx = ct + 1


def _detect_rom_label(rom_bytes: bytes, fallback_name: str = "GBA ROM") -> str:
    """Derive a friendly game label from the standard GBA ROM header at 0xA0..0xB0."""
    if len(rom_bytes) < 0xB0:
        return fallback_name
    code = rom_bytes[0xAC:0xB0].decode("ascii", errors="ignore")
    prefix = code[:3]
    region = {"E": "USA", "P": "Europe", "J": "Japan"}.get(code[3:4], "")
    game_map = {
        "ASO": "Sonic Advance",
        "A2N": "Sonic Advance 2",
        "A3V": "Sonic Pinball Party",
        "BW5": "Sonic Advance + Sonic Pinball Party",
        "GSB": "Tiny Chao Garden Multiboot",
    }
    if prefix in game_map:
        name = game_map[prefix]
        return f"{name} ({region})" if region else name
    if len(rom_bytes) < 512 * 1024:
        return "Tiny Chao Garden Multiboot"
    return fallback_name


def locate_tcg_assets(
    rom_bytes: bytes,
    source_name: str = "GBA ROM",
) -> tuple[bytes, bytes, bytes, bytes, str]:
    """Locate Tiny Chao Garden palettes & tile sheets in ANY Sonic Advance / SA2 / SPP ROM.

    Returns (chao_pal_raw, egg_pal_raw, chao_tiles, ui_obj_tiles, source_label).
    """
    label = _detect_rom_label(rom_bytes, fallback_name=source_name)

    # Path 1: Direct uncompressed multiboot binary (sa1eu_tcg.gba, SA2B/SADX/PSO multiboot)
    direct = _find_assets_in_tcg_image(rom_bytes)
    if direct is not None:
        return (*direct, label)

    # Path 2: Fast full-cartridge scan around embedded CHAO_TILES_LZ_HDR occurrences
    idx = 0
    while True:
        pos = rom_bytes.find(CHAO_TILES_LZ_HDR, idx)
        if pos < 0:
            break
        start_scan = max(0, (pos - 0x38000) & ~3)
        for cand in range(start_scan, pos, 4):
            if rom_bytes[cand] != 0x10:
                continue
            dlen = rom_bytes[cand + 1] | (rom_bytes[cand + 2] << 8) | (rom_bytes[cand + 3] << 16)
            if not (0x18000 <= dlen <= 0x48000):
                continue
            dec = _gba_lz77_try(rom_bytes, cand, min_len=0x18000, max_len=0x48000)
            if dec is not None:
                found = _find_assets_in_tcg_image(dec)
                if found is not None:
                    return (*found, label)
        idx = pos + 1

    # Path 3: Exhaustive fallback for any revision where the inner 4-byte header was LZ-split
    if len(rom_bytes) >= 512 * 1024:
        for cand in range(0, len(rom_bytes) - 16, 4):
            if rom_bytes[cand] != 0x10:
                continue
            dlen = rom_bytes[cand + 1] | (rom_bytes[cand + 2] << 8) | (rom_bytes[cand + 3] << 16)
            if not (0x18000 <= dlen <= 0x48000):
                continue
            dec = _gba_lz77_try(rom_bytes, cand, min_len=0x18000, max_len=0x48000)
            if dec is None or len(dec) < 0x20:
                continue
            # Quick multiboot entry filter: ARM branch + zeroed header padding
            if (struct.unpack_from("<I", dec, 0)[0] >> 24) != 0xEA:
                continue
            if any(b != 0 for b in dec[4:0x20]):
                continue
            found = _find_assets_in_tcg_image(dec)
            if found is not None:
                return (*found, label)

    raise ValueError(
        f"No Tiny Chao Garden sprite assets found in '{source_name}'. "
        "Please select any region/version of Sonic Advance, Sonic Advance 2, "
        "Sonic Pinball Party, Sonic Advance + Sonic Pinball Party, "
        "or a GameCube Tiny Chao Garden multiboot .gba ROM."
    )


def bgr555_to_rgba(color: int, transparent: bool = False) -> tuple[int, int, int, int]:
    if transparent:
        return (0, 0, 0, 0)
    r = (color & 0x1F) * 255 // 31
    g = ((color >> 5) & 0x1F) * 255 // 31
    b = ((color >> 10) & 0x1F) * 255 // 31
    return (r, g, b, 255)


def unpack_palettes_rgba(raw: bytes, count: int) -> list[list[tuple[int, int, int, int]]]:
    pals: list[list[tuple[int, int, int, int]]] = []
    for p in range(count):
        vals = struct.unpack_from("<16H", raw, p * 32)
        pals.append([bgr555_to_rgba(v, transparent=(i == 0)) for i, v in enumerate(vals)])
    return pals


def decode_4bpp_tile(tiles_raw: bytes, tile_idx: int) -> list[list[int]]:
    base = tile_idx * 32
    rows: list[list[int]] = []
    for y in range(8):
        row: list[int] = []
        for x in range(4):
            b = tiles_raw[base + y * 4 + x]
            row.append(b & 0x0F)
            row.append((b >> 4) & 0x0F)
        rows.append(row)
    return rows


def _clamp8(v: float) -> int:
    return max(0, min(255, int(round(v))))


def _make_jewel_palette(
    base_pal: Sequence[tuple[int, int, int, int]],
    tint_rgb: tuple[int, int, int],
) -> list[tuple[int, int, int, int]]:
    tr, tg, tb = tint_rgb
    out = list(base_pal)
    for i in range(1, len(out)):
        r, g, b, a = out[i]
        if a == 0:
            continue
        if i == 1 or (r <= 12 and g <= 12 and b <= 12):
            out[i] = (0, 0, 0, 255)
            continue
        if i == 2 and r >= 240 and g >= 240 and b >= 240:
            out[i] = (255, 255, 255, 255)
            continue
        lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
        if lum > 0.78:
            mix = 0.55
            out[i] = (
                _clamp8(tr * (1.0 - mix) + 255.0 * mix),
                _clamp8(tg * (1.0 - mix) + 255.0 * mix),
                _clamp8(tb * (1.0 - mix) + 255.0 * mix),
                255,
            )
        else:
            shade = 0.32 + lum * 0.92
            out[i] = (_clamp8(tr * shade), _clamp8(tg * shade), _clamp8(tb * shade), 255)
    return out


def _make_colored_egg_pal(
    egg_pals: Sequence[Sequence[tuple[int, int, int, int]]],
    chao_pal: Sequence[tuple[int, int, int, int]],
    color_id: int,
) -> list[tuple[int, int, int, int]]:
    if color_id == 0:
        return list(egg_pals[0])
    if color_id in CANON_COLOR_TO_EGG_PAL:
        return list(egg_pals[CANON_COLOR_TO_EGG_PAL[color_id]])
    out = list(egg_pals[2])
    for dst_idx, src_idx in ((10, 3), (11, 4), (12, 4), (13, 5), (14, 6), (15, 7)):
        if dst_idx < len(out) and src_idx < len(chao_pal):
            out[dst_idx] = chao_pal[src_idx]
    return out


def _scale_rgba_buffer(
    buf: Sequence[tuple[int, int, int, int]],
    w: int,
    h: int,
    scale: int,
) -> tuple[int, int, bytes]:
    if scale <= 1:
        raw = bytearray(w * h * 4)
        for i, (r, g, b, a) in enumerate(buf):
            raw[i * 4 : i * 4 + 4] = bytes((r, g, b, a))
        return w, h, bytes(raw)
    sw, sh = w * scale, h * scale
    raw = bytearray(sw * sh * 4)
    for y in range(h):
        row_bytes = bytearray(sw * 4)
        for x in range(w):
            r, g, b, a = buf[y * w + x]
            px = bytes((r, g, b, a))
            for sx in range(scale):
                pos = (x * scale + sx) * 4
                row_bytes[pos : pos + 4] = px
        for sy in range(scale):
            dst = (y * scale + sy) * sw * 4
            raw[dst : dst + sw * 4] = row_bytes
    return sw, sh, bytes(raw)


def _blit_tile(
    buf: list[tuple[int, int, int, int]],
    canvas_w: int,
    canvas_h: int,
    tiles_raw: bytes,
    tile_idx: int,
    dx: int,
    dy: int,
    palette: Sequence[tuple[int, int, int, int]],
) -> None:
    t_px = decode_4bpp_tile(tiles_raw, tile_idx)
    for ty in range(8):
        py = dy + ty
        if not (0 <= py < canvas_h):
            continue
        for tx in range(8):
            idx = t_px[ty][tx]
            if idx == 0:
                continue
            px = dx + tx
            if 0 <= px < canvas_w:
                buf[py * canvas_w + px] = palette[idx]


def _render_chao_with_ball_rgba(
    tiles_raw: bytes,
    base_tile: int,
    body_pal: Sequence[tuple[int, int, int, int]],
    ball_pal: Sequence[tuple[int, int, int, int]],
    ball_bob_y: int = 0,
    scale: int = 3,
) -> tuple[int, int, bytes]:
    w, h = 24, 32
    buf: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (w * h)
    _blit_tile(buf, w, h, tiles_raw, CHAO_BALL_TILE, 8, 1 + ball_bob_y, ball_pal)
    grid = [
        [base_tile + 0, base_tile + 1, base_tile + 4],
        [base_tile + 2, base_tile + 3, base_tile + 5],
        [base_tile + 6, base_tile + 7, base_tile + 8],
    ]
    for gy, row_ids in enumerate(grid):
        for gx, tid in enumerate(row_ids):
            _blit_tile(buf, w, h, tiles_raw, tid, gx * 8, 8 + gy * 8, body_pal)
    return _scale_rgba_buffer(buf, w, h, scale)


def _render_egg_rgba(
    tiles_raw: bytes,
    base_tile: int,
    palette: Sequence[tuple[int, int, int, int]],
    scale: int = 3,
) -> tuple[int, int, bytes]:
    w, h = 24, 24
    buf: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (w * h)
    grid = [
        [base_tile + 0, base_tile + 1],
        [base_tile + 2, base_tile + 3],
    ]
    for gy, row_ids in enumerate(grid):
        for gx, tid in enumerate(row_ids):
            _blit_tile(buf, w, h, tiles_raw, tid, 4 + gx * 8, 4 + gy * 8, palette)
    return _scale_rgba_buffer(buf, w, h, scale)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    length = struct.pack(">I", len(data))
    crc = struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    return length + chunk_type + data + crc


def encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    stride = width * 4
    scanlines = bytearray(height * (stride + 1))
    for y in range(height):
        dst = y * (stride + 1)
        scanlines[dst] = 0
        src = y * stride
        scanlines[dst + 1 : dst + 1 + stride] = rgba[src : src + stride]
    idat = zlib.compress(bytes(scanlines), level=9)
    return sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def build_art_pack(rom_path: Path, scale: int = 3) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Extract Chao (+ emotion ball), non-flashing Eggs, and Jewel/Metallic sprites."""
    rom_bytes = rom_path.read_bytes()
    chao_pal_raw, egg_pal_raw, chao_tiles, ui_obj_tiles, source_label = locate_tcg_assets(
        rom_bytes, source_name=rom_path.name
    )
    chao_pals = unpack_palettes_rgba(chao_pal_raw, 14)
    egg_pals = unpack_palettes_rgba(egg_pal_raw, 12)

    ball_pal = list(chao_pals[0])
    if len(chao_pals[1]) > 8:
        for i in range(3, 8):
            ball_pal[i] = chao_pals[1][i]

    files: dict[str, bytes] = {}
    chao_manifest: dict[str, list[str]] = {}
    egg_manifest: dict[str, list[str]] = {}
    chao_jewel_manifest: dict[str, list[str]] = {}
    egg_jewel_manifest: dict[str, list[str]] = {}

    scale = max(1, int(scale))
    for color_id in range(14):
        c_pal = chao_pals[CANON_COLOR_TO_CHAO_PAL.get(color_id, 0)]
        chao_paths: list[str] = []
        for fi, base in enumerate(CHAO_IDLE_BASES):
            w, h, rgba = _render_chao_with_ball_rgba(
                chao_tiles,
                base,
                c_pal,
                ball_pal,
                ball_bob_y=CHAO_BALL_BOB[fi],
                scale=scale,
            )
            rel = f"sprites/chao_{color_id:02d}_{fi}.png"
            files[rel] = encode_png_rgba(w, h, rgba)
            chao_paths.append(rel)
        chao_manifest[str(color_id)] = chao_paths

        if color_id == 0:
            e_base = EGG_NORM_BASE
            e_pal = list(egg_pals[0])
        else:
            e_base = EGG_TWOTONE_BASE
            e_pal = _make_colored_egg_pal(egg_pals, c_pal, color_id)
        ew, eh, ergba = _render_egg_rgba(ui_obj_tiles, e_base, e_pal, scale=scale)
        egg_rel = f"sprites/egg_{color_id:02d}.png"
        files[egg_rel] = encode_png_rgba(ew, eh, ergba)
        egg_manifest[str(color_id)] = [egg_rel]

    for jewel_id, (_jname, tint_rgb) in sorted(JEWEL_BASE_RGB.items()):
        j_chao_pal = _make_jewel_palette(chao_pals[0], tint_rgb)
        j_paths: list[str] = []
        for fi, base in enumerate(CHAO_IDLE_BASES):
            w, h, rgba = _render_chao_with_ball_rgba(
                chao_tiles,
                base,
                j_chao_pal,
                ball_pal,
                ball_bob_y=CHAO_BALL_BOB[fi],
                scale=scale,
            )
            rel = f"sprites/chao_jewel_{jewel_id:02x}_{fi}.png"
            files[rel] = encode_png_rgba(w, h, rgba)
            j_paths.append(rel)
        chao_jewel_manifest[str(jewel_id)] = j_paths

        j_egg_pal = _make_jewel_palette(egg_pals[2], tint_rgb)
        ew, eh, ergba = _render_egg_rgba(ui_obj_tiles, EGG_TWOTONE_BASE, j_egg_pal, scale=scale)
        e_rel = f"sprites/egg_jewel_{jewel_id:02x}.png"
        files[e_rel] = encode_png_rgba(ew, eh, ergba)
        egg_jewel_manifest[str(jewel_id)] = [e_rel]

    manifest: dict[str, Any] = {
        "schema": "chao-bridge-art-v1",
        "version": "1.2.0",
        "scale": scale,
        "source": source_label,
        "colors": {str(i): COLOR_NAMES[i] for i in range(14)},
        "jewels": {str(k): v[0] for k, v in sorted(JEWEL_BASE_RGB.items())},
        "sprites": {
            "chao": chao_manifest,
            "egg": egg_manifest,
            "chao_jewel": chao_jewel_manifest,
            "egg_jewel": egg_jewel_manifest,
        },
    }
    files["manifest.json"] = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    return manifest, files


def install_art_pack_from_rom(
    rom_path: Path,
    dest_dir: Path | None = None,
    scale: int = 3,
) -> tuple[Path, int, str]:
    """Extract sprites from any supported GBA ROM and install into `dest_dir`."""
    manifest, files = build_art_pack(rom_path, scale=scale)
    target = dest_dir if dest_dir is not None else default_art_pack_dir()
    target.mkdir(parents=True, exist_ok=True)
    for rel, payload in files.items():
        out_path = target / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
    png_count = sum(1 for k in files if k.endswith(".png"))
    return target, png_count, str(manifest.get("source", rom_path.name))


def export_art_pack_zip(
    rom_path: Path,
    zip_path: Path,
    scale: int = 3,
) -> tuple[int, str]:
    """Extract sprites from any supported GBA ROM and write an external zip archive."""
    manifest, files = build_art_pack(rom_path, scale=scale)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, payload in sorted(files.items()):
            zf.writestr(rel, payload)
    png_count = sum(1 for k in files if k.endswith(".png"))
    return png_count, str(manifest.get("source", rom_path.name))


def _safe_zip_rel_path(member_name: str) -> str:
    """Normalize a zip entry path and reject absolute paths or '..' traversal."""
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise ValueError(f"Unsafe absolute path in art pack zip: {member_name!r}")
    cleaned = posixpath.normpath(norm).lstrip("/")
    if cleaned in ("", "."):
        return ""
    if cleaned == ".." or cleaned.startswith("../") or "/../" in cleaned:
        raise ValueError(f"Unsafe path traversal in art pack zip: {member_name!r}")
    return cleaned


def install_art_pack_from_zip(
    zip_path: Path,
    dest_dir: Path | None = None,
) -> tuple[Path, int]:
    """Validate and install an externally hosted chao-bridge-art.zip into `dest_dir`."""
    target = dest_dir if dest_dir is not None else default_art_pack_dir()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names: list[tuple[zipfile.ZipInfo, str]] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = _safe_zip_rel_path(info.filename)
            if rel:
                names.append((info, rel))

        # Support either root-level manifest.json or single top-level folder wrapping it
        manifest_entry: tuple[zipfile.ZipInfo, str] | None = None
        prefix = ""
        for info, rel in names:
            if rel == "manifest.json":
                manifest_entry = (info, rel)
                prefix = ""
                break
        if manifest_entry is None:
            for info, rel in names:
                parts = rel.split("/")
                if len(parts) == 2 and parts[1] == "manifest.json":
                    manifest_entry = (info, rel)
                    prefix = parts[0] + "/"
                    break
        if manifest_entry is None:
            raise ValueError(
                f"'{zip_path.name}' does not contain a valid chao-bridge-art manifest.json."
            )

        manifest_data = json.loads(zf.read(manifest_entry[0]).decode("utf-8"))
        if not isinstance(manifest_data, dict) or manifest_data.get("schema") != "chao-bridge-art-v1":
            raise ValueError(
                f"'{zip_path.name}' has an unrecognized manifest schema (expected 'chao-bridge-art-v1')."
            )

        target.mkdir(parents=True, exist_ok=True)
        target_resolved = target.resolve()
        png_count = 0
        for info, rel in names:
            if prefix:
                if not rel.startswith(prefix):
                    continue
                sub_rel = rel[len(prefix) :]
            else:
                sub_rel = rel
            sub_rel = _safe_zip_rel_path(sub_rel)
            if not sub_rel:
                continue
            if not (sub_rel == "manifest.json" or sub_rel.lower().endswith(".png")):
                continue
            out_path = (target / sub_rel).resolve()
            out_path.relative_to(target_resolved)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(zf.read(info))
            if sub_rel.lower().endswith(".png"):
                png_count += 1

    if png_count == 0:
        raise ValueError(f"'{zip_path.name}' did not contain any PNG sprite files.")
    return target, png_count
