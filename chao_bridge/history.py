"""Chao Passport transfer history, trait memory, and undo backup store."""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import platform
import shutil
import uuid
from pathlib import Path
from typing import Any

from .gba_tcg import atomic_write_bytes, atomic_write_text
from .model import CanonicalChao

_HISTORY_SCHEMA = "chao-bridge-history-v1"


def get_data_dir() -> Path:
    """Resolve the persistent Chao Bridge data directory."""
    env_dir = os.environ.get("CHAO_BRIDGE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "ChaoBridge"
    return Path.home() / ".chao_bridge"


def _history_path() -> Path:
    return get_data_dir() / "history.json"


def _backups_dir() -> Path:
    return get_data_dir() / "backups"


def _load_history() -> dict[str, Any]:
    hp = _history_path()
    if hp.exists():
        try:
            raw = json.loads(hp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("schema", _HISTORY_SCHEMA)
                raw.setdefault("transfers", [])
                raw.setdefault("backups", [])
                raw.setdefault("passports", {})
                return raw
        except Exception:
            pass
    return {
        "schema": _HISTORY_SCHEMA,
        "transfers": [],
        "backups": [],
        "passports": {},
    }


def _save_history(data: dict[str, Any]) -> None:
    hp = _history_path()
    hp.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(hp, json.dumps(data, indent=2), encoding="utf-8")


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def chao_fingerprint(chao: CanonicalChao) -> str:
    """Compute a deterministic cross-platform key identifying a Chao or Egg across visits."""
    if chao.is_egg:
        parts = [
            "egg",
            str(chao.egg_color or chao.color),
            str(chao.jewel),
            str(chao.shiny),
            str(chao.monotone),
        ]
    else:
        parts = [
            "chao",
            (chao.name or "").strip().upper(),
            str(chao.color),
            str(chao.jewel),
            str(chao.shiny),
            str(chao.monotone),
            str(chao.swim_level),
            str(chao.fly_level),
            str(chao.run_level),
            str(chao.power_level),
            str(chao.stamina_level),
            str(chao.swim_grade),
            str(chao.fly_grade),
            str(chao.run_grade),
            str(chao.power_grade),
            str(chao.stamina_grade),
        ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:20]


def create_backup_entry(
    source_path: Path,
    dest_path: Path,
    chao_label: str,
    target: str,
    copy_only: bool = False,
) -> dict[str, Any]:
    """Snapshot original source and destination bytes into the undo backup store."""
    bdir = _backups_dir()
    bdir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_id = f"{stamp}_{uuid.uuid4().hex[:8]}"

    src_bak_path: str | None = None
    dst_bak_path: str | None = None

    if source_path.exists() and source_path.is_file():
        dst = bdir / f"{backup_id}.src{source_path.suffix}"
        shutil.copy2(source_path, dst)
        src_bak_path = str(dst)

    if dest_path.exists() and dest_path.is_file():
        dst = bdir / f"{backup_id}.dst{dest_path.suffix}"
        shutil.copy2(dest_path, dst)
        dst_bak_path = str(dst)

    entry: dict[str, Any] = {
        "backup_id": backup_id,
        "timestamp_utc": _utc_now_iso(),
        "chao_label": chao_label,
        "target": target,
        "copy_only": bool(copy_only),
        "orig_source": str(source_path.resolve()),
        "orig_dest": str(dest_path.resolve()),
        "source_backup": src_bak_path,
        "dest_backup": dst_bak_path,
        "undone": False,
    }

    data = _load_history()
    data["backups"].append(entry)
    _save_history(data)
    return entry


def list_backups() -> list[dict[str, Any]]:
    """Return backup entries ordered newest first."""
    data = _load_history()
    return list(reversed(data.get("backups", [])))


def restore_backup(backup_id: str) -> list[str]:
    """Atomically restore the original source and destination bytes for `backup_id`."""
    data = _load_history()
    target_entry: dict[str, Any] | None = None
    for entry in data.get("backups", []):
        if entry.get("backup_id") == backup_id:
            target_entry = entry
            break

    if target_entry is None:
        raise ValueError(f"Backup ID not found: {backup_id}")

    logs: list[str] = []
    src_bak = target_entry.get("source_backup")
    orig_src = target_entry.get("orig_source")
    if src_bak and orig_src:
        bak_path = Path(src_bak)
        if not bak_path.exists():
            raise FileNotFoundError(f"Source backup file missing: {bak_path}")
        atomic_write_bytes(Path(orig_src), bak_path.read_bytes())
        logs.append(f"Restored source: {orig_src}")

    dst_bak = target_entry.get("dest_backup")
    orig_dst = target_entry.get("orig_dest")
    if orig_dst:
        if dst_bak:
            bak_path = Path(dst_bak)
            if not bak_path.exists():
                raise FileNotFoundError(f"Destination backup file missing: {bak_path}")
            atomic_write_bytes(Path(orig_dst), bak_path.read_bytes())
            logs.append(f"Restored destination: {orig_dst}")
        else:
            p = Path(orig_dst)
            if p.exists():
                p.unlink()
                logs.append(f"Removed newly created destination: {orig_dst}")

    target_entry["undone"] = True
    target_entry["undone_utc"] = _utc_now_iso()
    _save_history(data)
    logs.append(f"Marked backup {backup_id} as undone.")
    return logs


def undo_last_transfer() -> list[str]:
    """Restore the most recent non-undone backup entry."""
    for entry in list_backups():
        if not entry.get("undone"):
            return restore_backup(str(entry["backup_id"]))
    raise ValueError("No transfers available to undo.")


def record_transfer(
    chao_before: CanonicalChao,
    chao_after: CanonicalChao,
    source_path: Path,
    dest_path: Path,
    source_kind: str,
    target: str,
    warnings: list[str] | None = None,
    dropped_traits: dict[str, Any] | None = None,
    backup_entry: dict[str, Any] | None = None,
) -> str:
    """Append a transfer receipt and update the Chao Passport record."""
    transfer_id = uuid.uuid4().hex[:12]
    ts = _utc_now_iso()
    fp_before = chao_fingerprint(chao_before)
    fp_after = chao_fingerprint(chao_after)

    visit = {
        "transfer_id": transfer_id,
        "timestamp_utc": ts,
        "source_path": str(source_path),
        "dest_path": str(dest_path),
        "source_kind": source_kind,
        "target": target,
        "display_name": chao_before.display_name(),
        "is_egg": bool(chao_before.is_egg),
        "warnings": list(warnings or []),
        "dropped_traits": dict(dropped_traits or {}),
        "backup_id": backup_entry.get("backup_id") if backup_entry else None,
    }

    data = _load_history()
    data["transfers"].append(
        {
            **visit,
            "fingerprint_before": fp_before,
            "fingerprint_after": fp_after,
        }
    )

    passports = data["passports"]
    for fp in {fp_before, fp_after}:
        record = passports.get(fp)
        if not isinstance(record, dict):
            record = {
                "fingerprint": fp,
                "display_name": chao_before.display_name(),
                "is_egg": bool(chao_before.is_egg),
                "latest_dropped_traits": {},
                "visits": [],
            }
            passports[fp] = record
        record["display_name"] = chao_before.display_name()
        record["is_egg"] = bool(chao_before.is_egg)
        if dropped_traits:
            merged = dict(record.get("latest_dropped_traits", {}))
            merged.update(dropped_traits)
            record["latest_dropped_traits"] = merged
        record["visits"].append(visit)

    _save_history(data)
    return transfer_id


def find_passport_restore(
    chao: CanonicalChao,
    target: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Look up previously saved dropped traits and visit history for a Chao or Egg."""
    data = _load_history()
    fp = chao_fingerprint(chao)
    passports = data.get("passports", {})
    record = passports.get(fp)
    if not isinstance(record, dict):
        return {}, []
    dropped = dict(record.get("latest_dropped_traits", {}))
    visits = list(record.get("visits", []))
    return dropped, visits


def list_passports() -> list[dict[str, Any]]:
    """Return all Chao Passport records sorted by most recent visit."""
    data = _load_history()
    records = list(data.get("passports", {}).values())
    records.sort(
        key=lambda r: r.get("visits", [{}])[-1].get("timestamp_utc", "") if r.get("visits") else "",
        reverse=True,
    )
    return records
