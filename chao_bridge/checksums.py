"""Exact verified checksum routines for GBA TCG, Dreamcast VMU, and NGPC."""

from __future__ import annotations

import struct


def crc16_x25(data: bytes | bytearray | memoryview) -> int:
    """Reflected CRC-16/X-25 (poly 0x8408, init 0xFFFF, xorout 0xFFFF).

    Verified bit-exact against:
      - GBA Tiny Chao Garden (Sonic Advance 1, Sonic Advance 2, Sonic Pinball Party)
        lookup table gUnknown_0201FD74 in sa2-main/chao_garden/data/rom_data.bin
      - Sega Dreamcast Sonic Adventure (SONICADV_INT) CRC specification
    """
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return (~crc) & 0xFFFF


def crc16_vmu(data: bytes | bytearray | memoryview) -> int:
    """Dreamcast VMU header CRC-16/XMODEM (poly 0x1021, init 0x0000).

    When verifying or computing a .VMS DATA file header CRC at offset 0x46,
    bytes 0x46..0x47 must be zeroed and the checksum spans hdr_size + data_size.
    """
    crc = 0x0000
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def crc16_ccitt_ngpc(data: bytes | bytearray | memoryview) -> int:
    """NGPC Sonic Devanced / Tiny Chao Garden journal CRC-16-CCITT (init 0xFFFF).

    Matches src/ngpc/ngpc_save.c crc_byte() in sonic-devanced.
    """
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def vmi_checksum(vms_resource_stem: str) -> int:
    """Compute the 32-bit Dreamcast .VMI checksum (first 4 resource bytes XOR 'SEGA')."""
    raw = vms_resource_stem.encode("ascii", errors="replace").ljust(4, b"\x00")[:4]
    a = struct.unpack("<I", raw)[0]
    b = struct.unpack("<I", b"SEGA")[0]
    return (a ^ b) & 0xFFFFFFFF
