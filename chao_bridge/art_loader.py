"""External Chao Bridge art pack discovery, lazy PhotoImage caching, and
clean geometric minimalist fallback rendering (zero external dependencies).
"""

from __future__ import annotations

import json
import os
import sys
import tkinter as tk
from pathlib import Path
from typing import Any

from .model import CanonicalChao

CHAO_SWATCH_HEX: dict[int, str] = {
    0x00: "#7DD3FC",  # Normal
    0x01: "#FDE047",  # Yellow
    0x02: "#F8FAFC",  # White
    0x03: "#A16207",  # Brown
    0x04: "#38BDF8",  # Sky Blue
    0x05: "#F472B6",  # Pink
    0x06: "#3B82F6",  # Blue
    0x07: "#94A3B8",  # Grey
    0x08: "#4ADE80",  # Green
    0x09: "#F87171",  # Red
    0x0A: "#A3E635",  # Lime Green
    0x0B: "#A855F7",  # Purple
    0x0C: "#FB923C",  # Orange
    0x0D: "#334155",  # Black
}


def default_art_pack_dir() -> Path:
    """Return the default per-user external art pack directory."""
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "ChaoBridge" / "art"
    return Path.home() / ".chao_bridge" / "art"


def discover_art_pack_dir(custom_dir: str | Path | None = None) -> Path | None:
    """Find an installed chao-bridge-art pack in priority order.

    Order:
      1) explicit custom_dir (from config.art_pack_dir)
      2) <exe_dir>/art/ (next to sys.executable when frozen, or repo parent)
      3) %APPDATA%\\ChaoBridge\\art\\ (or ~/.chao_bridge/art/)
    """
    candidates: list[Path] = []
    if custom_dir:
        p = Path(str(custom_dir)).expanduser()
        if str(custom_dir).strip():
            candidates.append(p)

    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "art")
    else:
        candidates.append(Path(__file__).resolve().parent.parent / "art")

    candidates.append(default_art_pack_dir())

    for cand in candidates:
        manifest = cand / "manifest.json"
        if cand.is_dir() and manifest.is_file():
            return cand
    return None


class ArtPackLoader:
    """Loads external chao-bridge-art sprite packs lazily with strong Tk image caching."""

    def __init__(self, custom_dir: str | Path | None = None) -> None:
        self.pack_dir: Path | None = None
        self.manifest: dict[str, Any] = {}
        self._frame_cache: dict[tuple[str, int, int], list[tk.PhotoImage]] = {}
        self._all_refs: list[tk.PhotoImage] = []
        self.reload(custom_dir)

    def reload(self, custom_dir: str | Path | None = None) -> bool:
        """Re-scan for an art pack and clear cached PhotoImages."""
        self._frame_cache.clear()
        self._all_refs.clear()
        self.manifest = {}
        self.pack_dir = discover_art_pack_dir(custom_dir)
        if self.pack_dir is None:
            return False
        try:
            raw = json.loads((self.pack_dir / "manifest.json").read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("schema") == "chao-bridge-art-v1":
                self.manifest = raw
                return True
        except Exception:
            self.pack_dir = None
            self.manifest = {}
        return False

    @property
    def is_loaded(self) -> bool:
        return self.pack_dir is not None and bool(self.manifest)

    @property
    def status_text(self) -> str:
        if not self.is_loaded or self.pack_dir is None:
            return "Not installed (using minimalist badges)"
        ver = self.manifest.get("version", "1.0")
        return f"Loaded v{ver} ({self.pack_dir})"

    def get_frames(self, chao: CanonicalChao) -> list[tk.PhotoImage]:
        """Return cached PhotoImage animation frames for a Chao or Egg, or [] if unavailable."""
        if not self.is_loaded or self.pack_dir is None:
            return []

        kind = "egg" if chao.is_egg else "chao"
        raw_color = (chao.egg_color or chao.color) if chao.is_egg else chao.color
        color_id = max(0, min(13, int(raw_color)))
        jewel_id = max(0, int(chao.jewel))
        key = (kind, color_id, jewel_id)
        if key in self._frame_cache:
            return self._frame_cache[key]

        sprites_root = self.manifest.get("sprites", {})
        rel_paths: list[str] = []
        if jewel_id:
            jewel_map = sprites_root.get(f"{kind}_jewel", {})
            rel_paths = jewel_map.get(str(jewel_id)) or []
        if not rel_paths:
            kind_map = sprites_root.get(kind, {})
            rel_paths = kind_map.get(str(color_id)) or kind_map.get("0") or []
        frames: list[tk.PhotoImage] = []
        for rel in rel_paths:
            img_path = self.pack_dir / str(rel)
            if img_path.is_file():
                try:
                    img = tk.PhotoImage(file=str(img_path))
                    frames.append(img)
                    self._all_refs.append(img)
                except tk.TclError:
                    continue

        self._frame_cache[key] = frames
        return frames


def draw_sparkle_overlay(
    canvas: tk.Canvas,
    cx: float,
    cy: float,
    tick: int,
    shiny: bool = False,
    jewel: bool = False,
    radius: float = 34.0,
) -> None:
    """Draw subtle animated glint stars around Shiny or Jewel Chao/Eggs."""
    if not (shiny or jewel):
        return
    points = [(-0.85, -0.55), (0.85, -0.45), (-0.65, 0.55), (0.75, 0.45)]
    count = 4 if shiny else 2
    col = "#FEF08A" if shiny else "#BAE6FD"
    for i in range(count):
        phase = (tick + i * 7) % 24
        if phase > 12:
            continue
        px = cx + points[i][0] * radius
        py = cy + points[i][1] * radius
        sz = 2.0 + (4.0 if phase < 6 else 1.5)
        canvas.create_line(px - sz, py, px + sz, py, fill=col, width=1.5)
        canvas.create_line(px, py - sz, px, py + sz, fill=col, width=1.5)


def draw_minimal_silhouette(
    canvas: tk.Canvas,
    cx: float,
    cy: float,
    chao: CanonicalChao,
    size: int = 88,
    bob_y: float = 0.0,
) -> None:
    """Draw a clean, modern geometric vector badge when no external art pack is installed."""
    r = size * 0.42
    cy_anim = cy + bob_y

    # Alignment ring
    if chao.is_egg:
        ring_col = "#CBD5E1"
    elif chao.alignment >= 0.25:
        ring_col = "#3B82F6"
    elif chao.alignment <= -0.25:
        ring_col = "#EF4444"
    else:
        ring_col = "#22C55E"

    canvas.create_oval(
        cx - r - 6,
        cy - r - 6,
        cx + r + 6,
        cy + r + 6,
        fill="#FFFFFF",
        outline=ring_col,
        width=3,
    )

    color_id = (chao.egg_color or chao.color) if chao.is_egg else chao.color
    fill_hex = CHAO_SWATCH_HEX.get(color_id, "#7DD3FC")
    outline_hex = "#0F172A"

    if chao.is_egg:
        # Smooth geometric oval egg
        erx = r * 0.62
        ery = r * 0.78
        canvas.create_oval(
            cx - erx,
            cy_anim - ery,
            cx + erx,
            cy_anim + ery,
            fill=fill_hex,
            outline=outline_hex,
            width=2,
        )
        # Subtle glossy highlight crescent
        canvas.create_oval(
            cx - erx * 0.55,
            cy_anim - ery * 0.62,
            cx - erx * 0.12,
            cy_anim - ery * 0.18,
            fill="#FFFFFF",
            outline="",
        )
        # Clean decorative band
        canvas.create_line(
            cx - erx + 3,
            cy_anim + ery * 0.12,
            cx + erx - 3,
            cy_anim + ery * 0.12,
            fill="#FFFFFF",
            width=2,
        )
        badge_text = "EGG"
    else:
        # Minimalist rounded Chao silhouette
        hr = r * 0.66
        # Head droplet tip
        canvas.create_polygon(
            cx,
            cy_anim - hr - 8,
            cx - 7,
            cy_anim - hr + 2,
            cx + 7,
            cy_anim - hr + 2,
            fill=fill_hex,
            outline=outline_hex,
            width=2,
        )
        # Rounded head/body
        canvas.create_oval(
            cx - hr,
            cy_anim - hr + 2,
            cx + hr,
            cy_anim + hr - 2,
            fill=fill_hex,
            outline=outline_hex,
            width=2,
        )
        # Clean geometric eyes
        eye_col = "#F8FAFC" if color_id == 0x0D else "#0F172A"
        eye_dx = hr * 0.36
        eye_y = cy_anim - hr * 0.08
        canvas.create_oval(cx - eye_dx - 3, eye_y - 4, cx - eye_dx + 3, eye_y + 4, fill=eye_col, outline="")
        canvas.create_oval(cx + eye_dx - 3, eye_y - 4, cx + eye_dx + 3, eye_y + 4, fill=eye_col, outline="")
        # Soft highlight
        canvas.create_oval(
            cx - hr * 0.55,
            cy_anim - hr * 0.62,
            cx - hr * 0.2,
            cy_anim - hr * 0.36,
            fill="#FFFFFF",
            outline="",
        )
        if chao.alignment >= 0.45:
            badge_text = "HERO"
        elif chao.alignment <= -0.45:
            badge_text = "DARK"
        elif chao.chao_type == 0x02:
            badge_text = "CHILD"
        else:
            badge_text = "CHAO"

    # Shiny sparkle pip (top-right)
    if chao.shiny:
        sx, sy = cx + r * 0.78, cy - r * 0.74
        canvas.create_polygon(
            sx, sy - 6, sx + 2, sy - 2, sx + 6, sy, sx + 2, sy + 2,
            sx, sy + 6, sx - 2, sy + 2, sx - 6, sy, sx - 2, sy - 2,
            fill="#FACC15",
            outline="#B45309",
            width=1,
        )

    # Jewel diamond pip (top-left)
    if chao.jewel:
        jx, jy = cx - r * 0.78, cy - r * 0.74
        canvas.create_polygon(
            jx, jy - 6, jx + 6, jy, jx, jy + 6, jx - 6, jy,
            fill="#38BDF8",
            outline="#0369A1",
            width=1,
        )

    # Bottom subtle form label pill
    canvas.create_rectangle(
        cx - 22,
        cy + r - 6,
        cx + 22,
        cy + r + 9,
        fill=ring_col,
        outline="#FFFFFF",
        width=1,
    )
    canvas.create_text(
        cx,
        cy + r + 1.5,
        text=badge_text,
        fill="#FFFFFF",
        font=("Segoe UI", 7, "bold"),
    )
