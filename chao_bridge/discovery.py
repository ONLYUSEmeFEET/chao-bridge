"""Automatic emulator save discovery using strict binary magic and size checks."""

from __future__ import annotations

import dataclasses
import os
import platform
import re
from pathlib import Path

from .gba_tcg import _find_valid_sectors
from .gc_chao import DATEL_HEADER_PREFIX, GCS_HEADER_PREFIX, detect_gc_variant
from .ngpc_tcg import find_latest_ngpc_record, find_latest_tcg2_record
from .pc_chao import is_pc_sa2_save, is_pc_sadx_save
from .vmu_fs import VMU_IMAGE_SIZE

_MAX_SCAN_BYTES = 4 * 1024 * 1024
_MIN_SCAN_BYTES = 128
_IGNORE_SUFFIXES = (".bak", ".tmp", ".json")


@dataclasses.dataclass
class DiscoveredSave:
    """One emulator save file located by binary signature inspection."""

    path: Path
    kind: str
    friendly_label: str
    emulator: str
    modified_ts: float
    size_bytes: int


def _windows_docs_dirs(home: Path) -> list[Path]:
    """Return all Windows Documents dirs including OneDrive and User Shell Folders."""
    candidates: list[Path] = [home / "Documents", home / "OneDrive" / "Documents"]
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "Personal")
            if isinstance(val, str) and val.strip():
                expanded = Path(os.path.expandvars(val.strip()))
                candidates.insert(0, expanded)
    except Exception:
        pass

    seen: set[Path] = set()
    unique: list[Path] = []
    for p in candidates:
        rp = p.resolve() if p.exists() else p
        if rp not in seen:
            seen.add(rp)
            unique.append(p)
    return unique


def _windows_steam_library_dirs() -> list[Path]:
    """Return Steam library root directories across all drives via libraryfolders.vdf."""
    steam_roots: list[Path] = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            val, _ = winreg.QueryValueEx(key, "SteamPath")
            if isinstance(val, str) and val.strip():
                steam_roots.append(Path(val.strip()))
    except Exception:
        pass
    for fallback in (Path("C:/Program Files (x86)/Steam"), Path("C:/Program Files/Steam")):
        if fallback.exists():
            steam_roots.append(fallback)

    libs: list[Path] = []
    seen: set[Path] = set()
    for sroot in steam_roots:
        for cand in (sroot,):
            rp = cand.resolve() if cand.exists() else cand
            if rp not in seen:
                seen.add(rp)
                libs.append(cand)
        vdf = sroot / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                    raw_path = m.group(1).replace("\\\\", "\\")
                    lp = Path(raw_path)
                    rp = lp.resolve() if lp.exists() else lp
                    if rp not in seen:
                        seen.add(rp)
                        libs.append(lp)
            except Exception:
                pass
    return libs


def _default_scan_roots() -> list[tuple[Path, str]]:
    """Return platform-appropriate default emulator and PC game save directories."""
    roots: list[tuple[Path, str]] = []
    home = Path.home()
    system = platform.system()

    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        localappdata = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        docs_list = _windows_docs_dirs(home)

        # NGPC: ares / NgpCraft
        roots.append((localappdata / "ares" / "Saves", "ares"))
        roots.append((localappdata / "NgpCraft", "NgpCraft"))
        roots.append((appdata / "NgpCraft", "NgpCraft"))

        # GBA: mGBA
        roots.append((appdata / "mGBA", "mGBA"))

        # RetroArch (NGPC / GBA / Flycast)
        roots.append((appdata / "RetroArch" / "saves", "RetroArch"))
        roots.append((Path("C:/RetroArch-Win64/saves"), "RetroArch"))

        # Flycast (Dreamcast VMU)
        roots.append((appdata / "Flycast" / "data", "Flycast"))

        # Steam PC: Sonic Adventure 2 across all Steam libraries (including secondary drives)
        for lib in _windows_steam_library_dirs():
            roots.append((lib / "steamapps" / "common" / "Sonic Adventure 2" / "resource" / "gd_PC" / "SAVEDATA", "Steam (SA2)"))

        # Documents-based dirs (handles OneDrive-redirected Documents too!)
        for docs in docs_list:
            roots.append((docs / "ares" / "Saves", "ares"))
            roots.append((docs / "NgpCraft", "NgpCraft"))
            roots.append((docs / "mGBA", "mGBA"))
            roots.append((docs / "Flycast" / "data", "Flycast"))
            # Steam PC: Sonic Adventure DX
            roots.append((docs / "SEGA" / "Sonic Adventure DX" / "SAVEDATA", "Steam (SADX)"))
            # Dolphin (GameCube)
            base = docs / "Dolphin Emulator" / "GC"
            for region in ("USA", "EUR", "JAP"):
                for card in ("Card A", "Card B"):
                    roots.append((base / region / card, "Dolphin"))
            roots.append((base, "Dolphin"))

        # Dolphin under APPDATA
        base = appdata / "Dolphin Emulator" / "GC"
        for region in ("USA", "EUR", "JAP"):
            for card in ("Card A", "Card B"):
                roots.append((base / region / card, "Dolphin"))
        roots.append((base, "Dolphin"))
    elif system == "Darwin":
        support = home / "Library" / "Application Support"
        docs = home / "Documents"
        roots.extend([
            (support / "ares" / "Saves", "ares"),
            (support / "mGBA", "mGBA"),
            (support / "RetroArch" / "saves", "RetroArch"),
            (support / "Flycast", "Flycast"),
            (docs / "Flycast" / "data", "Flycast"),
        ])
        for region in ("USA", "EUR", "JAP"):
            for card in ("Card A", "Card B"):
                roots.append((support / "Dolphin" / "GC" / region / card, "Dolphin"))
    else:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
        xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
        roots.extend([
            (xdg_data / "ares" / "Saves", "ares"),
            (xdg_data / "mgba", "mGBA"),
            (xdg_cfg / "mgba", "mGBA"),
            (xdg_data / "retroarch" / "saves", "RetroArch"),
            (xdg_cfg / "retroarch" / "saves", "RetroArch"),
            (xdg_data / "flycast", "Flycast"),
            (xdg_cfg / "flycast", "Flycast"),
        ])
        for region in ("USA", "EUR", "JAP"):
            for card in ("Card A", "Card B"):
                roots.append((xdg_data / "dolphin-emu" / "GC" / region / card, "Dolphin"))

    return roots


def _should_skip_name(name: str) -> bool:
    low = name.lower()
    if low.startswith("."):
        return True
    if low.endswith(".chao.json"):
        return True
    if low.endswith(_IGNORE_SUFFIXES):
        return True
    return False


def _is_valid_vmu_image(raw: bytes) -> bool:
    if len(raw) != VMU_IMAGE_SIZE:
        return False
    # Standard Dreamcast VMU root block lives at block 255 (0x1FE00).
    root = raw[0x1FE00:0x1FE10]
    if root == b"\x55" * 16:
        return True
    # Some tools leave slight variations but still contain known Chao/Sonic filenames in dir blocks.
    dir_region = raw[0x1E000:0x1FA00]
    return any(tok in dir_region for tok in (b"SONIC2___ALF", b"SONICADV_ALF", b"ChaoAdventur"))


def classify_save_bytes(raw: bytes) -> tuple[str, str] | None:
    """Classify a save payload strictly by binary magic and size.

    Returns (kind, friendly_label) or None if the payload is not a supported Chao save.
    """
    size = len(raw)
    if size < _MIN_SCAN_BYTES:
        return None

    # 1. Dreamcast 128 KiB VMU image
    if _is_valid_vmu_image(raw):
        return ("dc-vmu", "Dreamcast VMU Image")

    # 2. GameCube .gci / .gcs / Datel .sav (SA2B / SADX)
    if size >= 0x400:
        header_name = raw[0x08:0x1C]
        is_gc_wrapped = raw.startswith((GCS_HEADER_PREFIX, DATEL_HEADER_PREFIX))
        if is_gc_wrapped or b"SONIC2B__ALF" in header_name or b"CHAOGARDEN" in header_name:
            try:
                variant, _, _, _ = detect_gc_variant(raw)
                label = "GameCube SA2B Chao Garden" if variant == "gc-sa2b" else "GameCube SADX Chao Garden"
                return ("gc-gci", label)
            except Exception:
                pass

    # 2b. PC Steam Sonic Adventure DX (51,232 B little-endian Chao Garden .snc)
    if is_pc_sadx_save(raw):
        return ("pc-sadx", "Steam PC - Sonic Adventure DX")

    # 2c. PC Steam Sonic Adventure 2 (65,536 B little-endian SONIC2B__ALF)
    if is_pc_sa2_save(raw):
        return ("pc-sa2", "Steam PC - Sonic Adventure 2")

    # 3. Dreamcast DCI capsule (32-byte header + N * 512-byte VMS payload)
    if size >= 32 + 512 and (size - 32) % 512 == 0 and raw[0] in (0x33, 0xCC):
        fname = raw[4:16]
        if any(tok in fname for tok in (b"CHAO", b"SONIC", b"ALF")):
            return ("dc-dci", "Dreamcast DCI Save")

    # 4. Dreamcast standalone VMS (exclude PC Steam SA2 main-story SONIC2B__S01 24,576 B saves)
    if size >= 0x240 and size % 512 == 0 and not (size == 24576 and raw[:32].startswith(b"SONIC ADVENTURE 2")):
        desc = raw[0x200:0x230] + raw[0x00:0x30]
        if any(tok in desc for tok in (b"CHAO ADV 2", b"CHAO_ADVENTURE", b"SONIC ADVENTURE", b"CHAO GARDEN")):
            return ("dc-vms", "Dreamcast VMS Save")

    # 5. NGPC TCG2 / Sonic Devanced (TCG2 + SNDV or SNDV-only) journaled save
    has_tcg2 = b"TCG2" in raw and find_latest_tcg2_record(raw) is not None
    has_sndv = b"SNDV" in raw and find_latest_ngpc_record(raw) is not None
    if has_tcg2 and has_sndv:
        return ("ngpc", "NGPC Sonic Devanced (TCG2 + SNDV)")
    if has_tcg2:
        return ("ngpc", "NGPC Tiny Chao Garden (TCG2)")
    if has_sndv:
        return ("ngpc", "NGPC Sonic Devanced (SNDV)")

    # 6. GBA Tiny Chao Garden (.sav/.srm/.sps/.xps)
    if size in (65536, 131072) or (65536 <= size <= 200000):
        sectors = _find_valid_sectors(raw, is_snapshot=(size not in (65536, 131072)))
        if sectors:
            magic = sectors[0].magic
            if magic == 0x0817:
                return ("gba", "GBA Sonic Advance (TCG)")
            return ("gba", "GBA Tiny Chao Garden")

    return None


def _iter_candidate_files(root: Path, max_depth: int = 3) -> list[Path]:
    results: list[Path] = []
    if not root.exists() or not root.is_dir():
        return results

    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth and not entry.name.startswith("."):
                                stack.append((Path(entry.path), depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            if not _should_skip_name(entry.name):
                                results.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return results


def discover_saves(
    extra_scan_dirs: list[str] | None = None,
    include_defaults: bool = True,
) -> list[DiscoveredSave]:
    """Scan default emulator folders and optional extra directories for Chao saves."""
    roots: list[tuple[Path, str]] = []
    if include_defaults:
        roots.extend(_default_scan_roots())
    if extra_scan_dirs:
        for d in extra_scan_dirs:
            if d:
                roots.append((Path(d), "Custom"))

    seen: set[str] = set()
    found: list[DiscoveredSave] = []

    for root, emulator in roots:
        for file_path in _iter_candidate_files(root):
            try:
                resolved = str(file_path.resolve())
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)

            try:
                st = file_path.stat()
            except OSError:
                continue
            if st.st_size < _MIN_SCAN_BYTES or st.st_size > _MAX_SCAN_BYTES:
                continue

            try:
                raw = file_path.read_bytes()
            except OSError:
                continue

            classified = classify_save_bytes(raw)
            if classified is None:
                continue
            kind, label = classified
            found.append(
                DiscoveredSave(
                    path=file_path,
                    kind=kind,
                    friendly_label=f"{label} ({file_path.name})",
                    emulator=emulator,
                    modified_ts=st.st_mtime,
                    size_bytes=st.st_size,
                )
            )

    found.sort(key=lambda item: item.modified_ts, reverse=True)
    return found
