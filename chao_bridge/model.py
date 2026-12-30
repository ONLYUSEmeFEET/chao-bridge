"""Canonical Chao data model, full SA2/GBA text codec, fallback mapping, and JSON sidecar.

Character table verified directly against retail EU Sonic Advance Tiny Chao Garden
font (build/oracle/sa1eu_tcg.gba @ 0x02019FF4) and EU rename grid (@ 0x02018E3C).
"""

from __future__ import annotations

import dataclasses
import datetime
import json
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Sega SA2 / SA2B / GBA Tiny Chao Garden 1-byte Chao Name Character Table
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

# Accented European Latin (0x60..0x9F), verified against EU charset 0x02019FF4
_LATIN_60_9F = (
    # 0x60..0x6F
    "\u00C0\u00C1\u00C2\u00C3\u00C4\u00C5\u00C6\u00C7"
    "\u00C8\u00C9\u00CA\u00CB\u00CC\u00CD\u00CE\u00CF"
    # 0x70..0x7F (0x77 = inverted '?', 0x78 = O-slash)
    "\u00D0\u00D1\u00D2\u00D3\u00D4\u00D5\u00D6\u00BF"
    "\u00D8\u00D9\u00DA\u00DB\u00DC\u00DD\u00DE\u00DF"
    # 0x80..0x8F
    "\u00E0\u00E1\u00E2\u00E3\u00E4\u00E5\u00E6\u00E7"
    "\u00E8\u00E9\u00EA\u00EB\u00EC\u00ED\u00EE\u00EF"
    # 0x90..0x9F (0x97 = inverted '!', 0x98 = o-slash)
    "\u00F0\u00F1\u00F2\u00F3\u00F4\u00F5\u00F6\u00A1"
    "\u00F8\u00F9\u00FA\u00FB\u00FC\u00FD\u00FE\u00FF"
)
for _i, _ch in enumerate(_LATIN_60_9F):
    SA2_BYTE_TO_CHAR[0x60 + _i] = _ch

# Katakana & symbols (0xA0..0xFE), verified against EU charset 0x02019FF4
_KATA_A0_FE = (
    # 0xA0..0xAF
    "\u30A1\u30A2\u30A3\u30A4\u30A5\u30A6\u30A7\u30A8"
    "\u30A9\u30AA\u30AB\u30AC\u30AD\u30AE\u30AF\u30B0"
    # 0xB0..0xBF
    "\u30B1\u30B2\u30B3\u30B4\u30B5\u30B6\u30B7\u30B8"
    "\u30B9\u30BA\u30BB\u30BC\u30BD\u30BE\u30BF\u30C0"
    # 0xC0..0xCF
    "\u30C1\u30C2\u30C3\u30C4\u30C5\u30C6\u30C7\u30C8"
    "\u30C9\u30CA\u30CB\u30CC\u30CD\u30CE\u30CF\u30D0"
    # 0xD0..0xDF
    "\u30D1\u30D2\u30D3\u30D4\u30D5\u30D6\u30D7\u30D8"
    "\u30D9\u30DA\u30DB\u30DC\u30DD\u30DE\u30DF\u30E0"
    # 0xE0..0xEF
    "\u30E1\u30E2\u30E3\u30E4\u30E5\u30E6\u30E7\u30E8"
    "\u30E9\u30EA\u30EB\u30EC\u30ED\u30EE\u30EF\u309B"
    # 0xF0..0xFE
    "\u309C\u30F2\u30F3\u3002\u3001\u30FC\u30FB\u2605"
    "\u2640\u2642\u266A\u2026\u300C\u300D\u30F4"
)
for _i, _ch in enumerate(_KATA_A0_FE):
    SA2_BYTE_TO_CHAR[0xA0 + _i] = _ch

SA2_CHAR_TO_BYTE: dict[str, int] = {}
for _code, _ch in SA2_BYTE_TO_CHAR.items():
    if _ch and _ch not in SA2_CHAR_TO_BYTE:
        SA2_CHAR_TO_BYTE[_ch] = _code


def decode_sa2_name(raw: bytes | bytearray) -> str:
    """Decode a 7-byte Sega SA2/GBA Chao name into a Unicode Python string."""
    chars: list[str] = []
    for b in raw[:7]:
        if b == 0x00:
            break
        chars.append(SA2_BYTE_TO_CHAR.get(b, "?"))
    return "".join(chars).rstrip()


def encode_sa2_name(
    name: str,
    length: int = 7,
    raw_fallback: bytes | bytearray | None = None,
) -> bytes:
    """Encode a Unicode Chao name into Sega SA2 1-byte encoding, null-padded.

    Supports ASCII, accented European Latin (0x60..0x9F), and Japanese katakana
    and symbols (0xA0..0xFE). When `raw_fallback` is supplied and matches the
    decoded string, its exact bytes are returned losslessly.
    """
    if raw_fallback is not None and len(raw_fallback) >= length:
        if decode_sa2_name(raw_fallback[:length]) == name.strip()[:length]:
            return bytes(raw_fallback[:length])
    out = bytearray(length)
    cleaned = name.strip()[:length]
    for i, ch in enumerate(cleaned):
        if ch in SA2_CHAR_TO_BYTE:
            out[i] = SA2_CHAR_TO_BYTE[ch]
        elif ch.upper() in SA2_CHAR_TO_BYTE:
            out[i] = SA2_CHAR_TO_BYTE[ch.upper()]
        else:
            out[i] = 0x5F
    return bytes(out)


def capture_raw_name_bytes(raw: bytes | bytearray, length: int = 7) -> list[int]:
    """Return raw name bytes as a JSON-safe list for lossless round-trip storage."""
    return [int(b) for b in raw[:length]]


# ---------------------------------------------------------------------------
# Chao Type, Garden, Color, Jewel, and Egg Tables
# ---------------------------------------------------------------------------

CHAO_TYPE_EMPTY = 0x00
CHAO_TYPE_EGG = 0x01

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

# Retail GBA Tiny Chao Garden egg IDs at sector[0x059] (verified vs src/v2/tcg_shop.c)
GBA_EGG_ID_NAMES: dict[int, str] = {
    0x00: "Normal Egg",
    0x01: "Normal Egg (Shop)",
    0x02: "Yellow Egg",
    0x03: "White Egg",
    0x04: "Brown Egg",
    0x05: "Sky Blue Egg",
    0x06: "Pink Egg",
    0x07: "Blue Egg",
    0x08: "Grey Egg",
    0x09: "Green Egg",
    0x0A: "Red Egg",
    0x0B: "Lime Green Egg",
    0x0C: "Purple Egg",
    0x0D: "Orange Egg",
    0x0E: "Black Egg",
    0x0F: "Shiny Egg",
}

# Retail SA2B/SADX Jewel / Metallic shell IDs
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

# Closest standard color (0..13) when sending a Jewel Chao/Egg to Dreamcast SA1/SA2
JEWEL_TO_STD_COLOR: dict[int, int] = {
    0x01: 0x01,  # Yellow Jewel -> Yellow
    0x02: 0x02,  # White Jewel -> White
    0x03: 0x05,  # Pink Jewel -> Pink
    0x04: 0x06,  # Blue Jewel -> Blue
    0x05: 0x07,  # Grey Jewel -> Grey
    0x06: 0x08,  # Green Jewel -> Green
    0x07: 0x09,  # Red Jewel -> Red
    0x08: 0x04,  # Sky Blue Jewel -> Sky Blue
    0x09: 0x0B,  # Purple Jewel -> Purple
    0x0A: 0x0C,  # Orange Jewel -> Orange
    0x0B: 0x0D,  # Black Jewel -> Black
    0x0C: 0x01,  # Gold -> Yellow
    0x0D: 0x02,  # Silver -> White
    0x0E: 0x09,  # Ruby -> Red
    0x0F: 0x06,  # Sapphire -> Blue
    0x10: 0x08,  # Emerald -> Green
    0x11: 0x0B,  # Amethyst -> Purple
    0x12: 0x04,  # Aquamarine -> Sky Blue
    0x13: 0x09,  # Garnet -> Red
    0x14: 0x0D,  # Onyx -> Black
    0x15: 0x0A,  # Peridot -> Lime Green
    0x16: 0x0C,  # Topaz -> Orange
    0x17: 0x02,  # Pearl -> White
    0x18: 0x03,  # Metal 1 -> Brown
    0x19: 0x07,  # Metal 2 -> Grey
    0x1A: 0x04,  # Glass -> Sky Blue
}

DC_TARGETS_NO_JEWEL = frozenset({"dc-sa1-vm", "dc-sa1-alf", "dc-sa2-vm", "dc-sa2-alf"})
SA1_TARGETS = frozenset({"dc-sa1-vm", "dc-sa1-alf"})
SA2_DC_TARGETS = frozenset({"dc-sa2-vm", "dc-sa2-alf"})
NGPC_VERBATIM_TARGETS = frozenset({"ngpc", "ngpc-tcg2"})
NGPC_LEGACY_SNDV_TARGETS = frozenset({"devanced", "ngpc-sndv"})

GRADE_LETTERS = ("E", "D", "C", "B", "A", "S")


CHAO_GARDEN_NAMES: dict[int, str] = {
    0x01: "Neutral Garden",
    0x02: "Hero Garden",
    0x03: "Dark Garden",
    0x04: "Station Square Garden",
    0x05: "Egg Carrier Garden",
    0x06: "Mystic Ruins Garden",
    0x07: "Chao Race",
    0x08: "Chao Lobby",
    0x09: "Kindergarten",
}


def garden_name(garden: int) -> str:
    """Return a player-friendly name for a SA2/SA2B or SA1/SADX garden ID."""
    return CHAO_GARDEN_NAMES.get(garden, f"Garden 0x{garden:02X}")


GARDEN_CHOICES_BY_TARGET: dict[str, list[tuple[int, str]]] = {
    "pc-sadx": [(0x04, "Station Square Garden"), (0x05, "Egg Carrier Garden"), (0x06, "Mystic Ruins Garden")],
    "gc-sadx": [(0x04, "Station Square Garden"), (0x05, "Egg Carrier Garden"), (0x06, "Mystic Ruins Garden")],
    "dc-sa1-alf": [(0x04, "Station Square Garden"), (0x05, "Egg Carrier Garden"), (0x06, "Mystic Ruins Garden")],
    "pc-sa2": [(0x01, "Chao Garden (Neutral)"), (0x02, "Hero Garden"), (0x03, "Dark Garden")],
    "gc-sa2b": [(0x01, "Chao Garden (Neutral)"), (0x02, "Hero Garden"), (0x03, "Dark Garden")],
    "dc-sa2-alf": [(0x01, "Chao Garden (Neutral)"), (0x02, "Hero Garden"), (0x03, "Dark Garden")],
    "dc-sa2-vm": [(0x01, "Chao Garden (Neutral)"), (0x02, "Hero Garden"), (0x03, "Dark Garden")],
}


def starter_garden_for_target(target: str) -> int:
    """Return the always-unlocked starter garden ID for a 3-garden target."""
    return 0x04 if target in ("pc-sadx", "gc-sadx", "dc-sa1-alf") else 0x01


def garden_options_for_target(target: str) -> list[tuple[int, str]]:
    """Return ordered (garden_id, label) choices for a 3-garden target."""
    return list(GARDEN_CHOICES_BY_TARGET.get(target, []))


def resolve_dest_garden(
    chao_garden: int,
    target: str,
    dest_garden: int | None = None,
    unlocked_gardens: set[int] | None = None,
) -> tuple[int, str | None]:
    """Resolve the destination garden ID and return an optional user-facing warning/note."""
    options = GARDEN_CHOICES_BY_TARGET.get(target)
    if not options:
        return (chao_garden if chao_garden else 0x01), None

    starter = starter_garden_for_target(target)
    valid_ids = {gid for gid, _ in options}

    if dest_garden is not None:
        chosen = dest_garden if dest_garden in valid_ids else starter
        if unlocked_gardens is not None and chosen not in unlocked_gardens:
            return (
                chosen,
                f"{garden_name(chosen)} does not appear unlocked in this save yet. "
                f"Your Chao will stay hidden there until you unlock {garden_name(chosen)} "
                f"(choose {garden_name(starter)} to see it right away).",
            )
        return chosen, None

    if chao_garden not in valid_ids:
        return (
            starter,
            f"Placed in {garden_name(starter)} (Starter) because "
            f"{garden_name(chao_garden)} belongs to a different game.",
        )
    if unlocked_gardens is not None and chao_garden not in unlocked_gardens:
        return (
            starter,
            f"Moved to {garden_name(starter)} (Starter) because "
            f"{garden_name(chao_garden)} does not appear unlocked in this save yet.",
        )
    return chao_garden, None


def normalize_garden_for_target(garden: int, target: str) -> int:
    """Map garden IDs cleanly between SA2 (0x01-0x03) and SA1/SADX (0x04-0x06)."""
    if target in ("pc-sadx", "gc-sadx", "dc-sa1-alf"):
        return garden if garden in (0x04, 0x05, 0x06) else 0x04
    if target in ("pc-sa2", "gc-sa2b", "dc-sa2-alf", "dc-sa2-vm"):
        return garden if garden in (0x01, 0x02, 0x03) else 0x01
    return garden if garden else 0x01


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
    """Platform-neutral Chao or unhatched Egg representation.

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

    # Evolution axes, age & lifespan
    alignment: float = 0.0  # -1.0 (Dark) .. +1.0 (Hero)
    run_power: float = 0.0  # -1.0 (Run)  .. +1.0 (Power)
    swim_fly: float = 0.0  # -1.0 (Swim) .. +1.0 (Fly)
    magnitude: float = 0.0  # 0.0 .. 1.2
    age: int = 0  # SA2B/SADX +0x88, DC SA2 +0x26
    clock: int = 0  # SA2B/SADX +0x86
    lifespan1: int = 3500
    lifespan2: int = 3500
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

    @property
    def is_egg(self) -> bool:
        """Return True if this record represents an unhatched Chao egg."""
        return self.chao_type == CHAO_TYPE_EGG

    def type_name(self) -> str:
        return CHAO_TYPE_NAMES.get(self.chao_type, f"Type 0x{self.chao_type:02X}")

    def display_name(self) -> str:
        if self.is_egg:
            if self.jewel:
                return f"{CHAO_JEWEL_NAMES.get(self.jewel, f'Jewel 0x{self.jewel:02X}')} Egg"
            col = CHAO_COLOR_NAMES.get(self.egg_color or self.color, "Normal")
            prefix = "Shiny " if self.shiny else ""
            return f"{prefix}{col} Egg"
        return self.name or "(unnamed)"

    def color_name(self) -> str:
        col_id = (self.egg_color or self.color) if self.is_egg else self.color
        base = CHAO_COLOR_NAMES.get(col_id, f"Color 0x{col_id:02X}")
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
        if self.is_egg:
            return [
                f"Name      : {self.display_name()}  [Unhatched Egg]",
                f"Shell     : {self.color_name()}",
                f"Origin    : {self.origin}  |  Garden: {self.garden}",
            ]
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

    # Keep egg color and primary color synchronized on unhatched eggs
    if out.is_egg:
        if out.egg_color == 0 and out.color != 0:
            out.egg_color = out.color
        elif out.color == 0 and out.egg_color != 0:
            out.color = out.egg_color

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

    if target in SA2_DC_TARGETS:
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) is SA2B/GBA-only; falling back to Neutral / Normal on Dreamcast SA2.",
                "chao_type",
                out.chao_type,
            )
            out.chao_type = 0x05
        if out.jewel:
            orig_jewel = out.jewel
            fallback_col = JEWEL_TO_STD_COLOR.get(orig_jewel, out.color if out.color <= 0x0D else 0)
            report.warn(
                f"Dreamcast SA2 does not support Jewel texture "
                f"{CHAO_JEWEL_NAMES.get(orig_jewel, f'0x{orig_jewel:02X}')}; "
                f"mapping to {CHAO_COLOR_NAMES.get(fallback_col, f'Color 0x{fallback_col:02X}')} "
                "(preserved in Passport/sidecar).",
                "jewel",
                orig_jewel,
            )
            report.dropped_traits.setdefault(
                "appearance",
                {
                    "color": out.color,
                    "jewel": orig_jewel,
                    "shiny": out.shiny,
                    "monotone": out.monotone,
                    "egg_color": out.egg_color,
                },
            )
            if out.color != fallback_col:
                report.dropped_traits.setdefault("color", out.color)
            out.jewel = 0
            out.color = fallback_col
            out.egg_color = fallback_col
        elif out.shiny or out.monotone or out.color:
            report.dropped_traits.setdefault(
                "appearance",
                {
                    "color": out.color,
                    "jewel": out.jewel,
                    "shiny": out.shiny,
                    "monotone": out.monotone,
                    "egg_color": out.egg_color,
                },
            )
        if out.color > 0x0D:
            report.warn(
                f"Color ID 0x{out.color:02X} exceeds Dreamcast SA2 palette; clamping to Normal.",
                "color",
                out.color,
            )
            out.color = 0
            if out.is_egg:
                out.egg_color = 0

    elif target in SA1_TARGETS:
        if not out.is_egg and (out.stamina_level > 0 or out.stamina_points > 0):
            report.warn(
                "Dreamcast SA1 has no Stamina stat; Stamina level/points saved to Passport/sidecar.",
                "stamina",
                {"level": out.stamina_level, "points": out.stamina_points, "grade": out.stamina_grade},
            )
        if not out.is_egg and abs(out.alignment) > 0.05:
            report.warn(
                f"Dreamcast SA1 has no Hero/Dark alignment ({out.alignment:+.2f}); saved to Passport/sidecar.",
                "alignment",
                out.alignment,
            )
        if not out.is_egg and any((out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade)):
            report.warn(
                "Dreamcast SA1 does not store SA2 letter grades; grades saved to Passport/sidecar.",
                "grades",
                [out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade],
            )
        if out.jewel:
            orig_jewel = out.jewel
            fallback_col = JEWEL_TO_STD_COLOR.get(orig_jewel, out.color if out.color <= 0x0D else 0)
            report.warn(
                f"Dreamcast SA1 does not support Jewel texture "
                f"{CHAO_JEWEL_NAMES.get(orig_jewel, f'0x{orig_jewel:02X}')}; "
                f"mapping to {CHAO_COLOR_NAMES.get(fallback_col, f'Color 0x{fallback_col:02X}')} "
                "(preserved in Passport/sidecar).",
                "jewel",
                orig_jewel,
            )
            report.dropped_traits.setdefault(
                "appearance",
                {"color": out.color, "jewel": orig_jewel, "shiny": out.shiny, "monotone": out.monotone},
            )
            out.jewel = 0
            out.color = fallback_col
            out.egg_color = fallback_col
        elif out.color > 0x0D or out.shiny or out.monotone:
            report.warn(
                f"SA2B appearance ({out.color_name()}) simplified for Dreamcast SA1 (saved to Passport/sidecar).",
                "appearance",
                {"color": out.color, "jewel": out.jewel, "shiny": out.shiny, "monotone": out.monotone},
            )
            if out.color > 0x0D:
                out.color = 0
                if out.is_egg:
                    out.egg_color = 0

    elif target in NGPC_VERBATIM_TARGETS:
        # Standalone NGPC TCG2 stores the verbatim 0x858 EU GBA sector:
        # active Chao preserves evolution floats, lifespan, grades, full charset, and jewel byte.
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) has no dedicated NGPC sprite yet; "
                "stored verbatim in TCG2 save and rendered as Neutral Child.",
                "chao_type",
                out.chao_type,
            )
        if out.is_egg and (out.jewel or out.shiny or out.monotone or out.egg_color > 0x0E):
            report.warn(
                f"NGPC TCG2 stores eggs as a 1-byte retail GBA egg ID at sector[0x059]; "
                f"extended shell traits ({out.color_name()}) saved to Passport/sidecar.",
                "appearance",
                {"color": out.color, "jewel": out.jewel, "shiny": out.shiny, "monotone": out.monotone, "egg_color": out.egg_color},
            )

    elif target in NGPC_LEGACY_SNDV_TARGETS:
        if out.chao_type in (0x17, 0x18, 0x19):
            report.warn(
                f"Character Chao ({out.type_name()}) has no dedicated NGPC sprite yet; "
                "stored in save record and rendered as Neutral Child.",
                "chao_type",
                out.chao_type,
            )
        if out.jewel > 0x0F:
            report.warn(
                f"Jewel ID 0x{out.jewel:02X} exceeds legacy SNDV jewel table (0..15); clamping to Normal.",
                "jewel",
                out.jewel,
            )
            out.jewel = 0
        if out.color > 0x0D:
            report.warn(
                f"Color ID 0x{out.color:02X} exceeds legacy SNDV 14-color table; clamping to Normal.",
                "color",
                out.color,
            )
            out.color = 0
        if (
            not out.is_egg
            and (
                abs(out.run_power) > 0.05
                or abs(out.swim_fly) > 0.05
                or abs(out.magnitude) > 0.05
                or out.lifespan1 != 3500
                or out.lifespan2 != 3500
                or out.age > 0
                or out.reincarnations > 0
            )
        ):
            report.warn(
                "Legacy SNDV v2/v3 record does not store evolution axes or lifespan; saved to Passport/sidecar.",
                "evolution_floats",
                {
                    "run_power": out.run_power,
                    "swim_fly": out.swim_fly,
                    "magnitude": out.magnitude,
                    "age": out.age,
                    "clock": out.clock,
                    "lifespan1": out.lifespan1,
                    "lifespan2": out.lifespan2,
                    "reincarnations": out.reincarnations,
                },
            )

    elif target == "gba":
        if out.is_egg and (out.jewel or out.shiny or out.monotone or out.egg_color > 0x0E):
            report.warn(
                f"GBA Tiny Chao Garden stores eggs as a 1-byte ID at sector[0x059]; "
                f"extended shell traits ({out.color_name()}) saved to Passport/sidecar.",
                "appearance",
                {"color": out.color, "jewel": out.jewel, "shiny": out.shiny, "monotone": out.monotone, "egg_color": out.egg_color},
            )

    elif target in ("gc-sadx", "pc-sadx"):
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

    if target in ("gc-sadx", "pc-sadx", "gc-sa2b", "pc-sa2", "dc-sa2-alf", "dc-sa2-vm"):
        new_garden = normalize_garden_for_target(out.garden, target)
        if new_garden != out.garden:
            report.warnings.append(
                f"Garden mapped from {garden_name(out.garden)} (0x{out.garden:02X}) "
                f"to {garden_name(new_garden)} (0x{new_garden:02X}) for this game."
            )
            out.garden = new_garden

    return out, report


def apply_dropped_traits(
    chao: CanonicalChao,
    dropped: dict[str, Any],
    target: str | None = None,
) -> tuple[CanonicalChao, list[str]]:
    """Restore previously dropped traits onto a returning Chao/Egg for `target`."""
    restored: list[str] = []
    out = dataclasses.replace(chao, extra=dict(chao.extra))
    no_jewel = target in DC_TARGETS_NO_JEWEL if target else False

    if "chao_type" in dropped and target not in SA2_DC_TARGETS:
        out.chao_type = int(dropped["chao_type"])
        restored.append(f"chao_type -> {out.type_name()}")
    if "jewel" in dropped and not no_jewel:
        out.jewel = int(dropped["jewel"])
        restored.append(f"jewel -> {CHAO_JEWEL_NAMES.get(out.jewel, out.jewel)}")
    if "color" in dropped and not no_jewel:
        out.color = int(dropped["color"])
        if out.is_egg:
            out.egg_color = out.color
        restored.append(f"color -> {CHAO_COLOR_NAMES.get(out.color, out.color)}")
    if "alignment" in dropped and target not in SA1_TARGETS:
        out.alignment = float(dropped["alignment"])
        restored.append(f"alignment -> {out.alignment:+.2f}")
    if "grades" in dropped and len(dropped["grades"]) == 5 and target not in SA1_TARGETS:
        out.swim_grade, out.fly_grade, out.run_grade, out.power_grade, out.stamina_grade = [
            int(g) for g in dropped["grades"]
        ]
        restored.append("grades restored")
    if "stamina" in dropped and isinstance(dropped["stamina"], dict) and target not in SA1_TARGETS:
        st = dropped["stamina"]
        out.stamina_level = int(st.get("level", out.stamina_level))
        out.stamina_points = int(st.get("points", out.stamina_points))
        out.stamina_grade = int(st.get("grade", out.stamina_grade))
        restored.append("stamina restored")
    if "appearance" in dropped and isinstance(dropped["appearance"], dict) and not no_jewel:
        ap = dropped["appearance"]
        out.color = int(ap.get("color", out.color))
        out.jewel = int(ap.get("jewel", out.jewel))
        out.shiny = int(ap.get("shiny", out.shiny))
        out.monotone = int(ap.get("monotone", out.monotone))
        if out.is_egg:
            out.egg_color = int(ap.get("egg_color", out.color))
        restored.append("appearance restored")
    if "evolution_floats" in dropped and isinstance(dropped["evolution_floats"], dict):
        if target not in NGPC_LEGACY_SNDV_TARGETS:
            ef = dropped["evolution_floats"]
            out.run_power = float(ef.get("run_power", out.run_power))
            out.swim_fly = float(ef.get("swim_fly", out.swim_fly))
            out.magnitude = float(ef.get("magnitude", out.magnitude))
            out.age = int(ef.get("age", out.age))
            out.clock = int(ef.get("clock", out.clock))
            out.lifespan1 = int(ef.get("lifespan1", out.lifespan1))
            out.lifespan2 = int(ef.get("lifespan2", out.lifespan2))
            out.reincarnations = int(ef.get("reincarnations", out.reincarnations))
            restored.append("evolution axes restored")

    return out, restored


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


def apply_sidecar_restore(
    chao: CanonicalChao,
    sidecar_path: Path,
    target: str | None = None,
) -> tuple[CanonicalChao, list[str]]:
    """Restore previously dropped traits from a JSON sidecar receipt onto a returning Chao."""
    raw = json.loads(sidecar_path.read_text(encoding="utf-8"))
    dropped = raw.get("dropped_traits", {})
    return apply_dropped_traits(chao, dropped, target=target)
