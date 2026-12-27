"""Canonical Chao data model, SA2 text codec, fallback mapping, and JSON sidecar."""

from __future__ import annotations

import dataclasses
import datetime
import json
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Sega SA2 / SA2B / GBA Tiny Chao Garden 1-byte Chao Name Character Table
# Verified against real GBA (.srm/.sps/.xps) and Dreamcast (.bin/.dci/.vms) saves.
# ---------------------------------------------------------------------------

SA2_BYTE_TO_CHAR: dict[int, str] = {
    0x00: "",
    0x01: "!",
    0x02: '"',
    0x03: "#",
    0x04: "$",
    0x05: "%",
    0x06: "&",
    0x07: "'",
    0x08: "(",
    0x09: ")",
    0x0A: "*",
    0x0B: "+",
    0x0C: ",",
    0x0D: "-",
    0x0E: ".",
    0x0F: "/",
    0x1A: ":",
    0x1B: ";",
    0x1C: "<",
    0x1D: "=",
    0x1E: ">",
    0x1F: "?",
    0x20: "@",
    0x3B: "[",
    0x3C: "\\",
    0x3D: "]",
    0x3E: "^",
    0x3F: "_",
    0x40: "`",
    0x5B: "{",
    0x5C: "|",
    0x5D: "}",
    0x5E: "~",
    0x5F: " ",
}
for _i in range(10):
    SA2_BYTE_TO_CHAR[0x10 + _i] = chr(ord("0") + _i)
for _i in range(26):
    SA2_BYTE_TO_CHAR[0x21 + _i] = chr(ord("A") + _i)
for _i in range(26):
    SA2_BYTE_TO_CHAR[0x41 + _i] = chr(ord("a") + _i)

SA2_CHAR_TO_BYTE: dict[str, int] = {
    ch: code for code, ch in SA2_BYTE_TO_CHAR.items() if ch
}


def decode_sa2_name(raw: bytes | bytearray) -> str:
    """Decode a 7-byte Sega SA2/GBA Chao name into a Python string."""
    chars: list[str] = []
    for b in raw[:7]:
        if b == 0x00:
            break
        chars.append(SA2_BYTE_TO_CHAR.get(b, "?"))
    return "".join(chars).rstrip()


def encode_sa2_name(name: str, length: int = 7) -> bytes:
    """Encode an ASCII Chao name into Sega SA2 1-byte encoding, null-padded."""
    out = bytearray(length)
    cleaned = name.strip()[:length]
    for i, ch in enumerate(cleaned):
        out[i] = SA2_CHAR_TO_BYTE.get(ch, SA2_CHAR_TO_BYTE.get(ch.upper(), 0x5F))
    return bytes(out)


# ---------------------------------------------------------------------------
# Chao Type, Garden, and Color Tables
# ---------------------------------------------------------------------------

CHAO_TYPE_NAMES: dict[int, str] = {
    0x00: "Empty",
    0x01: "Egg",
    0x02: "Child",
    0x03: "Good (SA1)",
    0x04: "Bad (SA1)",
    0x05: "Neutral / Normal",
    0x06: "Hero / Normal",
    0x07: "Dark / Normal",
    0x08: "Neutral / Swim",
    0x09: "Hero / Swim",
    0x0A: "Dark / Swim",
    0x0B: "Neutral / Fly",
    0x0C: "Hero / Fly",
    0x0D: "Dark / Fly",
    0x0E: "Neutral / Run",
    0x0F: "Hero / Run",
    0x10: "Dark / Run",
    0x11: "Neutral / Power",
    0x12: "Hero / Power",
    0x13: "Dark / Power",
    0x14: "Neutral / Chaos",
    0x15: "Hero / Chaos",
    0x16: "Dark / Chaos",
    0x17: "Tails",
    0x18: "Knuckles",
    0x19: "Amy",
}

CHAO_COLOR_NAMES: dict[int, str] = {
    0x00: "Normal",
    0x01: "Yellow",
    0x02: "White",
    0x03: "Brown",
    0x04: "Sky Blue",
    0x05: "Pink",
    0x06: "Blue",
    0x07: "Grey",
    0x08: "Green",
    0x09: "Red",
    0x0A: "Lime Green",
    0x0B: "Purple",
    0x0C: "Orange",
    0x0D: "Black",
}

CHAO_JEWEL_NAMES: dict[int, str] = {
    0x00: "None",
    0x01: "Yellow Jewel",
    0x02: "White Jewel",
    0x03: "Pink Jewel",
    0x04: "Blue Jewel",
    0x05: "Grey Jewel",
    0x06: "Green Jewel",
    0x07: "Red Jewel",
    0x08: "Sky Blue Jewel",
    0x09: "Purple Jewel",
    0x0A: "Orange Jewel",
    0x0B: "Black Jewel",
    0x0C: "Gold",
    0x0D: "Silver",
    0x0E: "Ruby",
    0x0F: "Sapphire",
    0x10: "Emerald",
    0x11: "Amethyst",
    0x12: "Aquamarine",
    0x13: "Garnet",
    0x14: "Onyx",
    0x15: "Peridot",
    0x16: "Topaz",
    0x17: "Pearl",
    0x18: "Metal 1",
    0x19: "Metal 2",
    0x1A: "Glass",
}

GRADE_LETTERS = ("E", "D", "C", "B", "A", "S")


def grade_letter(val: int) -> str:
    """Convert numeric grade 0..5 to E..S."""
    if 0 <= val < len(GRADE_LETTERS):
        return GRADE_LETTERS[val]
    return f"?({val})"


# ---------------------------------------------------------------------------
# Canonical Chao Model & Conversion Report
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class CanonicalChao:
    """Platform-neutral Chao representation shared across GBA, Dreamcast, and NGPC.

    Stat levels are stored 0-based internally (0..99). GBA Tiny Chao Garden UI
    displays newborn stats as level 01 (level + 1), while storing 0 internally
    in the save block.
    """

    name: str = "CHAO"
    chao_type: int = 0x02
    garden: int = 0x01
    happiness: int = 0  # -100..+100 (SA2/GBA)
    belly: int = 100  # 0..100
    mood: int = 100  # 0..100

    # Core 5 stats: Swim, Fly, Run, Power, Stamina
    swim_level: int = 0
    fly_level: int = 0
    run_level: int = 0
    power_level: int = 0
    stamina_level: int = 0

    swim_exp: int = 0  # 0..99 progress bar toward next level
    fly_exp: int = 0
    run_exp: int = 0
    power_exp: int = 0
    stamina_exp: int = 0

    swim_points: int = 0
    fly_points: int = 0
    run_points: int = 0
    power_points: int = 0
    stamina_points: int = 0

    swim_grade: int = 0  # 0=E .. 5=S
    fly_grade: int = 0
    run_grade: int = 0
    power_grade: int = 0
    stamina_grade: int = 0

    # Evolution axes & lifespan
    alignment: float = 0.0  # -1.0 (Dark) .. +1.0 (Hero)
    run_power: float = 0.0  # -1.0 (Run)  .. +1.0 (Power)
    swim_fly: float = 0.0  # -1.0 (Swim) .. +1.0 (Fly)
    magnitude: float = 0.0  # 0.0 .. 1.2
    lifespan1: int = 2000
    lifespan2: int = 2000
    reincarnations: int = 0

    # Appearance & genetics
    color: int = 0
    monotone: int = 0
    jewel: int = 0
    shiny: int = 0
    egg_color: int = 0
    hat: int = 0

    # Metadata & optional raw preservation for lossless same-family round-trips
    origin: str = "UNKNOWN"
    extra: dict[str, Any] = dataclasses.field(default_factory=dict)

    def type_name(self) -> str:
        return CHAO_TYPE_NAMES.get(self.chao_type, f"Type 0x{self.chao_type:02X}")

    def color_name(self) -> str:
        base = CHAO_COLOR_NAMES.get(self.color, f"Color 0x{self.color:02X}")
        tags: list[str] = []
        if self.shiny:
            tags.append("Shiny")
        if self.monotone:
            tags.append("Monotone")
        else:
            tags.append("Two-Tone")
        if self.jewel:
            tags.append(CHAO_JEWEL_NAMES.get(self.jewel, f"Jewel 0x{self.jewel:02X}"))
        return f"{base} ({', '.join(tags)})"

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CanonicalChao:
        fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in fields}
        return cls(**filtered)

    def summary_lines(self) -> list[str]:
        return [
            f"Name      : {self.name or '(unnamed)'}  [{self.type_name()}]",
            f"Appearance: {self.color_name()}",
            f"Alignment : {self.alignment:+.2f}  |  Happiness: {self.happiness}  |  Origin: {self.origin}",
            (
                "Stats     : "
                f"SWM Lv{self.swim_level:02d} ({self.swim_points:4d}, {grade_letter(self.swim_grade)})  "
                f"FLY Lv{self.fly_level:02d} ({self.fly_points:4d}, {grade_letter(self.fly_grade)})  "
                f"RUN Lv{self.run_level:02d} ({self.run_points:4d}, {grade_letter(self.run_grade)})  "
                f"POW Lv{self.power_level:02d} ({self.power_points:4d}, {grade_letter(self.power_grade)})  "
                f"STA Lv{self.stamina_level:02d} ({self.stamina_points:4d}, {grade_letter(self.stamina_grade)})"
            ),
        ]


@dataclasses.dataclass
class ConversionReport:
    """Tracks any lossy fallbacks applied during cross-generation conversion."""

    source_format: str
    target_format: str
    warnings: list[str] = dataclasses.field(default_factory=list)
    dropped_traits: dict[str, Any] = dataclasses.field(default_factory=dict)

    def warn(self, message: str, trait_key: str | None = None, original_value: Any = None) -> None:
        self.warnings.append(message)
        if trait_key is not None:
            self.dropped_traits[trait_key] = original_value


def adapt_for_target(chao: CanonicalChao, target: str) -> tuple[CanonicalChao, ConversionReport]:
    """Return a target-safe copy of `chao` plus a ConversionReport of fallbacks."""
    out = dataclasses.replace(chao, extra=dict(chao.extra))
    report = ConversionReport(source_format=chao.origin, target_format=target)

    # Clamp common numeric ranges
    out.swim_level = max(0, min(99, int(out.swim_level)))
    out.fly_level = max(0, min(99, int(out.fly_level)))
    out.run_level = max(0, min(99, int(out.run_level)))
    out.power_level = max(0, min(99, int(out.power_level)))
    out.stamina_level = max(0, min(99, int(out.stamina_level)))
    out.swim_exp = max(0, min(99, int(out.swim_exp)))
    out.fly_exp = max(0, min(99, int(out.fly_exp)))
    out.run_exp = max(0, min(99, int(out.run_exp)))
    out.power_exp = max(0, min(99, int(out.power_exp)))
    out.stamina_exp = max(0, min(99, int(out.stamina_exp)))

    if target in ("dc-sa2-vm", "dc-sa2-alf"):
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) is SA2B/GBA-only; falling back to Neutral / Normal on Dreamcast SA2.",
                "chao_type",
                out.chao_type,
            )
            out.chao_type = 0x05
        if out.jewel > 0x0E:
            report.warn(
                f"Jewel texture ({CHAO_JEWEL_NAMES.get(out.jewel, out.jewel)}) is SA2B-only; clamping to Normal on Dreamcast SA2.",
                "jewel",
                out.jewel,
            )
            out.jewel = 0
        if out.color > 0x0D:
            report.warn(
                f"Color ID 0x{out.color:02X} exceeds Dreamcast SA2 palette; clamping to Normal.",
                "color",
                out.color,
            )
            out.color = 0

    elif target in ("dc-sa1-vm", "dc-sa1-alf"):
        if out.stamina_level > 0 or out.stamina_points > 0:
            report.warn(
                "Dreamcast SA1 has no Stamina stat; Stamina level/points saved to sidecar.",
                "stamina",
                {"level": out.stamina_level, "points": out.stamina_points, "grade": out.stamina_grade},
            )
        if abs(out.alignment) > 0.05:
            report.warn(
                f"Dreamcast SA1 has no Hero/Dark alignment ({out.alignment:+.2f}); saved to sidecar.",
                "alignment",
                out.alignment,
            )
        if any((out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade)):
            report.warn(
                "Dreamcast SA1 does not store SA2 letter grades; grades saved to sidecar.",
                "grades",
                [out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade],
            )
        if out.jewel > 0 or out.color > 0x0D:
            report.warn(
                f"SA2B appearance ({out.color_name()}) simplified for Dreamcast SA1.",
                "appearance",
                {"color": out.color, "jewel": out.jewel, "shiny": out.shiny, "monotone": out.monotone},
            )

    elif target in ("ngpc", "devanced"):
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) has no dedicated NGPC sprite yet; "
                "stored in save record and rendered as Neutral Child until character Chao art is added.",
                "chao_type",
                out.chao_type,
            )
        if out.jewel > 0x0F:
            report.warn(
                f"Jewel ID 0x{out.jewel:02X} exceeds NGPC jewel palette table (0..15); clamping to Normal.",
                "jewel",
                out.jewel,
            )
            out.jewel = 0
        if out.color > 0x0D:
            report.warn(
                f"Color ID 0x{out.color:02X} exceeds NGPC 14-color table; clamping to Normal.",
                "color",
                out.color,
            )
            out.color = 0
        if (
            abs(out.run_power) > 0.05
            or abs(out.swim_fly) > 0.05
            or abs(out.magnitude) > 0.05
            or out.lifespan1 != 2000
            or out.lifespan2 != 2000
        ):
            report.warn(
                "NGPC 128-byte Chao record does not store evolution axes (run_power/swim_fly/magnitude) "
                "or lifespan; saved to sidecar.",
                "evolution_floats",
                {
                    "run_power": out.run_power,
                    "swim_fly": out.swim_fly,
                    "magnitude": out.magnitude,
                    "lifespan1": out.lifespan1,
                    "lifespan2": out.lifespan2,
                },
            )

    elif target == "gc-sadx":
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) may require SADX-compatible donor metadata.",
                "chao_type",
                out.chao_type,
            )
        if out.jewel > 0x0F:
            report.warn(
                f"Jewel ID 0x{out.jewel:02X} exceeds standard SADX jewel table.",
                "jewel",
                out.jewel,
            )

    return out, report


def write_sidecar(
    out_path: Path,
    chao: CanonicalChao,
    report: ConversionReport,
) -> Path:
    """Write a JSON sidecar receipt next to an exported save for lossless round-trips."""
    sidecar_path = out_path.with_suffix(out_path.suffix + ".chao.json")
    payload = {
        "schema": "chao-bridge-sidecar-v1",
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_format": report.source_format,
        "target_format": report.target_format,
        "warnings": report.warnings,
        "dropped_traits": report.dropped_traits,
        "original_chao": chao.to_dict(),
    }
    from .gba_tcg import atomic_write_text

    atomic_write_text(sidecar_path, json.dumps(payload, indent=2), encoding="utf-8")
    return sidecar_path


def apply_sidecar_restore(chao: CanonicalChao, sidecar_path: Path) -> tuple[CanonicalChao, list[str]]:
    """Restore previously dropped traits from a JSON sidecar receipt onto a returning Chao."""
    raw = json.loads(sidecar_path.read_text(encoding="utf-8"))
    dropped = raw.get("dropped_traits", {})
    restored: list[str] = []
    out = dataclasses.replace(chao, extra=dict(chao.extra))

    if "chao_type" in dropped:
        out.chao_type = int(dropped["chao_type"])
        restored.append(f"chao_type -> {out.type_name()}")
    if "jewel" in dropped:
        out.jewel = int(dropped["jewel"])
        restored.append(f"jewel -> {CHAO_JEWEL_NAMES.get(out.jewel, out.jewel)}")
    if "color" in dropped:
        out.color = int(dropped["color"])
        restored.append(f"color -> {CHAO_COLOR_NAMES.get(out.color, out.color)}")
    if "alignment" in dropped:
        out.alignment = float(dropped["alignment"])
        restored.append(f"alignment -> {out.alignment:+.2f}")
    if "grades" in dropped and len(dropped["grades"]) == 5:
        out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade = [
            int(g) for g in dropped["grades"]
        ]
        restored.append("grades restored")
    if "stamina" in dropped and isinstance(dropped["stamina"], dict):
        st = dropped["stamina"]
        out.stamina_level = int(st.get("level", out.stamina_level))
        out.stamina_points = int(st.get("points", out.stamina_points))
        out.stamina_grade = int(st.get("grade", out.stamina_grade))
        restored.append("stamina restored")
    if "appearance" in dropped and isinstance(dropped["appearance"], dict):
        ap = dropped["appearance"]
        out.color = int(ap.get("color", out.color))
        out.jewel = int(ap.get("jewel", out.jewel))
        out.shiny = int(ap.get("shiny", out.shiny))
        out.monotone = int(ap.get("monotone", out.monotone))
        restored.append("appearance restored")

    return out, restored
