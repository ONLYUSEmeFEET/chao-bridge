"""Lightweight user preferences and automatic donor discovery for Chao Bridge."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

CONFIG_PATH = Path.home() / ".chao_bridge_config.json"


def _discover_donor(filename: str) -> str:
    """Locate a clean Dreamcast Chao Adventure template automatically if available."""
    pkg_root = Path(__file__).resolve().parent.parent
    candidates = [
        pkg_root / "donors" / filename,
        pkg_root.parent / "sonic-devanced" / "reference" / "chao" / "vmu_capsules" / filename,
        pkg_root.parent / "sonic-devanced" / "reference" / filename,
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return ""


@dataclasses.dataclass
class BridgeConfig:
    recent_files: list[str] = dataclasses.field(default_factory=list)
    last_dir: str = ""
    donor_sa2_vm: str = ""
    donor_sa1_vm: str = ""
    authentic_move: bool = True
    auto_sidecar: bool = True

    def ensure_defaults(self) -> None:
        if not self.donor_sa2_vm or not Path(self.donor_sa2_vm).exists():
            found = _discover_donor("ChaoAdventure2.vms")
            if found:
                self.donor_sa2_vm = found
        if not self.donor_sa1_vm or not Path(self.donor_sa1_vm).exists():
            found = _discover_donor("ChaoAdventure.vms")
            if found:
                self.donor_sa1_vm = found

    def add_recent(self, path: Path) -> None:
        s = str(path.resolve())
        if s in self.recent_files:
            self.recent_files.remove(s)
        self.recent_files.insert(0, s)
        self.recent_files = self.recent_files[:10]
        self.last_dir = str(path.resolve().parent)


def load_config(path: Path = CONFIG_PATH) -> BridgeConfig:
    cfg = BridgeConfig()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.recent_files = [str(p) for p in raw.get("recent_files", []) if isinstance(p, str)][:10]
                cfg.last_dir = str(raw.get("last_dir", ""))
                cfg.donor_sa2_vm = str(raw.get("donor_sa2_vm", ""))
                cfg.donor_sa1_vm = str(raw.get("donor_sa1_vm", ""))
                cfg.authentic_move = bool(raw.get("authentic_move", True))
                cfg.auto_sidecar = bool(raw.get("auto_sidecar", True))
        except Exception:
            pass
    cfg.ensure_defaults()
    return cfg


def save_config(cfg: BridgeConfig, path: Path = CONFIG_PATH) -> None:
    try:
        path.write_text(json.dumps(dataclasses.asdict(cfg), indent=2), encoding="utf-8")
    except Exception:
        pass
