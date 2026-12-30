#!/usr/bin/env python3
r"""Standalone CLI tool to extract Chao Bridge sprites from any supported GBA ROM.

Supports every region and revision of:
  - Sonic Advance (USA / Europe / Japan / Rev 1)
  - Sonic Advance 2 (USA / Europe / Japan)
  - Sonic Pinball Party (USA / Europe / Japan)
  - Sonic Advance + Sonic Pinball Party (2-in-1 combo)
  - GameCube Tiny Chao Garden multiboot ROMs (SA2B, SADX, PSO, sa1eu_tcg.gba)

Pure Python standard library (zero Pillow dependency).

Usage:
    python scripts/extract_bridge_sprites.py --rom "Sonic Advance (USA).gba" --install
    python scripts/extract_bridge_sprites.py --rom "Sonic Advance 2 (USA).gba" --zip C:\temp\chao-bridge-art.zip
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

_BRIDGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BRIDGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_ROOT))

from chao_bridge.sprite_extractor import (
    build_art_pack,
    default_art_pack_dir,
    export_art_pack_zip,
)


def _is_inside_repo(target: Path) -> bool:
    try:
        target.resolve().relative_to(_BRIDGE_ROOT.resolve())
        return True
    except ValueError:
        return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract external Chao Bridge art pack from any Sonic Advance / SA2 / Pinball Party GBA ROM."
    )
    parser.add_argument(
        "--rom",
        "--oracle",
        dest="rom",
        type=Path,
        default=None,
        help="Path to any supported GBA ROM (default: ../build/oracle/sa1eu_tcg.gba).",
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

    rom_path = args.rom or (_BRIDGE_ROOT.parent / "build" / "oracle" / "sa1eu_tcg.gba")
    if not rom_path.is_file():
        print(f"ERROR: GBA ROM not found: {rom_path}", file=sys.stderr)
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

    try:
        manifest, files = build_art_pack(rom_path, scale=max(1, args.scale))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    png_count = sum(1 for k in files if k.endswith(".png"))
    src_label = manifest.get("source", rom_path.name)

    targets: list[Path] = []
    if args.install:
        targets.append(default_art_pack_dir())
    if args.out is not None:
        targets.append(args.out)

    for dest in targets:
        dest.mkdir(parents=True, exist_ok=True)
        for rel, payload in files.items():
            out_path = dest / rel
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(payload)
        print(f"Installed {png_count} PNG sprites ({src_label}) + manifest.json to: {dest}")

    if args.zip is not None:
        count, label = export_art_pack_zip(rom_path, args.zip, scale=max(1, args.scale))
        print(f"Wrote {count} PNG sprites ({label}) + manifest.json to zip: {args.zip}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
