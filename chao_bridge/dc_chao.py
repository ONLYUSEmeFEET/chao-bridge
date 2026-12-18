"""Dreamcast Sonic Adventure 1 & 2 Chao codecs (VMU Capsules + *_ALF Garden Files).

Verified against real Dreamcast VMU dumps:
  - SA2 VMU Transporter capsule: SONIC2____VM (ChaoAdventure2.vms, 65536B, 128 blocks)
      * 0x0A00..0x0DE7: 0x3E8-byte (1000-byte) little-endian SA2 Chao struct
  - SA2 Garden save: SONIC2___ALF (26624B, 52 blocks, hdr_sz=0x680, data_sz=0x6140)
      * payload + 0x0380 + slot * 0x03E8 (24 slots of 1000 bytes each)
  - SA1 VMU Transporter capsule: SONICADV__VM (ChaoAdventure.vms, 65536B, 128 blocks)
      * Block 127 (0xFE00..0xFFFF): compact SA1 VMU Chao record
  - SA1 Garden save: SONICADV_ALF (14336B, 28 blocks, hdr_sz=0x680, data_sz=0x3180)
      * payload + 0x0180 + slot * 0x0200 (24 slots of 512 bytes each)
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

from .model import CanonicalChao, decode_sa2_name, encode_sa2_name
from .vmu_fs import refresh_vms_data_crc

# Exact 12-character Dreamcast VMU internal filenames (verified on real Flycast VMUs)
VMU_NAME_SA2_VM = "SONIC2____VM"
VMU_NAME_SA2_ALF = "SONIC2___ALF"
VMU_NAME_SA1_VM = "SONICADV__VM"
VMU_NAME_SA1_ALF = "SONICADV_ALF"

SA2_CHAO_SIZE = 0x3E8  # 1000 bytes
SA2_VM_CHAO_OFFSET = 0x0A00
SA2_ALF_HDR_SIZE = 0x680
SA2_ALF_DATA_SIZE = 0x6140
SA2_ALF_SLOTS_OFFSET = 0x0380
SA2_ALF_SLOT_COUNT = 24

SA1_CHAO_SIZE = 0x200  # 512 bytes
SA1_ALF_HDR_SIZE = 0x680
SA1_ALF_DATA_SIZE = 0x3180
SA1_ALF_SLOTS_OFFSET = 0x0180
SA1_ALF_SLOT_COUNT = 24


def _safe_float(val: float, default: float = 0.0) -> float:
    if math.isnan(val) or math.isinf(val) or abs(val) > 10.0:
        return default
    return val


# ---------------------------------------------------------------------------
# Dreamcast Sonic Adventure 2 (0x3E8-byte Little-Endian Chao Struct)
# Shared by SONIC2____VM (0x0A00) and SONIC2___ALF (payload + 0x380 + i*0x3E8)
# ---------------------------------------------------------------------------


def parse_dc_sa2_slot(slot: bytes, origin: str = "DC_SA2") -> CanonicalChao | None:
    """Parse one 1000-byte (0x3E8) Dreamcast SA2 Chao slot."""
    if len(slot) < SA2_CHAO_SIZE:
        raise ValueError(f"Expected {SA2_CHAO_SIZE}-byte SA2 Chao slot, got {len(slot)}.")
    chao_type = slot[0x00]
    if chao_type == 0x00:
        return None

    garden = slot[0x01]
    happiness = struct.unpack_from("<h", slot, 0x02)[0]
    name = decode_sa2_name(slot[0x08:0x0F])

    swim_pts, fly_pts, run_pts, power_pts, stamina_pts = struct.unpack_from("<5H", slot, 0x18)
    swim_lvl, swim_exp = min(99, swim_pts // 100), swim_pts % 100
    fly_lvl, fly_exp = min(99, fly_pts // 100), fly_pts % 100
    run_lvl, run_exp = min(99, run_pts // 100), run_pts % 100
    power_lvl, power_exp = min(99, power_pts // 100), power_pts % 100
    stamina_lvl, stamina_exp = min(99, stamina_pts // 100), stamina_pts % 100

    lifespan1, lifespan2 = struct.unpack_from("<HH", slot, 0x44)
    alignment = _safe_float(struct.unpack_from("<f", slot, 0x58)[0], 0.0)
    run_power = _safe_float(struct.unpack_from("<f", slot, 0x5C)[0], 0.0)
    swim_fly = _safe_float(struct.unpack_from("<f", slot, 0x60)[0], 0.0)
    magnitude = _safe_float(struct.unpack_from("<f", slot, 0x70)[0], 0.0)

    # AL_GENE block sits at +0x380 inside the 0x3E8 Dreamcast SA2 struct
    gene = slot[0x380:0x3B0]
    color = gene[0x06] if len(gene) > 0x0A else 0
    monotone = gene[0x02] if len(gene) > 0x0A else 0
    shiny = gene[0x04] if len(gene) > 0x0A else 0
    swim_grade = min(5, gene[0x0E]) if len(gene) > 0x18 else 0
    fly_grade = min(5, gene[0x10]) if len(gene) > 0x18 else 0
    run_grade = min(5, gene[0x12]) if len(gene) > 0x18 else 0
    power_grade = min(5, gene[0x14]) if len(gene) > 0x18 else 0
    stamina_grade = min(5, gene[0x16]) if len(gene) > 0x18 else 0

    return CanonicalChao(
        name=name,
        chao_type=chao_type,
        garden=garden if garden else 1,
        happiness=max(-100, min(100, happiness)),
        swim_level=swim_lvl,
        fly_level=fly_lvl,
        run_level=run_lvl,
        power_level=power_lvl,
        stamina_level=stamina_lvl,
        swim_exp=swim_exp,
        fly_exp=fly_exp,
        run_exp=run_exp,
        power_exp=power_exp,
        stamina_exp=stamina_exp,
        swim_points=swim_pts,
        fly_points=fly_pts,
        run_points=run_pts,
        power_points=power_pts,
        stamina_points=stamina_pts,
        swim_grade=swim_grade,
        fly_grade=fly_grade,
        run_grade=run_grade,
        power_grade=power_grade,
        stamina_grade=stamina_grade,
        alignment=max(-1.0, min(1.0, alignment)),
        run_power=max(-1.0, min(1.0, run_power)),
        swim_fly=max(-1.0, min(1.0, swim_fly)),
        magnitude=max(0.0, min(1.2, magnitude)),
        lifespan1=lifespan1 or 2000,
        lifespan2=lifespan2 or 2000,
        color=color,
        monotone=monotone,
        shiny=shiny,
        origin=origin,
    )


def patch_dc_sa2_slot(donor_slot: bytes, chao: CanonicalChao) -> bytes:
    """Patch a CanonicalChao into a 1000-byte (0x3E8) Dreamcast SA2 Chao slot."""
    if len(donor_slot) < SA2_CHAO_SIZE:
        buf = bytearray(SA2_CHAO_SIZE)
    else:
        buf = bytearray(donor_slot[:SA2_CHAO_SIZE])

    buf[0x00] = (chao.chao_type if chao.chao_type else 0x02) & 0xFF
    buf[0x01] = (chao.garden if chao.garden else 0x01) & 0xFF
    struct.pack_into("<h", buf, 0x02, max(-100, min(100, chao.happiness)))
    buf[0x04] = 0xFF
    buf[0x08:0x0F] = encode_sa2_name(chao.name, 7)

    # Encode level*100 + exp (0..9999) so SA2 DC preserves both level & sub-level EXP across all platforms!
    pts = [
        chao.swim_level * 100 + chao.swim_exp,
        chao.fly_level * 100 + chao.fly_exp,
        chao.run_level * 100 + chao.run_exp,
        chao.power_level * 100 + chao.power_exp,
        chao.stamina_level * 100 + chao.stamina_exp,
    ]
    pts = [max(0, min(9999, int(p))) for p in pts]
    struct.pack_into("<5H", buf, 0x18, *pts)

    struct.pack_into("<HH", buf, 0x44, chao.lifespan1 & 0xFFFF, chao.lifespan2 & 0xFFFF)
    struct.pack_into("<f", buf, 0x58, float(chao.alignment))
    struct.pack_into("<f", buf, 0x5C, float(chao.run_power))
    struct.pack_into("<f", buf, 0x60, float(chao.swim_fly))
    struct.pack_into("<f", buf, 0x70, float(chao.magnitude))

    # Update AL_GENE at +0x380
    buf[0x382] = buf[0x383] = chao.monotone & 0xFF
    buf[0x384] = buf[0x385] = chao.shiny & 0xFF
    buf[0x386] = buf[0x387] = chao.color & 0xFF
    for i, g in enumerate(
        (chao.swim_grade, chao.fly_grade, chao.run_grade, chao.power_grade, chao.stamina_grade)
    ):
        gv = max(0, min(5, int(g)))
        buf[0x38E + i * 2] = gv
        buf[0x38E + i * 2 + 1] = gv

    return bytes(buf)


def read_sa2_vm_capsule(vms_bytes: bytes) -> CanonicalChao | None:
    """Read the Chao stored inside ChaoAdventure2.vms (SONIC2____VM) at 0x0A00."""
    if len(vms_bytes) < SA2_VM_CHAO_OFFSET + SA2_CHAO_SIZE:
        raise ValueError("ChaoAdventure2.vms is smaller than expected (65536 bytes).")
    return parse_dc_sa2_slot(
        vms_bytes[SA2_VM_CHAO_OFFSET : SA2_VM_CHAO_OFFSET + SA2_CHAO_SIZE],
        origin="DC_SA2_VM",
    )


def patch_sa2_vm_capsule(donor_vms: bytes, chao: CanonicalChao) -> bytes:
    """Patch a CanonicalChao into a donor ChaoAdventure2.vms (SONIC2____VM) capsule."""
    if len(donor_vms) < SA2_VM_CHAO_OFFSET + SA2_CHAO_SIZE:
        raise ValueError("Donor ChaoAdventure2.vms is smaller than expected (65536 bytes).")
    out = bytearray(donor_vms)
    old_slot = bytes(out[SA2_VM_CHAO_OFFSET : SA2_VM_CHAO_OFFSET + SA2_CHAO_SIZE])
    out[SA2_VM_CHAO_OFFSET : SA2_VM_CHAO_OFFSET + SA2_CHAO_SIZE] = patch_dc_sa2_slot(old_slot, chao)
    return bytes(out)


def read_sa2_alf_slots(vms_bytes: bytes) -> list[tuple[int, CanonicalChao]]:
    """Return all non-empty (slot_index, CanonicalChao) entries from SONIC2___ALF."""
    if len(vms_bytes) < SA2_ALF_HDR_SIZE + SA2_ALF_DATA_SIZE:
        raise ValueError(f"SONIC2___ALF too small ({len(vms_bytes)} bytes).")
    payload = vms_bytes[SA2_ALF_HDR_SIZE : SA2_ALF_HDR_SIZE + SA2_ALF_DATA_SIZE]
    found: list[tuple[int, CanonicalChao]] = []
    for i in range(SA2_ALF_SLOT_COUNT):
        off = SA2_ALF_SLOTS_OFFSET + i * SA2_CHAO_SIZE
        chao = parse_dc_sa2_slot(payload[off : off + SA2_CHAO_SIZE], origin="DC_SA2_ALF")
        if chao is not None:
            found.append((i, chao))
    return found


def patch_sa2_alf_slot(
    donor_vms: bytes,
    chao: CanonicalChao,
    slot_index: int | None = None,
) -> tuple[bytes, int]:
    """Inject a CanonicalChao into SONIC2___ALF (auto-picks first empty slot if None)."""
    if len(donor_vms) < SA2_ALF_HDR_SIZE + SA2_ALF_DATA_SIZE:
        raise ValueError(f"Donor SONIC2___ALF too small ({len(donor_vms)} bytes).")
    out = bytearray(donor_vms)
    if slot_index is None:
        for i in range(SA2_ALF_SLOT_COUNT):
            off = SA2_ALF_HDR_SIZE + SA2_ALF_SLOTS_OFFSET + i * SA2_CHAO_SIZE
            if out[off] == 0x00:
                slot_index = i
                break
        if slot_index is None:
            raise ValueError("All 24 Chao slots in SONIC2___ALF are occupied; specify --slot.")
    if not (0 <= slot_index < SA2_ALF_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")

    off = SA2_ALF_HDR_SIZE + SA2_ALF_SLOTS_OFFSET + slot_index * SA2_CHAO_SIZE
    old_slot = bytes(out[off : off + SA2_CHAO_SIZE])
    out[off : off + SA2_CHAO_SIZE] = patch_dc_sa2_slot(old_slot, chao)
    return refresh_vms_data_crc(out), slot_index


def clear_sa2_alf_slot(vms_bytes: bytes, slot_index: int) -> bytes:
    """Clear a Chao slot in SONIC2___ALF (authentic Move semantics)."""
    out = bytearray(vms_bytes)
    off = SA2_ALF_HDR_SIZE + SA2_ALF_SLOTS_OFFSET + slot_index * SA2_CHAO_SIZE
    out[off : off + SA2_CHAO_SIZE] = b"\x00" * SA2_CHAO_SIZE
    return refresh_vms_data_crc(out)


# ---------------------------------------------------------------------------
# Dreamcast Sonic Adventure 1 (SONICADV_ALF 24x512B + SONICADV__VM)
# ---------------------------------------------------------------------------


def parse_dc_sa1_slot(slot: bytes, origin: str = "DC_SA1_ALF") -> CanonicalChao | None:
    """Parse one 512-byte (0x200) Dreamcast SA1 Chao slot from SONICADV_ALF."""
    if len(slot) < SA1_CHAO_SIZE:
        raise ValueError(f"Expected {SA1_CHAO_SIZE}-byte SA1 Chao slot, got {len(slot)}.")
    sa1_type = slot[0x00]
    if sa1_type == 0x08 or not any(slot):
        return None  # 0x08 = Empty slot in SA1 SONICADV_ALF

    garden = slot[0x01]
    swim_pts, fly_pts, run_pts, power_pts = struct.unpack_from("<4H", slot, 0x0C)
    hp, max_hp = struct.unpack_from("<HH", slot, 0x14)
    sf, rp, mag = struct.unpack_from("<3f", slot, 0x20)

    # Map SA1 type enum (0x00=Child/Normal, 0x07=Egg) to canonical SA2-style type
    canon_type = 0x01 if sa1_type == 0x07 else (0x02 if sa1_type == 0x00 else 0x05)

    return CanonicalChao(
        name="SA1CHAO",
        chao_type=canon_type,
        garden=garden + 1,
        happiness=50,
        swim_level=min(99, swim_pts // 10),
        fly_level=min(99, fly_pts // 10),
        run_level=min(99, run_pts // 10),
        power_level=min(99, power_pts // 10),
        stamina_level=0,
        swim_points=swim_pts,
        fly_points=fly_pts,
        run_points=run_pts,
        power_points=power_pts,
        stamina_points=0,
        swim_fly=_safe_float(sf, 0.0),
        run_power=_safe_float(rp, 0.0),
        magnitude=_safe_float(mag, 0.0),
        lifespan1=hp or 1200,
        lifespan2=max_hp or 1200,
        origin=origin,
    )


def patch_dc_sa1_slot(donor_slot: bytes, chao: CanonicalChao) -> bytes:
    """Patch a CanonicalChao into a 512-byte (0x200) Dreamcast SA1 Chao slot."""
    buf = bytearray(donor_slot[:SA1_CHAO_SIZE]) if len(donor_slot) >= SA1_CHAO_SIZE else bytearray(SA1_CHAO_SIZE)
    sa1_type = 0x07 if chao.chao_type == 0x01 else 0x00
    buf[0x00] = sa1_type
    buf[0x01] = max(0, min(2, (chao.garden - 1) if chao.garden > 0 else 0))

    # SA1 stats cap cleanly at 999
    swim = min(999, chao.swim_points if chao.swim_points else chao.swim_level * 10)
    fly = min(999, chao.fly_points if chao.fly_points else chao.fly_level * 10)
    run = min(999, chao.run_points if chao.run_points else chao.run_level * 10)
    power = min(999, chao.power_points if chao.power_points else chao.power_level * 10)
    struct.pack_into("<4H", buf, 0x0C, swim, fly, run, power)
    struct.pack_into("<HH", buf, 0x14, max(100, min(9999, chao.lifespan1)), max(100, min(9999, chao.lifespan2)))
    struct.pack_into("<3f", buf, 0x20, float(chao.swim_fly), float(chao.run_power), float(chao.magnitude))
    struct.pack_into("<4H", buf, 0x54, swim, fly, run, power)
    return bytes(buf)


def read_sa1_alf_slots(vms_bytes: bytes) -> list[tuple[int, CanonicalChao]]:
    """Return all non-empty (slot_index, CanonicalChao) entries from SONICADV_ALF."""
    if len(vms_bytes) < SA1_ALF_HDR_SIZE + SA1_ALF_DATA_SIZE:
        raise ValueError(f"SONICADV_ALF too small ({len(vms_bytes)} bytes).")
    payload = vms_bytes[SA1_ALF_HDR_SIZE : SA1_ALF_HDR_SIZE + SA1_ALF_DATA_SIZE]
    found: list[tuple[int, CanonicalChao]] = []
    for i in range(SA1_ALF_SLOT_COUNT):
        off = SA1_ALF_SLOTS_OFFSET + i * SA1_CHAO_SIZE
        chao = parse_dc_sa1_slot(payload[off : off + SA1_CHAO_SIZE], origin="DC_SA1_ALF")
        if chao is not None:
            found.append((i, chao))
    return found


def patch_sa1_alf_slot(
    donor_vms: bytes,
    chao: CanonicalChao,
    slot_index: int | None = None,
) -> tuple[bytes, int]:
    """Inject a CanonicalChao into SONICADV_ALF (auto-picks first empty 0x08 slot if None)."""
    if len(donor_vms) < SA1_ALF_HDR_SIZE + SA1_ALF_DATA_SIZE:
        raise ValueError(f"Donor SONICADV_ALF too small ({len(donor_vms)} bytes).")
    out = bytearray(donor_vms)
    if slot_index is None:
        for i in range(SA1_ALF_SLOT_COUNT):
            off = SA1_ALF_HDR_SIZE + SA1_ALF_SLOTS_OFFSET + i * SA1_CHAO_SIZE
            if out[off] == 0x08 or not any(out[off : off + SA1_CHAO_SIZE]):
                slot_index = i
                break
        if slot_index is None:
            raise ValueError("All 24 Chao slots in SONICADV_ALF are occupied; specify --slot.")
    if not (0 <= slot_index < SA1_ALF_SLOT_COUNT):
        raise ValueError(f"Slot index out of range (0..23): {slot_index}")

    off = SA1_ALF_HDR_SIZE + SA1_ALF_SLOTS_OFFSET + slot_index * SA1_CHAO_SIZE
    old_slot = bytes(out[off : off + SA1_CHAO_SIZE])
    out[off : off + SA1_CHAO_SIZE] = patch_dc_sa1_slot(old_slot, chao)
    return refresh_vms_data_crc(out), slot_index


def clear_sa1_alf_slot(vms_bytes: bytes, slot_index: int) -> bytes:
    """Mark a Chao slot as empty (0x08) in SONICADV_ALF."""
    out = bytearray(vms_bytes)
    off = SA1_ALF_HDR_SIZE + SA1_ALF_SLOTS_OFFSET + slot_index * SA1_CHAO_SIZE
    out[off : off + SA1_CHAO_SIZE] = b"\x00" * SA1_CHAO_SIZE
    out[off] = 0x08
    return refresh_vms_data_crc(out)


def read_sa1_vm_capsule(vms_bytes: bytes) -> CanonicalChao | None:
    """Read compact SA1 Chao stats from ChaoAdventure.vms (SONICADV__VM) Block 127."""
    if len(vms_bytes) < 65536:
        raise ValueError("ChaoAdventure.vms is smaller than 65536 bytes.")
    tail = vms_bytes[0xFE00:0x10000]
    if not any(tail):
        return None
    # Compact stat bytes in Block 127 (0xFFF0..0xFFF7)
    swim_lvl = min(99, tail[0x1F0])
    fly_lvl = min(99, tail[0x1F1])
    run_lvl = min(99, tail[0x1F2])
    power_lvl = min(99, tail[0x1F3])
    return CanonicalChao(
        name="SA1VMU",
        chao_type=0x02,
        garden=1,
        happiness=50,
        swim_level=swim_lvl,
        fly_level=fly_lvl,
        run_level=run_lvl,
        power_level=power_lvl,
        swim_points=swim_lvl * 10,
        fly_points=fly_lvl * 10,
        run_points=run_lvl * 10,
        power_points=power_lvl * 10,
        origin="DC_SA1_VM",
    )


def patch_sa1_vm_capsule(donor_vms: bytes, chao: CanonicalChao) -> bytes:
    """Patch compact SA1 stats into a donor ChaoAdventure.vms (SONICADV__VM) capsule."""
    if len(donor_vms) < 65536:
        raise ValueError("Donor ChaoAdventure.vms is smaller than 65536 bytes.")
    out = bytearray(donor_vms)
    out[0xFFF0] = max(0, min(99, chao.swim_level))
    out[0xFFF1] = max(0, min(99, chao.fly_level))
    out[0xFFF2] = max(0, min(99, chao.run_level))
    out[0xFFF3] = max(0, min(99, chao.power_level))
    return bytes(out)
