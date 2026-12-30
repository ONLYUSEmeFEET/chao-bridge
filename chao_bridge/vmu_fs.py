"""Sega Dreamcast 128 KiB VMU FAT filesystem and .VMS / .VMI / .DCI container engine."""

from __future__ import annotations

import dataclasses
import datetime
import struct
from pathlib import Path

from .checksums import crc16_vmu, vmi_checksum

VMU_IMAGE_SIZE = 131072  # 256 blocks * 512 bytes
VMU_BLOCK_SIZE = 512
VMU_USER_BLOCKS = 200  # Blocks 0..199
VMU_DIR_START_BLOCK = 253
VMU_DIR_BLOCK_COUNT = 13  # Blocks 253 down to 241
VMU_FAT_BLOCK = 254
VMU_ROOT_BLOCK = 255

FAT_FREE = 0xFFFC
FAT_EOF = 0xFFFA

FILE_TYPE_NONE = 0x00
FILE_TYPE_DATA = 0x33
FILE_TYPE_GAME = 0xCC


def _to_bcd(val: int) -> int:
    return ((val // 10) << 4) | (val % 10)


@dataclasses.dataclass
class VmuDirEntry:
    """One 32-byte Dreamcast VMU directory entry."""

    file_type: int  # 0x33 = DATA, 0xCC = GAME
    copy_protect: int  # 0x00 = ok, 0xFF = protected
    first_block: int
    filename: str  # 12 ASCII chars
    timestamp_bcd: bytes  # 8 bytes BCD
    block_count: int
    header_offset: int  # 0 for DATA, 1 for GAME
    dir_block: int = 0
    dir_slot: int = 0

    @property
    def is_game(self) -> bool:
        return self.file_type == FILE_TYPE_GAME

    @property
    def byte_size(self) -> int:
        return self.block_count * VMU_BLOCK_SIZE


def parse_dci(dci_bytes: bytes) -> tuple[VmuDirEntry, bytes]:
    """Decode a .DCI file (32-byte dir entry + 4-byte-swapped VMS payload)."""
    if len(dci_bytes) < 32 or (len(dci_bytes) - 32) % 4 != 0:
        raise ValueError(f"Invalid .DCI length: {len(dci_bytes)} bytes.")
    e = dci_bytes[:32]
    entry = VmuDirEntry(
        file_type=e[0],
        copy_protect=e[1],
        first_block=struct.unpack_from("<H", e, 2)[0],
        filename=e[4:16].decode("ascii", errors="replace"),
        timestamp_bcd=e[16:24],
        block_count=struct.unpack_from("<H", e, 0x18)[0],
        header_offset=struct.unpack_from("<H", e, 0x1A)[0],
    )
    raw = dci_bytes[32:]
    vms = bytearray(len(raw))
    for i in range(0, len(raw), 4):
        vms[i : i + 4] = raw[i : i + 4][::-1]
    return entry, bytes(vms)


def build_dci(
    vms_bytes: bytes,
    vmu_filename: str,
    is_game: bool = False,
    now: datetime.datetime | None = None,
) -> bytes:
    """Encode a .VMS payload into a Nexus/Dreamcast .DCI file."""
    if now is None:
        now = datetime.datetime.now()
    # Pad VMS to 512-byte block boundary
    rem = len(vms_bytes) % VMU_BLOCK_SIZE
    padded = vms_bytes + (b"\x00" * (VMU_BLOCK_SIZE - rem) if rem else b"")
    blocks = len(padded) // VMU_BLOCK_SIZE

    dir_entry = bytearray(32)
    dir_entry[0] = FILE_TYPE_GAME if is_game else FILE_TYPE_DATA
    dir_entry[1] = 0x00
    struct.pack_into("<H", dir_entry, 2, 0)
    dir_entry[4:16] = vmu_filename.encode("ascii", errors="replace").ljust(12, b" ")[:12]
    dir_entry[16:24] = bytes(
        [
            _to_bcd(now.year // 100),
            _to_bcd(now.year % 100),
            _to_bcd(now.month),
            _to_bcd(now.day),
            _to_bcd(now.hour),
            _to_bcd(now.minute),
            _to_bcd(now.second),
            now.weekday(),
        ]
    )
    struct.pack_into("<HH", dir_entry, 0x18, blocks, 1 if is_game else 0)

    swapped = bytearray(len(padded))
    for i in range(0, len(padded), 4):
        swapped[i : i + 4] = padded[i : i + 4][::-1]
    return bytes(dir_entry) + bytes(swapped)


def build_vmi(
    vms_resource_stem: str,
    vms_size: int,
    vmu_filename: str,
    description: str,
    copyright_str: str = "CHAO_BRIDGE",
    is_game: bool = False,
    now: datetime.datetime | None = None,
) -> bytes:
    """Build a 108-byte Dreamcast .VMI metadata descriptor paired with a .VMS file."""
    if now is None:
        now = datetime.datetime.now()
    stem = vms_resource_stem.upper()[:8]
    chk = vmi_checksum(stem)

    vmi = bytearray(108)
    struct.pack_into("<I", vmi, 0x00, chk)
    vmi[0x04:0x24] = description.encode("ascii", errors="replace").ljust(32, b" ")[:32]
    vmi[0x24:0x44] = copyright_str.encode("ascii", errors="replace").ljust(32, b" ")[:32]
    struct.pack_into(
        "<HBBBBBB",
        vmi,
        0x44,
        now.year,
        now.month,
        now.day,
        now.hour,
        now.minute,
        now.second,
        (now.weekday() + 1) % 7,
    )
    struct.pack_into("<HH", vmi, 0x4C, 0, 1)
    vmi[0x50:0x58] = stem.encode("ascii", errors="replace").ljust(8, b"\x00")[:8]
    vmi[0x58:0x64] = vmu_filename.encode("ascii", errors="replace").ljust(12, b" ")[:12]
    file_mode = 0x0002 if is_game else 0x0000
    struct.pack_into("<HHI", vmi, 0x64, file_mode, 0x0000, vms_size)
    return bytes(vmi)


def refresh_vms_data_crc(vms_bytes: bytes | bytearray) -> bytes:
    """Recompute and patch the 16-bit VMU header CRC at 0x46 for a DATA .VMS file."""
    buf = bytearray(vms_bytes)
    if len(buf) < 0x80:
        raise ValueError("VMS DATA buffer too small (< 128 bytes).")
    icons, _speed, _eye, _old_crc, data_sz = struct.unpack_from("<HHHHI", buf, 0x40)
    hdr_sz = 0x80 + icons * 0x200
    total = min(len(buf), hdr_sz + data_sz)
    buf[0x46] = 0x00
    buf[0x47] = 0x00
    crc = crc16_vmu(buf[:total])
    struct.pack_into("<H", buf, 0x46, crc)
    return bytes(buf)


class VmuImage:
    """Read/write interface for a 128 KiB Dreamcast Flycast VMU image (vmu_save_*.bin)."""

    def __init__(self, raw: bytes | bytearray) -> None:
        if len(raw) != VMU_IMAGE_SIZE:
            raise ValueError(f"Expected 131072-byte Dreamcast VMU image, got {len(raw)} bytes.")
        self.buf = bytearray(raw)

    @classmethod
    def from_file(cls, path: Path) -> VmuImage:
        return cls(path.read_bytes())

    @classmethod
    def create_formatted(cls) -> VmuImage:
        """Create a freshly formatted blank 128 KiB Dreamcast VMU image."""
        buf = bytearray(VMU_IMAGE_SIZE)
        # Root block (255)
        root = VMU_ROOT_BLOCK * VMU_BLOCK_SIZE
        buf[root : root + 16] = b"\x55" * 16
        struct.pack_into("<H", buf, root + 0x46, VMU_FAT_BLOCK)
        struct.pack_into("<H", buf, root + 0x48, 1)
        struct.pack_into("<H", buf, root + 0x4A, VMU_DIR_START_BLOCK)
        struct.pack_into("<H", buf, root + 0x4C, VMU_DIR_BLOCK_COUNT)
        struct.pack_into("<H", buf, root + 0x50, VMU_USER_BLOCKS)

        # FAT block (254)
        fat = VMU_FAT_BLOCK * VMU_BLOCK_SIZE
        for b in range(VMU_USER_BLOCKS):
            struct.pack_into("<H", buf, fat + b * 2, FAT_FREE)
        for b in range(VMU_USER_BLOCKS, 241):
            struct.pack_into("<H", buf, fat + b * 2, FAT_EOF)
        for b in range(241, VMU_DIR_START_BLOCK + 1):
            nxt = b - 1 if b > 241 else FAT_EOF
            struct.pack_into("<H", buf, fat + b * 2, nxt)
        struct.pack_into("<H", buf, fat + VMU_FAT_BLOCK * 2, FAT_EOF)
        struct.pack_into("<H", buf, fat + VMU_ROOT_BLOCK * 2, FAT_EOF)
        return cls(buf)

    def to_bytes(self) -> bytes:
        return bytes(self.buf)

    def save(self, path: Path) -> None:
        from .gba_tcg import atomic_write_bytes

        atomic_write_bytes(path, bytes(self.buf))

    def _fat_get(self, blk: int) -> int:
        return struct.unpack_from("<H", self.buf, VMU_FAT_BLOCK * VMU_BLOCK_SIZE + blk * 2)[0]

    def _fat_set(self, blk: int, val: int) -> None:
        struct.pack_into("<H", self.buf, VMU_FAT_BLOCK * VMU_BLOCK_SIZE + blk * 2, val)

    def free_blocks(self) -> int:
        return sum(1 for b in range(VMU_USER_BLOCKS) if self._fat_get(b) == FAT_FREE)

    def list_entries(self) -> list[VmuDirEntry]:
        entries: list[VmuDirEntry] = []
        for blk in range(VMU_DIR_START_BLOCK, VMU_DIR_START_BLOCK - VMU_DIR_BLOCK_COUNT, -1):
            base = blk * VMU_BLOCK_SIZE
            for slot in range(16):
                e = self.buf[base + slot * 32 : base + (slot + 1) * 32]
                if e[0] in (FILE_TYPE_DATA, FILE_TYPE_GAME):
                    entries.append(
                        VmuDirEntry(
                            file_type=e[0],
                            copy_protect=e[1],
                            first_block=struct.unpack_from("<H", e, 2)[0],
                            filename=e[4:16].decode("ascii", errors="replace"),
                            timestamp_bcd=bytes(e[16:24]),
                            block_count=struct.unpack_from("<H", e, 0x18)[0],
                            header_offset=struct.unpack_from("<H", e, 0x1A)[0],
                            dir_block=blk,
                            dir_slot=slot,
                        )
                    )
        return entries

    def find_entry(self, filename: str) -> VmuDirEntry | None:
        target = filename.rstrip("\x00 ")
        for entry in self.list_entries():
            if entry.filename.rstrip("\x00 ") == target or entry.filename == filename:
                return entry
        return None

    def extract_file(self, filename: str) -> bytes:
        entry = self.find_entry(filename)
        if entry is None:
            raise FileNotFoundError(f"VMU file {filename!r} not found.")
        out = bytearray()
        cur = entry.first_block
        visited: set[int] = set()
        while cur != FAT_EOF and len(out) < entry.block_count * VMU_BLOCK_SIZE:
            if cur >= VMU_USER_BLOCKS or cur in visited:
                raise ValueError(f"Corrupt FAT chain in VMU for {filename!r} at block {cur}.")
            visited.add(cur)
            out += self.buf[cur * VMU_BLOCK_SIZE : (cur + 1) * VMU_BLOCK_SIZE]
            cur = self._fat_get(cur)
        return bytes(out)

    def delete_file(self, filename: str) -> bool:
        entry = self.find_entry(filename)
        if entry is None:
            return False
        # Free FAT chain
        cur = entry.first_block
        visited: set[int] = set()
        while cur != FAT_EOF and cur < VMU_USER_BLOCKS and cur not in visited:
            visited.add(cur)
            nxt = self._fat_get(cur)
            self._fat_set(cur, FAT_FREE)
            cur = nxt
        # Clear directory slot
        off = entry.dir_block * VMU_BLOCK_SIZE + entry.dir_slot * 32
        self.buf[off : off + 32] = b"\x00" * 32
        return True

    def _trace_chain(self, entry: VmuDirEntry) -> list[int]:
        """Return the ordered list of user blocks belonging to a directory entry."""
        chain: list[int] = []
        cur = entry.first_block
        visited: set[int] = set()
        while cur != FAT_EOF and len(chain) < entry.block_count:
            if cur >= VMU_USER_BLOCKS or cur in visited:
                raise ValueError(
                    f"Corrupt FAT chain in VMU for {entry.filename!r} at block {cur}."
                )
            visited.add(cur)
            chain.append(cur)
            cur = self._fat_get(cur)
        return chain

    def _make_room_for_game(self, needed: int, filename: str) -> None:
        """Relocate conflicting DATA files into upper blocks (needed..199) if they fit."""
        entries = self.list_entries()
        chains = {id(e): self._trace_chain(e) for e in entries}
        owned_blocks = {b for ch in chains.values() for b in ch}
        orphaned_low = [
            b for b in range(needed) if self._fat_get(b) != FAT_FREE and b not in owned_blocks
        ]
        conflicting = [e for e in entries if any(b < needed for b in chains[id(e)])]

        total_other_used = sum(
            1 for b in range(VMU_USER_BLOCKS) if self._fat_get(b) != FAT_FREE
        )
        max_other = VMU_USER_BLOCKS - needed
        conflicting_block_set = {b for e in conflicting for b in chains[id(e)]}
        kept_upper_used = sum(
            1
            for b in range(needed, VMU_USER_BLOCKS)
            if self._fat_get(b) != FAT_FREE and b not in conflicting_block_set
        )
        avail_upper = max_other - kept_upper_used
        conflicting_needed = sum(len(chains[id(e)]) for e in conflicting)

        if orphaned_low:
            sample = ", ".join(str(b) for b in orphaned_low[:5])
            raise ValueError(
                f"Cannot place the {needed}-block Chao Transporter file ({filename.strip()}) "
                f"at block 0 because block(s) {sample} are marked occupied in the VMU FAT "
                "without an active directory entry.\n\n"
                "How to fix:\n"
                "1. Switch the Dreamcast option to 'Put Directly in Garden' to edit your existing "
                "Chao Garden save in-place, OR\n"
                "2. Click '+ Blank VMU' to create a separate Dreamcast memory card "
                "(for example Port A Slot 2 in Flycast) just for the Chao Transporter."
            )

        if conflicting_needed > avail_upper:
            free_now = self.free_blocks()
            raise ValueError(
                f"This Dreamcast VMU does not have enough room for the {needed}-block "
                f"Chao Transporter file ({filename.strip()}).\n"
                f"A Dreamcast VMU has {VMU_USER_BLOCKS} blocks total, and a {needed}-block GAME file "
                f"must sit in blocks 0-{needed - 1}, leaving at most {max_other} blocks for other saves. "
                f"This card currently uses {total_other_used} blocks for other saves ({free_now} free).\n\n"
                "How to fix:\n"
                "1. Switch the Dreamcast option to 'Put Directly in Garden' to edit your existing "
                "Chao Garden save in-place without needing 128 extra blocks, OR\n"
                "2. Click '+ Blank VMU' to create a separate Dreamcast memory card "
                "(for example Port A Slot 2 in Flycast) just for the Chao Transporter."
            )

        # 1. Read all conflicting file payloads before freeing any blocks.
        saved = [(e, chains[id(e)], self.extract_file(e.filename)) for e in conflicting]

        # 2. Free all old chains for conflicting DATA entries.
        for _e, old_chain, _payload in saved:
            for b in old_chain:
                self._fat_set(b, FAT_FREE)

        # 3. Allocate upper blocks descending from 199 down to needed.
        free_upper = [
            b for b in range(VMU_USER_BLOCKS - 1, needed - 1, -1) if self._fat_get(b) == FAT_FREE
        ]
        cursor = 0
        for e, old_chain, payload in saved:
            n = len(old_chain)
            new_alloc = free_upper[cursor : cursor + n]
            cursor += n
            for idx, blk in enumerate(new_alloc):
                chunk = payload[idx * VMU_BLOCK_SIZE : (idx + 1) * VMU_BLOCK_SIZE]
                self.buf[blk * VMU_BLOCK_SIZE : (blk + 1) * VMU_BLOCK_SIZE] = chunk
                nxt = new_alloc[idx + 1] if idx + 1 < len(new_alloc) else FAT_EOF
                self._fat_set(blk, nxt)
            # Update only first_block in the 32-byte directory entry.
            doff = e.dir_block * VMU_BLOCK_SIZE + e.dir_slot * 32
            struct.pack_into("<H", self.buf, doff + 2, new_alloc[0])

        # 4. Verify every relocated file reads back byte-for-byte identically.
        for e, _old_chain, payload in saved:
            if self.extract_file(e.filename) != payload:
                raise ValueError(
                    f"Relocation verification failed for VMU file {e.filename!r}."
                )
        for b in range(needed):
            if self._fat_get(b) != FAT_FREE:
                raise ValueError(
                    f"Block {b} is still occupied after relocating DATA files."
                )

    def inject_file(
        self,
        filename: str,
        vms_bytes: bytes,
        is_game: bool = False,
        overwrite: bool = True,
        now: datetime.datetime | None = None,
    ) -> VmuDirEntry:
        """Write a .VMS file into the VMU image following Sega's exact block rules.

        GAME files (0xCC) allocate ascending from block 0 (required by Dreamcast BIOS).
        DATA files (0x33) allocate descending from block 199.
        """
        if now is None:
            now = datetime.datetime.now()

        orig_buf = bytes(self.buf)
        try:
            existing = self.find_entry(filename)
            if existing is not None:
                if not overwrite:
                    raise FileExistsError(f"VMU file {filename!r} already exists.")
                self.delete_file(filename)

            if is_game:
                # Only one GAME file may occupy block 0 on a VMU
                for e in self.list_entries():
                    if e.is_game:
                        if not overwrite:
                            raise FileExistsError(f"VMU already contains a GAME file ({e.filename!r}).")
                        self.delete_file(e.filename)

            rem = len(vms_bytes) % VMU_BLOCK_SIZE
            padded = vms_bytes + (b"\x00" * (VMU_BLOCK_SIZE - rem) if rem else b"")
            needed = len(padded) // VMU_BLOCK_SIZE

            if is_game:
                # GAME files must occupy contiguous blocks 0..needed-1
                if needed > VMU_USER_BLOCKS:
                    raise ValueError(f"GAME file requires {needed} blocks (max {VMU_USER_BLOCKS}).")
                if any(self._fat_get(b) != FAT_FREE for b in range(needed)):
                    self._make_room_for_game(needed, filename)
                alloc = list(range(needed))
            else:
                free = [b for b in range(VMU_USER_BLOCKS - 1, -1, -1) if self._fat_get(b) == FAT_FREE]
                if len(free) < needed:
                    raise ValueError(f"Not enough free VMU blocks: need {needed}, have {len(free)}.")
                alloc = free[:needed]

            # Find first empty directory slot
            dir_target: tuple[int, int] | None = None
            for blk in range(VMU_DIR_START_BLOCK, VMU_DIR_START_BLOCK - VMU_DIR_BLOCK_COUNT, -1):
                base = blk * VMU_BLOCK_SIZE
                for slot in range(16):
                    if self.buf[base + slot * 32] == FILE_TYPE_NONE:
                        dir_target = (blk, slot)
                        break
                if dir_target is not None:
                    break
            if dir_target is None:
                raise ValueError("VMU directory is full (208 entries).")

            # Write payload blocks and FAT chain
            for idx, blk in enumerate(alloc):
                chunk = padded[idx * VMU_BLOCK_SIZE : (idx + 1) * VMU_BLOCK_SIZE]
                self.buf[blk * VMU_BLOCK_SIZE : (blk + 1) * VMU_BLOCK_SIZE] = chunk
                nxt = alloc[idx + 1] if idx + 1 < len(alloc) else FAT_EOF
                self._fat_set(blk, nxt)

            # Write 32-byte directory entry
            fname12 = filename.encode("ascii", errors="replace").ljust(12, b" ")[:12]
            ts = bytes(
                [
                    _to_bcd(now.year // 100),
                    _to_bcd(now.year % 100),
                    _to_bcd(now.month),
                    _to_bcd(now.day),
                    _to_bcd(now.hour),
                    _to_bcd(now.minute),
                    _to_bcd(now.second),
                    now.weekday(),
                ]
            )
            entry_bytes = bytearray(32)
            entry_bytes[0] = FILE_TYPE_GAME if is_game else FILE_TYPE_DATA
            entry_bytes[1] = 0x00
            struct.pack_into("<H", entry_bytes, 2, alloc[0])
            entry_bytes[4:16] = fname12
            entry_bytes[16:24] = ts
            struct.pack_into("<HH", entry_bytes, 0x18, needed, 1 if is_game else 0)

            dblk, dslot = dir_target
            doff = dblk * VMU_BLOCK_SIZE + dslot * 32
            self.buf[doff : doff + 32] = entry_bytes

            return VmuDirEntry(
                file_type=entry_bytes[0],
                copy_protect=0,
                first_block=alloc[0],
                filename=fname12.decode("ascii"),
                timestamp_bcd=ts,
                block_count=needed,
                header_offset=1 if is_game else 0,
                dir_block=dblk,
                dir_slot=dslot,
            )
        except Exception:
            self.buf[:] = orig_buf
            raise
