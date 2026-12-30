#!/usr/bin/env python3
r"""Standalone developer tool to extract retail GBA Tiny Chao Garden sprites
into an external Chao Bridge art pack (never committed inside chao-bridge/).

Pure Python standard library (zero Pillow dependency).

Key details:
  - Chao frames (24x32 logical, upscaled to 72x96 at scale=3) composite the
    retail circular emotion bubble (tile 2) floating above the Chao's head,
    gently bobbing (0, -1, 0) across the 3 idle frames.
  - Egg entries contain ONE frame each (no flashing between spotted & solid
    egg designs): Normal (color=0) uses the retail spotted egg (tiles 44..47),
    and colored eggs (1..13) use the retail colored egg (tiles 48..51) with
    verified retail EU/SA2 egg palettes (0x1C9AC).
  - Jewel / Metallic variations (0x01..0x1A) are generated with specular
    metallic shading over the authentic GBA Chao and Egg tiles.

Usage:
    python scripts/extract_bridge_sprites.py --oracle ..\build\oracle\sa1eu_tcg.gba --install --scale 3
    python scripts/extract_bridge_sprites.py --oracle path\to\sa1eu_tcg.gba --zip chao-bridge-art.zip
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import zipfile
import zlib
from pathlib import Path
from typing import Sequence

# Verified EU Sonic Advance / SA2 Tiny Chao Garden offsets (palettes are byte-exact in both)
CHAO_PAL_OFFSET = 0x1C7EC      # 14 x 16 BGR555 palettes (448 bytes)
EGG_PAL_OFFSET = 0x1C9AC       # 12 x 16 BGR555 palettes (384 bytes)
CHAO_TILES_OFFSET = 0x1CB2C    # LZ77-compressed 4bpp Chao tile sheet (659 tiles)
UI_OBJ_TILES_OFFSET = 0x1E7BC  # LZ77-compressed 4bpp UI/Object sheet (192 tiles)

# 24x24 Chao frame base tile indices (9 tiles per frame)
CHAO_IDLE_BASES = [56, 65, 74]
CHAO_BALL_TILE = 2  # Retail circular emotion ball tile in chao_tiles
CHAO_BALL_BOB = [0, -1, 0]

# 16x16 Egg tile ranges in UI/Object sheet (2x2 tiles)
EGG_NORM_BASE = 44     # White spotted egg (Normal)
EGG_TWOTONE_BASE = 48  # Solid colored / two-tone egg

# Map canonical SA2/GBA Chao color IDs (0..13) to EU 0x1C7EC palette indices
CANON_COLOR_TO_CHAO_PAL: dict[int, int] = {
    0x00: 0,   # Normal (cyan + yellow tips)
    0x01: 1,   # Yellow
    0x02: 2,   # White
    0x03: 13,  # Brown (closest dark warm retail pal)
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

# Map canonical color IDs (1..11) to EU 0x1C9AC egg palette index (indices 10..15 hold shell colors)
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

# Jewel / Metallic base RGB tints (0x01..0x1A) for authentic glossy rendering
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


def default_install_dir() -> Path:
    """Return the external user art pack directory."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "ChaoBridge" / "art"
    return Path.home() / ".chao_bridge" / "art"


def gba_lz77_decomp(buf: bytes, off: int) -> bytes:
    """Decompress a GBA BIOS SWI 0x11/0x12 LZ77 block (accepts 0x10 or 0x01 tag)."""
    if off < 0 or off + 4 > len(buf):
        raise ValueError(f"LZ77 offset out of range: 0x{off:X}")
    hdr = struct.unpack_from("<I", buf, off)[0]
    tag = hdr & 0xFF
    if tag not in (0x10, 0x01):
        raise ValueError(f"Unexpected LZ77 header byte 0x{tag:02X} at 0x{off:X}")
    dlen = hdr >> 8
    p = off + 4
    out = bytearray()
    while len(out) < dlen:
        if p >= len(buf):
            raise ValueError(f"Truncated LZ77 stream at 0x{off:X}")
        flags = buf[p]
        p += 1
        for bit in range(7, -1, -1):
            if len(out) >= dlen:
                break
            if (flags >> bit) & 1:
                b1, b2 = buf[p], buf[p + 1]
                p += 2
                cnt = (b1 >> 4) + 3
                disp = (((b1 & 0x0F) << 8) | b2) + 1
                if disp > len(out):
                    raise ValueError(f"Invalid LZ77 back-reference disp={disp} at 0x{off:X}")
                for _ in range(cnt):
                    if len(out) >= dlen:
                        break
                    out.append(out[-disp])
            else:
                out.append(buf[p])
                p += 1
    return bytes(out)


def bgr555_to_rgba(color: int, transparent: bool = False) -> tuple[int, int, int, int]:
    """Convert a 15-bit GBA BGR555 color to 8-bit RGBA."""
    if transparent:
        return (0, 0, 0, 0)
    r = (color & 0x1F) * 255 // 31
    g = ((color >> 5) & 0x1F) * 255 // 31
    b = ((color >> 10) & 0x1F) * 255 // 31
    return (r, g, b, 255)


def unpack_palettes_rgba(raw: bytes, count: int) -> list[list[tuple[int, int, int, int]]]:
    """Unpack `count` 16-color BGR555 palettes to RGBA tuples (index 0 transparent)."""
    pals: list[list[tuple[int, int, int, int]]] = []
    for p in range(count):
        vals = struct.unpack_from("<16H", raw, p * 32)
        pals.append([bgr555_to_rgba(v, transparent=(i == 0)) for i, v in enumerate(vals)])
    return pals


def decode_4bpp_tile(tiles_raw: bytes, tile_idx: int) -> list[list[int]]:
    """Decode one 8x8 4bpp tile into an 8x8 matrix of palette indices (0..15)."""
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
    """Build a crisp metallic/jewel RGBA palette preserving outline and eye whites."""
    tr, tg, tb = tint_rgb
    out = list(base_pal)
    for i in range(1, len(out)):
        r, g, b, a = out[i]
        if a == 0:
            continue
        # Keep pure black outline (index 1) and crisp eye white (index 2)
        if i == 1 or (r <= 12 and g <= 12 and b <= 12):
            out[i] = (0, 0, 0, 255)
            continue
        if i == 2 and r >= 240 and g >= 240 and b >= 240:
            out[i] = (255, 255, 255, 255)
            continue
        lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
        # Glossy specular boost near highlights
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
            out[i] = (
                _clamp8(tr * shade),
                _clamp8(tg * shade),
                _clamp8(tb * shade),
                255,
            )
    return out


def _make_colored_egg_pal(
    egg_pals: Sequence[Sequence[tuple[int, int, int, int]]],
    chao_pal: Sequence[tuple[int, int, int, int]],
    color_id: int,
) -> list[tuple[int, int, int, int]]:
    """Return the authentic retail egg palette for `color_id` (1..13)."""
    if color_id == 0:
        return list(egg_pals[0])
    if color_id in CANON_COLOR_TO_EGG_PAL:
        return list(egg_pals[CANON_COLOR_TO_EGG_PAL[color_id]])
    # Brown (3) and Grey (7): copy egg_pals[2] structure and map solid shell ramp 10..15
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


def render_chao_with_ball_rgba(
    tiles_raw: bytes,
    base_tile: int,
    body_pal: Sequence[tuple[int, int, int, int]],
    ball_pal: Sequence[tuple[int, int, int, int]],
    ball_bob_y: int = 0,
    scale: int = 3,
) -> tuple[int, int, bytes]:
    """Composite a 24x24 Chao frame + circular emotion bubble on a 24x32 canvas."""
    w, h = 24, 32
    buf: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (w * h)

    # Emotion bubble (8x8 circular ball, tile 2) floating above head
    _blit_tile(buf, w, h, tiles_raw, CHAO_BALL_TILE, 8, 1 + ball_bob_y, ball_pal)

    # 24x24 Chao body anchored at y=8
    grid = [
        [base_tile + 0, base_tile + 1, base_tile + 4],
        [base_tile + 2, base_tile + 3, base_tile + 5],
        [base_tile + 6, base_tile + 7, base_tile + 8],
    ]
    for gy, row_ids in enumerate(grid):
        for gx, tid in enumerate(row_ids):
            _blit_tile(buf, w, h, tiles_raw, tid, gx * 8, 8 + gy * 8, body_pal)

    return _scale_rgba_buffer(buf, w, h, scale)


def render_egg_rgba(
    tiles_raw: bytes,
    base_tile: int,
    palette: Sequence[tuple[int, int, int, int]],
    scale: int = 3,
) -> tuple[int, int, bytes]:
    """Composite a 16x16 Egg centered vertically in a 24x24 canvas."""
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
    """Encode an RGBA8888 image as a valid PNG using only stdlib zlib + struct."""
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


def build_art_pack(oracle_path: Path, scale: int = 3) -> tuple[dict, dict[str, bytes]]:
    """Extract Chao (+ emotion ball), non-flashing Eggs, and Jewel/Metallic variations."""
    rom = oracle_path.read_bytes()
    chao_pals = unpack_palettes_rgba(rom[CHAO_PAL_OFFSET : CHAO_PAL_OFFSET + 14 * 32], 14)
    egg_pals = unpack_palettes_rgba(rom[EGG_PAL_OFFSET : EGG_PAL_OFFSET + 12 * 32], 12)
    chao_tiles = gba_lz77_decomp(rom, CHAO_TILES_OFFSET)
    ui_obj_tiles = gba_lz77_decomp(rom, UI_OBJ_TILES_OFFSET)

    # Classic bright yellow circular emotion bubble (from Normal Chao palette 0)
    ball_pal = list(chao_pals[0])
    # Ensure emotion ball stands out cleanly in warm yellow/gold
    if len(chao_pals[1]) > 8:
        ball_pal[3] = chao_pals[1][3]
        ball_pal[4] = chao_pals[1][4]
        ball_pal[5] = chao_pals[1][5]
        ball_pal[6] = chao_pals[1][6]
        ball_pal[7] = chao_pals[1][7]

    files: dict[str, bytes] = {}
    chao_manifest: dict[str, list[str]] = {}
    egg_manifest: dict[str, list[str]] = {}
    chao_jewel_manifest: dict[str, list[str]] = {}
    egg_jewel_manifest: dict[str, list[str]] = {}

    for color_id in range(14):
        c_pal = chao_pals[CANON_COLOR_TO_CHAO_PAL.get(color_id, 0)]
        chao_paths: list[str] = []
        for fi, base in enumerate(CHAO_IDLE_BASES):
            w, h, rgba = render_chao_with_ball_rgba(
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

        # ONE crisp frame per Egg color (zero flashing between spotted & solid designs!)
        if color_id == 0:
            e_base = EGG_NORM_BASE
            e_pal = list(egg_pals[0])
        else:
            e_base = EGG_TWOTONE_BASE
            e_pal = _make_colored_egg_pal(egg_pals, c_pal, color_id)
        ew, eh, ergba = render_egg_rgba(ui_obj_tiles, e_base, e_pal, scale=scale)
        egg_rel = f"sprites/egg_{color_id:02d}.png"
        files[egg_rel] = encode_png_rgba(ew, eh, ergba)
        egg_manifest[str(color_id)] = [egg_rel]

    # Jewel / Metallic Chao and Egg variations (0x01..0x1A)
    for jewel_id, (_jname, tint_rgb) in sorted(JEWEL_BASE_RGB.items()):
        j_chao_pal = _make_jewel_palette(chao_pals[0], tint_rgb)
        j_paths: list[str] = []
        for fi, base in enumerate(CHAO_IDLE_BASES):
            w, h, rgba = render_chao_with_ball_rgba(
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
        ew, eh, ergba = render_egg_rgba(ui_obj_tiles, EGG_TWOTONE_BASE, j_egg_pal, scale=scale)
        e_rel = f"sprites/egg_jewel_{jewel_id:02x}.png"
        files[e_rel] = encode_png_rgba(ew, eh, ergba)
        egg_jewel_manifest[str(jewel_id)] = [e_rel]

    manifest = {
        "schema": "chao-bridge-art-v1",
        "version": "1.1.0",
        "scale": scale,
        "source": "sa1eu_tcg.gba",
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


def _is_inside_repo(target: Path) -> bool:
    repo_root = Path(__file__).resolve().parent.parent
    try:
        target.resolve().relative_to(repo_root.resolve())
        return True
    except ValueError:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract external Chao Bridge art pack from retail EU sa1eu_tcg.gba."
    )
    parser.add_argument(
        "--oracle",
        type=Path,
        default=None,
        help="Path to sa1eu_tcg.gba (default: ../build/oracle/sa1eu_tcg.gba).",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="Install directly into %APPDATA%\\ChaoBridge\\art (or ~/.chao_bridge/art).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output folder for extracted art pack (must be outside chao-bridge/).",
    )
    parser.add_argument(
        "--zip",
        type=Path,
        default=None,
        help="Optional output zip file path (must be outside chao-bridge/).",
    )
    parser.add_argument(
        "--scale",
        type=int,
        default=3,
        help="Nearest-neighbor integer upscale factor (default: 3).",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    oracle = args.oracle or (repo_root.parent / "build" / "oracle" / "sa1eu_tcg.gba")
    if not oracle.is_file():
        print(f"ERROR: Oracle binary not found: {oracle}", file=sys.stderr)
        return 1

    if not args.install and args.out is None and args.zip is None:
        print("Specify at least one output: --install, --out <dir>, or --zip <file>.", file=sys.stderr)
        return 1

    if args.out is not None and _is_inside_repo(args.out):
        print(f"ERROR: Refusing to write Sega art PNGs inside chao-bridge/: {args.out}", file=sys.stderr)
        return 1
    if args.zip is not None and _is_inside_repo(args.zip):
        print(f"ERROR: Refusing to write Sega art zip inside chao-bridge/: {args.zip}", file=sys.stderr)
        return 1

    _, files = build_art_pack(oracle, scale=max(1, args.scale))
    png_count = sum(1 for k in files if k.endswith(".png"))

    targets: list[Path] = []
    if args.install:
        targets.append(default_install_dir())
    if args.out is not None:
        targets.append(args.out)

    for dest in targets:
        dest.mkdir(parents=True, exist_ok=True)
        for rel, payload in files.items():
            out_path = dest / rel
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(payload)
        print(f"Installed {png_count} PNG sprites + manifest.json to: {dest}")

    if args.zip is not None:
        args.zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, payload in sorted(files.items()):
                zf.writestr(rel, payload)
        print(f"Wrote {png_count} PNG sprites + manifest.json to zip: {args.zip}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
