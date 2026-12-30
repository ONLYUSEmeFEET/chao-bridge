"""Non-destructive file-lock and running-emulator checks for safe save writes."""

from __future__ import annotations

import csv
import dataclasses
import io
import platform
import subprocess
from pathlib import Path
from typing import Any, Callable, Sequence


@dataclasses.dataclass
class InUseWarning:
    """One potential write conflict detected before modifying a save file."""

    path: Path | None
    reason: str
    process_name: str | None = None


EMULATOR_PROCESSES_BY_KIND: dict[str, set[str]] = {
    "ngpc": {"ares.exe", "ares_ngpc.exe", "ngpcraft.exe", "ngpcraftemulator.exe", "mednafen.exe", "retroarch.exe"},
    "devanced": {"ares.exe", "ares_ngpc.exe", "ngpcraft.exe", "ngpcraftemulator.exe", "mednafen.exe", "retroarch.exe"},
    "gba": {"mgba.exe", "retroarch.exe", "visualboyadvance-m.exe", "vba.exe"},
    "gc-gci": {"dolphin.exe", "retroarch.exe"},
    "gc-sa2b": {"dolphin.exe", "retroarch.exe"},
    "gc-sadx": {"dolphin.exe", "retroarch.exe"},
    "pc-sadx": {"sonic adventure dx.exe", "sonic.exe"},
    "pc-sa2": {"sonic2app.exe"},
    "dc-vmu": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-vms": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-dci": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-sa2-vm": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-sa2-alf": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-sa1-vm": {"flycast.exe", "retroarch.exe", "redream.exe"},
    "dc-sa1-alf": {"flycast.exe", "retroarch.exe", "redream.exe"},
}


def _probe_file_lock(path: Path) -> InUseWarning | None:
    """Non-destructively probe whether `path` is locked by another process."""
    if not path.exists() or not path.is_file():
        return None
    if platform.system() != "Windows":
        return None

    import msvcrt

    try:
        with open(path, "r+b") as fh:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return InUseWarning(
                    path=path,
                    reason=f"File appears locked by another program: {path.name}",
                    process_name=None,
                )
            else:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        return InUseWarning(
            path=path,
            reason=f"File cannot be opened for writing (in use or read-only): {path.name}",
            process_name=None,
        )
    return None


def _default_tasklist_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 5,
        "check": False,
    }
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if create_no_window:
        kwargs["creationflags"] = create_no_window
    return subprocess.run(cmd, **kwargs)


def list_running_processes(
    runner: Callable[[list[str]], Any] | None = None,
) -> list[str]:
    """Return lowercase executable names currently running (Windows tasklist)."""
    if runner is None and platform.system() != "Windows":
        return []

    exec_runner = runner or _default_tasklist_runner
    try:
        res = exec_runner(["tasklist", "/FO", "CSV", "/NH"])
    except (OSError, subprocess.SubprocessError):
        return []

    if isinstance(res, str):
        stdout = res
    else:
        stdout = getattr(res, "stdout", "") or ""

    names: list[str] = []
    reader = csv.reader(io.StringIO(stdout))
    for row in reader:
        if row and row[0].strip():
            names.append(row[0].strip().lower())
    return names


def check_safe_to_write(
    paths_and_kinds: Sequence[tuple[Path | str, str]],
    check_processes: bool = True,
    runner: Callable[[list[str]], Any] | None = None,
) -> list[InUseWarning]:
    """Check target save files for active locks and matching running emulators."""
    warnings: list[InUseWarning] = []
    seen_proc_keys: set[tuple[str, str]] = set()

    running: list[str] = []
    if check_processes:
        running = list_running_processes(runner=runner)

    for raw_path, kind in paths_and_kinds:
        path = Path(raw_path)
        lock_warn = _probe_file_lock(path)
        if lock_warn is not None:
            warnings.append(lock_warn)

        if check_processes and running:
            watch = EMULATOR_PROCESSES_BY_KIND.get(kind.lower(), set())
            for proc in running:
                if proc in watch:
                    key = (kind.lower(), proc)
                    if key not in seen_proc_keys:
                        seen_proc_keys.add(key)
                        warnings.append(
                            InUseWarning(
                                path=path,
                                reason=(
                                    f"Emulator '{proc}' appears to be running for '{kind}' saves. "
                                    f"Close it before writing {path.name}."
                                ),
                                process_name=proc,
                            )
                        )
    return warnings
