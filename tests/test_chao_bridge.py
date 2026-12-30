"""Unit and real-dump round-trip verification tests for chao-bridge."""

from __future__ import annotations

import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from chao_bridge.checksums import crc16_ccitt_ngpc, crc16_vmu, crc16_x25, vmi_checksum
from chao_bridge.cli import detect_file_kind, inspect_path, list_save_slots, preview_transfer, transfer_chao
from chao_bridge.config import BridgeConfig, load_config, save_config
from chao_bridge.dc_chao import (
    VMU_NAME_SA1_ALF,
    VMU_NAME_SA2_ALF,
    VMU_NAME_SA2_VM,
    read_sa1_alf_slots,
    read_sa2_alf_slots,
    read_sa2_vm_capsule,
)
from chao_bridge.devanced import inspect_devanced_flash, write_devanced_chao
from chao_bridge.gba_tcg import read_gba_chao
from chao_bridge.gc_chao import read_gc_chao_slots, verify_gc_gci_checksum
from chao_bridge.model import CanonicalChao, adapt_for_target, decode_sa2_name, encode_sa2_name
from chao_bridge.ngpc_tcg import (
    NGPC_COMMIT_BYTE,
    NGPC_MAGIC,
    NGPC_RECORD_SIZE,
    NGPC_SAVE_TAG,
    TCG2_RECORD_SIZE,
    build_ngpc_record,
    build_tcg2_record,
    find_latest_ngpc_record,
    find_latest_tcg2_record,
    read_ngpc_chao,
    write_ngpc_chao,
)
from chao_bridge.vmu_fs import VmuImage, build_dci, build_vmi, parse_dci

_DEFAULT_REF_CANDIDATES = [
    Path(__file__).resolve().parents[2].parent / "sonic-devanced" / "reference",
    Path(__file__).resolve().parents[1].parent / "sonic-devanced" / "reference",
]
REF_ROOT = Path(
    os.environ.get(
        "CHAO_REF_ROOT",
        str(next((p for p in _DEFAULT_REF_CANDIDATES if p.exists()), _DEFAULT_REF_CANDIDATES[0])),
    )
)
if REF_ROOT.name.lower() == "chao" and (REF_ROOT / "saves").exists():
    REF_CHAO_ROOT = REF_ROOT
else:
    REF_CHAO_ROOT = REF_ROOT / "chao"


class TestCoreCodecs(unittest.TestCase):
    def test_sa2_name_roundtrip(self) -> None:
        for sample in ("SHADOW", "SONIC", "Jack S.", "Two-cut", "MetlSnc", "EDWARD!", "Knux"):
            enc = encode_sa2_name(sample, 7)
            self.assertEqual(len(enc), 7)
            self.assertEqual(decode_sa2_name(enc), sample)

    def test_checksums(self) -> None:
        # Standard CRC-16/X-25 check vector ("123456789" -> 0x906E)
        self.assertEqual(crc16_x25(b"123456789"), 0x906E)
        # Standard CRC-16/XMODEM check vector ("123456789" -> 0x31C3)
        self.assertEqual(crc16_vmu(b"123456789"), 0x31C3)
        # Standard CRC-16/CCITT-FALSE check vector ("123456789" -> 0x29B1)
        self.assertEqual(crc16_ccitt_ngpc(b"123456789"), 0x29B1)
        # Verify CRC-16/X-25 and VMI checksum helpers
        self.assertEqual(vmi_checksum("SONICADV"), struct.unpack("<I", b"SEFA")[0])

    def test_tcg2_standalone_save_roundtrip(self) -> None:
        """Standalone v2 512 KiB NGPC .sav containing TCG2 2-bank journal detects and round-trips cleanly."""
        chao_in = CanonicalChao(
            name="CHAO2",
            chao_type=0x02,
            color=4,
            swim_level=7,
            fly_level=5,
            run_level=9,
            power_level=3,
            stamina_level=6,
            origin="NGPC",
        )
        with tempfile.TemporaryDirectory() as td:
            sav_path = Path(td) / "tcg_standalone.sav"
            flash = bytearray(b"\xff" * 0x80000)
            rec0 = build_tcg2_record(chao_in, base_record=None, ring_bank=1234)
            self.assertEqual(len(rec0), TCG2_RECORD_SIZE)
            flash[0x78000 : 0x78000 + TCG2_RECORD_SIZE] = rec0
            sav_path.write_bytes(bytes(flash))

            self.assertEqual(detect_file_kind(sav_path), "ngpc")
            got, meta = read_ngpc_chao(sav_path)
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got.name, "CHAO2")
            self.assertEqual(meta["ring_bank"], 1234)
            self.assertEqual(meta["save_seq"], 1)
            self.assertEqual(meta["version"], 2)

            # Update Chao and ring bank in place; verify outer/inner CRCs and preserved 0x7C000..0x7FFFF
            chao_out = CanonicalChao(
                name="SONIC",
                chao_type=0x02,
                color=2,
                swim_level=15,
                run_level=20,
                origin="GBA_TCG",
            )
            updated = write_ngpc_chao(sav_path, chao_out, ring_bank=9999)
            self.assertEqual(len(updated), 0x80000)
            self.assertTrue(all(b == 0xFF for b in updated[0x7C000:0x80000]))
            sav_path.write_bytes(updated)

            rec_after = find_latest_tcg2_record(updated)
            self.assertIsNotNone(rec_after)
            assert rec_after is not None
            self.assertEqual(rec_after.save_seq, 2)
            got2, meta2 = read_ngpc_chao(sav_path)
            self.assertIsNotNone(got2)
            assert got2 is not None
            self.assertEqual(got2.name, "SONIC")
            self.assertEqual(got2.swim_level, 15)
            self.assertEqual(meta2["ring_bank"], 9999)
            self.assertIn("SONIC", inspect_path(sav_path))
            summary = list_save_slots(sav_path)
            self.assertEqual(summary.kind, "ngpc")

        # If live headless E2E save exists, verify Chao Bridge parses it without error
        live_e2e = Path(__file__).resolve().parents[2] / "build" / "e2e_save" / "boot2.sav"
        if live_e2e.is_file():
            self.assertEqual(detect_file_kind(live_e2e), "ngpc")
            _, live_meta = read_ngpc_chao(live_e2e)
            self.assertEqual(live_meta["save_seq"], 2)

    def test_ngpc_safety_and_devanced_v1_upgrade(self) -> None:
        chao = CanonicalChao(name="TAILS", chao_type=0x17, color=2, jewel=3, swim_level=12, origin="GBA_TCG")
        # Character Chao bound for NGPC / Devanced must emit explicit warning
        _, rep = adapt_for_target(chao, "devanced")
        self.assertTrue(any("Character Chao" in w for w in rep.warnings))

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # 1. Header-safe refusal: uninitialized .flash with emulator header must NOT be overwritten
            bad_flash = td_path / "uninit.flash"
            bad_flash.write_bytes(b"\x53\x00\x01\x00" + b"\x00" * 12 + b"\xff" * 512)
            with self.assertRaises(ValueError):
                write_ngpc_chao(bad_flash, chao)

            # 2. v1 SNDV record inside emulator-headed .flash upgrades cleanly to v2 preserving main_game bytes
            v1_rec = bytearray(b"\xff" * NGPC_RECORD_SIZE)
            v1_rec[0:4] = NGPC_MAGIC
            v1_rec[4] = 1  # SNDV v1
            v1_rec[5] = 4  # unlocked_act
            v1_rec[6] = 0x03  # zone1+2 cleared
            v1_rec[7] = 0x05  # emeralds_mask
            struct.pack_into("<I", v1_rec, 0xF8, 0xFFFFFFFF)  # max seq to also test wrap-around!
            struct.pack_into("<H", v1_rec, 0xFC, crc16_ccitt_ngpc(v1_rec[:0xFC]))
            v1_rec[0xFE] = NGPC_SAVE_TAG
            v1_rec[0xFF] = NGPC_COMMIT_BYTE

            emu_hdr = b"\x53\x00\x01\x00\x00\x00\x00\x00\x00\xa0\x3f\x00\x05\x00\x00\x00"
            dev_flash = td_path / "sonic_devanced.flash"
            dev_flash.write_bytes(emu_hdr + bytes(v1_rec))

            out_bytes, warns = write_devanced_chao(dev_flash, chao, ring_bank=500)
            self.assertTrue(any("SNDV v1" in w for w in warns))
            self.assertEqual(out_bytes[:16], emu_hdr)  # Emulator header preserved!
            dev_flash.write_bytes(out_bytes)
            got, meta, _ = inspect_devanced_flash(dev_flash)
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got.name, "TAILS")
            self.assertEqual(meta["version"], 2)
            self.assertEqual(meta["ring_bank"], 500)
            self.assertEqual(meta["save_seq"], 0)  # wrapped 0xFFFFFFFF -> 0
            # Main-game bytes 0x05..0x07 preserved
            rec_after = find_latest_ngpc_record(out_bytes)
            assert rec_after is not None
            self.assertEqual(rec_after.raw[5:8], bytes([4, 0x03, 0x05]))

            # 3. source == dest guard
            with self.assertRaises(ValueError):
                transfer_chao(source=dev_flash, dest=dev_flash, target="devanced")

            # 4. Experimental Dreamcast target blocked unless force=True
            with self.assertRaises(ValueError):
                transfer_chao(source=dev_flash, dest=td_path / "out.bin", target="dc-sa2-vm", force=False)

    def test_devanced_v3_roundtrip_preserves_version_story_header_and_crc(self) -> None:
        """TD-05: SNDV v3 record preserves rec[4]==3, story bytes 0x05..0x17, garden_local, and valid CRC."""
        story_hdr = bytes([
            12,          # 0x05: unlocked_act (Z7 X-Zone)
            0x7F,        # 0x06: zones cleared
            0x7F,        # 0x07: emeralds_mask (all 7)
            0x2D,        # 0x08: control_swap + active_char + difficulty_easy + bgm_off
            0x00,        # 0x09: reserved
            42, 0,       # 0x0A..0x0B: best_time_act1
            63, 0,       # 0x0C..0x0D: best_time_act2
            77, 0,       # 0x0E..0x0F: best_time_sbz1
            88, 0,       # 0x10..0x11: best_time_sbz2
            91, 0,       # 0x12..0x13: best_time_cpz1
            104, 0,      # 0x14..0x15: best_time_cpz2
            0xA5, 0x02,  # 0x16..0x17: act_emeralds_mask (u16 LE)
        ])
        self.assertEqual(len(story_hdr), 19)

        garden_local = bytes([(i * 7 + 3) & 0xFF for i in range(87)])
        v3_rec = bytearray(b"\x00" * NGPC_RECORD_SIZE)
        v3_rec[0:4] = NGPC_MAGIC
        v3_rec[4] = 3  # SNDV v3
        v3_rec[0x05:0x18] = story_hdr
        struct.pack_into("<I", v3_rec, 0x18, 4321)
        v3_rec[0x1C:0x20] = b"CHAO"
        v3_rec[0x20] = 0x04  # EGG_PRESENT
        v3_rec[0xA1:0xF8] = garden_local
        struct.pack_into("<I", v3_rec, 0xF8, 99)
        struct.pack_into("<H", v3_rec, 0xFC, crc16_ccitt_ngpc(v3_rec[:0xFC]))
        v3_rec[0xFE] = NGPC_SAVE_TAG
        v3_rec[0xFF] = NGPC_COMMIT_BYTE

        chao = CanonicalChao(
            name="CHEEZ",
            chao_type=0x02,
            color=4,
            happiness=50,
            belly=85,
            swim_level=15,
            fly_level=12,
            run_level=20,
            power_level=10,
            stamina_level=18,
            origin="GBA_TCG",
        )

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "devanced_v3.flash"
            emu_hdr = b"\x53\x00\x01\x00" + b"\x00" * 12
            p.write_bytes(emu_hdr + bytes(v3_rec))

            # Inspect untouched v3 save (no Chao yet, no v1 upgrade warnings)
            got0, meta0, warns0 = inspect_devanced_flash(p)
            self.assertIsNone(got0)
            self.assertEqual(meta0["version"], 3)
            self.assertEqual(meta0["ring_bank"], 4321)
            self.assertEqual(warns0, [])

            # Write Chao into v3 save: must preserve rec[4]==3, 0x05..0x17, 0xA1..0xF7, and valid CRC
            out_bytes, warns1 = write_devanced_chao(p, chao)
            self.assertEqual(warns1, [])
            self.assertEqual(out_bytes[:16], emu_hdr)
            p.write_bytes(out_bytes)

            rec_after = find_latest_ngpc_record(out_bytes)
            self.assertIsNotNone(rec_after)
            assert rec_after is not None
            self.assertEqual(rec_after.version, 3)
            self.assertEqual(rec_after.raw[4], 3)
            self.assertEqual(rec_after.raw[0x05:0x18], story_hdr)
            self.assertEqual(rec_after.raw[0xA1:0xF8], garden_local)
            self.assertEqual(rec_after.save_seq, 100)
            self.assertEqual(rec_after.ring_bank, 4321)
            stored_crc = struct.unpack_from("<H", rec_after.raw, 0xFC)[0]
            self.assertEqual(stored_crc, crc16_ccitt_ngpc(rec_after.raw[:0xFC]))

            got1, meta1, _ = inspect_devanced_flash(p)
            self.assertIsNotNone(got1)
            assert got1 is not None
            self.assertEqual(got1.name, "CHEEZ")
            self.assertEqual(got1.swim_level, 15)
            self.assertEqual(meta1["version"], 3)

            # Remove Chao (authentic move out): must still preserve v3 and story header
            out_clear, _ = write_devanced_chao(p, None)
            rec_cleared = find_latest_ngpc_record(out_clear)
            self.assertIsNotNone(rec_cleared)
            assert rec_cleared is not None
            self.assertEqual(rec_cleared.raw[4], 3)
            self.assertEqual(rec_cleared.raw[0x05:0x18], story_hdr)
            self.assertEqual(rec_cleared.save_seq, 101)

    def test_vmu_filesystem_game_and_data_allocation(self) -> None:
        vmu = VmuImage.create_formatted()
        self.assertEqual(vmu.free_blocks(), 200)

        game_blob = bytes([0xAA]) * (128 * 512)
        e_game = vmu.inject_file(VMU_NAME_SA2_VM, game_blob, is_game=True)
        self.assertEqual(e_game.first_block, 0)
        self.assertEqual(e_game.block_count, 128)
        self.assertEqual(vmu.free_blocks(), 72)

        data_blob = bytes([0x55]) * (10 * 512)
        e_data = vmu.inject_file("TESTDATA_001", data_blob, is_game=False)
        self.assertEqual(e_data.first_block, 199)
        self.assertEqual(vmu.free_blocks(), 62)

        self.assertEqual(vmu.extract_file(VMU_NAME_SA2_VM), game_blob)
        self.assertEqual(vmu.extract_file("TESTDATA_001"), data_blob)

        # DCI + VMI round-trip
        dci = build_dci(data_blob, "TESTDATA_001", is_game=False)
        entry, unpacked = parse_dci(dci)
        self.assertEqual(entry.filename, "TESTDATA_001")
        self.assertEqual(unpacked, data_blob)

        vmi = build_vmi("TEST01", len(data_blob), "TESTDATA_001", "Test Save")
        self.assertEqual(len(vmi), 108)

    def test_vmu_game_inject_relocates_fragmented_data(self) -> None:
        vmu = VmuImage.create_formatted()
        # Fill blocks 199..60 with a 140-block spacer so SONIC2___ALF lands at blocks 59..30 (occupies block 47)
        spacer_blob = bytes([0x11]) * (140 * 512)
        vmu.inject_file("FILLER__DATA", spacer_blob, is_game=False)

        alf_blob = bytes([(i * 13 + 7) & 0xFF for i in range(30 * 512)])
        e_alf_before = vmu.inject_file(VMU_NAME_SA2_ALF, alf_blob, is_game=False)
        self.assertEqual(e_alf_before.first_block, 59)

        # Free upper spacer: only 30 DATA blocks remain (<= 72), but block 47 is occupied
        self.assertTrue(vmu.delete_file("FILLER__DATA"))
        self.assertEqual(vmu.free_blocks(), 170)

        game_blob = bytes([0xCC]) * (128 * 512)
        e_game = vmu.inject_file(VMU_NAME_SA2_VM, game_blob, is_game=True)
        self.assertEqual(e_game.first_block, 0)
        self.assertEqual(e_game.block_count, 128)
        self.assertEqual(vmu.extract_file(VMU_NAME_SA2_VM), game_blob)

        e_alf_after = vmu.find_entry(VMU_NAME_SA2_ALF)
        self.assertIsNotNone(e_alf_after)
        assert e_alf_after is not None
        self.assertGreaterEqual(e_alf_after.first_block, 128)
        self.assertEqual(e_alf_after.block_count, e_alf_before.block_count)
        self.assertEqual(e_alf_after.copy_protect, e_alf_before.copy_protect)
        self.assertEqual(e_alf_after.timestamp_bcd, e_alf_before.timestamp_bcd)
        self.assertEqual(e_alf_after.header_offset, e_alf_before.header_offset)
        self.assertEqual(vmu.extract_file(VMU_NAME_SA2_ALF), alf_blob)
        self.assertEqual(vmu.free_blocks(), 200 - 128 - 30)

    def test_vmu_game_inject_full_card_preserves_vmu_and_gives_helpful_error(self) -> None:
        vmu = VmuImage.create_formatted()
        # 153 blocks of DATA leaves 47 free blocks (blocks 47..199 occupied)
        data_blob = bytes([0x5A]) * (153 * 512)
        vmu.inject_file("BIG_SAVE_001", data_blob, is_game=False)
        self.assertEqual(vmu.free_blocks(), 47)

        before = bytes(vmu.buf)
        game_blob = bytes([0xDD]) * (128 * 512)
        with self.assertRaises(ValueError) as ctx:
            vmu.inject_file(VMU_NAME_SA2_VM, game_blob, is_game=True)

        msg = str(ctx.exception)
        self.assertIn("Put Directly in Garden", msg)
        self.assertIn("+ Blank VMU", msg)
        self.assertNotIn("\u2013", msg)
        self.assertNotIn("\u2014", msg)
        self.assertEqual(bytes(vmu.buf), before)

    def test_ngpc_record_roundtrip(self) -> None:
        chao = CanonicalChao(
            name="POCKET",
            chao_type=0x06,
            happiness=75,
            belly=90,
            swim_level=12,
            fly_level=34,
            run_level=56,
            power_level=78,
            stamina_level=21,
            swim_points=1234,
            fly_points=3456,
            run_points=5678,
            power_points=7890,
            stamina_points=2110,
            swim_grade=5,
            fly_grade=4,
            run_grade=3,
            power_grade=2,
            stamina_grade=1,
            alignment=0.65,
            color=4,
            shiny=1,
            monotone=1,
            origin="NGPC",
        )
        rec = build_ngpc_record(chao, ring_bank=12345)
        self.assertEqual(len(rec), 256)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.ngf"
            p.write_bytes(rec)
            parsed, meta = read_ngpc_chao(p)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(meta["ring_bank"], 12345)
            self.assertEqual(parsed.name, "POCKET")
            self.assertEqual(parsed.swim_level, 12)
            self.assertEqual(parsed.power_level, 78)
            self.assertEqual(parsed.swim_grade, 5)
            self.assertAlmostEqual(parsed.alignment, 0.65, places=2)

    def test_gui_headless_smoke_and_flash_save(self) -> None:
        from chao_bridge.gui import ChaoBridgeApp

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            flash_save = td_path / "oli_fixture.flash"
            oli = CanonicalChao(name="OLI", chao_type=0x02, power_level=4, happiness=40, origin="NGPC")
            flash_save.write_bytes(build_ngpc_record(oli, ring_bank=250))

            self.assertEqual(detect_file_kind(flash_save), "ngpc")
            summary = list_save_slots(flash_save)
            self.assertEqual(summary.kind, "ngpc")
            self.assertIsNotNone(summary.slots[0].chao)
            assert summary.slots[0].chao is not None
            self.assertEqual(summary.slots[0].chao.name, "OLI")
            self.assertEqual(summary.slots[0].chao.power_level, 4)

            cfg_path = td_path / "cfg.json"
            cfg = load_config(cfg_path)
            cfg.authentic_move = False
            save_config(cfg, cfg_path)
            cfg2 = load_config(cfg_path)
            self.assertFalse(cfg2.authentic_move)

            import tkinter as tk
            try:
                app = ChaoBridgeApp()
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable: {exc}")
            try:
                app.withdraw()
                app._load_into_pane(app.left_pane, flash_save)
                self.assertEqual(app.chao_card.name_lbl.cget("text"), "OLI")
                if REF_ROOT.exists():
                    b2 = REF_ROOT / "console_bios" / "dc" / "vmu_save_B2.bin"
                    app._load_into_pane(app.right_pane, b2)
                    self.assertEqual(len(app.right_pane.summary.slots), 24)
                    prev = preview_transfer(
                        source=flash_save,
                        dest=b2,
                        target="dc-sa2-vm",
                    )
                    self.assertIsNotNone(prev.chao)
                app.update_idletasks()
            finally:
                app.destroy()


@unittest.skipUnless(REF_ROOT.exists(), "Local sonic-devanced reference dumps not present")
class TestRealDumpIntegration(unittest.TestCase):
    def test_read_real_gba_saves(self) -> None:
        gba_dir = REF_ROOT / "chao" / "saves" / "gba"
        cases = [
            ("Sonic Pinball Party (USA) (En,Ja,Fr,De,Es,It).srm", "Two-cut", 0x1965),
            ("sonic-advance-2.3031.sps", "Sleepy", 0x1965),
            ("sonic-advance-2.3681.xps", "Knux", 0x1965),
            ("sonic-advance-2.5020.sps", "MetlSnc", 0x1965),
        ]
        for fn, expected_name, expected_magic in cases:
            chao, meta = read_gba_chao(gba_dir / fn)
            self.assertIsNotNone(chao, fn)
            assert chao is not None
            self.assertEqual(chao.name, expected_name, fn)
            self.assertEqual(meta["magic"], expected_magic, fn)

    def test_read_real_dreamcast_vmus(self) -> None:
        dc_dir = REF_ROOT / "console_bios" / "dc"
        vmu_b2 = VmuImage.from_file(dc_dir / "vmu_save_B2.bin")
        sa2_slots = read_sa2_alf_slots(vmu_b2.extract_file(VMU_NAME_SA2_ALF))
        self.assertEqual(sa2_slots[0][1].name, "Scrappy")
        self.assertEqual(sa2_slots[1][1].name, "Trebor")

        vmu_d1 = VmuImage.from_file(dc_dir / "vmu_save_D1.bin")
        c_d1 = read_sa2_vm_capsule(vmu_d1.extract_file(VMU_NAME_SA2_VM))
        self.assertIsNotNone(c_d1)
        assert c_d1 is not None
        self.assertEqual(c_d1.name, "Zhane")

        vmu_b1 = VmuImage.from_file(dc_dir / "vmu_save_B1.bin")
        sa1_slots = read_sa1_alf_slots(vmu_b1.extract_file(VMU_NAME_SA1_ALF))
        self.assertGreaterEqual(len(sa1_slots), 1)
        self.assertEqual(sa1_slots[0][1].swim_points, 62)

    def test_end_to_end_gba_to_dc_transporter_and_back_with_sidecar(self) -> None:
        gba_dir = REF_ROOT / "chao" / "saves" / "gba"
        cap_dir = REF_ROOT / "chao" / "vmu_capsules"

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # 1. Start with a real GBA Character Chao ('Knux', type 0x18) from sonic-advance-2.3681.xps
            src_xps = gba_dir / "sonic-advance-2.3681.xps"
            dst_vmu = td_path / "flycast_A1.bin"
            donor_cap = cap_dir / "ChaoAdventure2.vms"
            export_dir = td_path / "exports"

            logs = transfer_chao(
                source=src_xps,
                dest=dst_vmu,
                target="dc-sa2-vm",
                donor=donor_cap,
                export_vmi_dci_dir=export_dir,
                force=True,
                ignore_in_use=True,
            )
            self.assertTrue(any("Character Chao" in l for l in logs))
            self.assertTrue((export_dir / "CHAOADV2.VMS").exists())
            self.assertTrue((export_dir / "CHAOADV2.VMI").exists())
            self.assertTrue((export_dir / "CHAOADV2.DCI").exists())

            # Verify Chao inside Flycast VMU image
            vmu = VmuImage.from_file(dst_vmu)
            dc_chao = read_sa2_vm_capsule(vmu.extract_file(VMU_NAME_SA2_VM))
            self.assertIsNotNone(dc_chao)
            assert dc_chao is not None
            self.assertEqual(dc_chao.name, "Knux")
            self.assertEqual(dc_chao.chao_type, 0x05)  # SA2 fallback from SA2B-only 0x18
            self.assertEqual(dc_chao.swim_level, 99)
            self.assertEqual(dc_chao.run_level, 99)

            # 2. Round-trip back from Dreamcast VMU -> GBA .srm with sidecar restore
            donor_gba = td_path / "pinball_copy.srm"
            shutil.copy2(gba_dir / "Sonic Pinball Party (USA) (En,Ja,Fr,De,Es,It).srm", donor_gba)
            sidecar = dst_vmu.with_suffix(".bin.chao.json")
            self.assertTrue(sidecar.exists())

            transfer_chao(
                source=dst_vmu,
                dest=donor_gba,
                target="gba",
                sidecar_restore=sidecar,
                copy_only=True,
                ignore_in_use=True,
            )
            returned, _ = read_gba_chao(donor_gba)
            self.assertIsNotNone(returned)
            assert returned is not None
            self.assertEqual(returned.name, "Knux")
            self.assertEqual(returned.chao_type, 0x18)  # Restored by sidecar!
            self.assertEqual(returned.swim_level, 99)
            self.assertEqual(returned.fly_level, 99)
            self.assertEqual(returned.run_level, 99)

    def test_authentic_move_clears_gba_source_and_creates_backup(self) -> None:
        gba_dir = REF_ROOT / "chao" / "saves" / "gba"
        cap_dir = REF_ROOT / "chao" / "vmu_capsules"

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            src_srm = td_path / "pinball.srm"
            shutil.copy2(gba_dir / "Sonic Pinball Party (USA) (En,Ja,Fr,De,Es,It).srm", src_srm)
            dst_vmu = td_path / "flycast_move.bin"

            transfer_chao(
                source=src_srm,
                dest=dst_vmu,
                target="dc-sa2-vm",
                donor=cap_dir / "ChaoAdventure2.vms",
                copy_only=False,  # Authentic Move (default)
                force=True,
                ignore_in_use=True,
            )

            # Timestamped backup exists and still has Two-cut
            baks = sorted(td_path.glob("pinball.srm.*.bak"))
            self.assertEqual(len(baks), 1)
            bak = baks[0]
            bak_chao, _ = read_gba_chao(bak)
            self.assertIsNotNone(bak_chao)
            assert bak_chao is not None
            self.assertEqual(bak_chao.name, "Two-cut")

            # Source GBA save now has empty Chao slot (rings preserved!)
            after_chao, after_meta = read_gba_chao(src_srm)
            self.assertIsNone(after_chao)
            self.assertEqual(after_meta["rings"], 156)

            # Destination VMU has Two-cut
            vmu = VmuImage.from_file(dst_vmu)
            moved = read_sa2_vm_capsule(vmu.extract_file(VMU_NAME_SA2_VM))
            self.assertIsNotNone(moved)
            assert moved is not None
            self.assertEqual(moved.name, "Two-cut")

    def test_direct_alf_injection_sa2_and_sa1(self) -> None:
        gba_dir = REF_ROOT / "chao" / "saves" / "gba"
        dc_dir = REF_ROOT / "console_bios" / "dc"

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            vmu_b2 = td_path / "vmu_b2.bin"
            shutil.copy2(dc_dir / "vmu_save_B2.bin", vmu_b2)
            transfer_chao(
                source=gba_dir / "sonic-advance-2.3031.sps",
                dest=vmu_b2,
                target="dc-sa2-alf",
                copy_only=True,
                force=True,
                ignore_in_use=True,
            )
            slots = read_sa2_alf_slots(VmuImage.from_file(vmu_b2).extract_file(VMU_NAME_SA2_ALF))
            names = [c.name for _, c in slots]
            self.assertIn("Scrappy", names)
            self.assertIn("Sleepy", names)

            # Direct SA1 ALF injection
            vmu_b1 = td_path / "vmu_b1.bin"
            shutil.copy2(dc_dir / "vmu_save_B1.bin", vmu_b1)
            before_cnt = len(read_sa1_alf_slots(VmuImage.from_file(vmu_b1).extract_file(VMU_NAME_SA1_ALF)))
            transfer_chao(
                source=gba_dir / "sonic-advance-2.3031.sps",
                dest=vmu_b1,
                target="dc-sa1-alf",
                copy_only=True,
                ignore_in_use=True,
            )
            after_cnt = len(read_sa1_alf_slots(VmuImage.from_file(vmu_b1).extract_file(VMU_NAME_SA1_ALF)))
            self.assertEqual(after_cnt, before_cnt + 1)
            self.assertIn("SONICADV_ALF", inspect_path(vmu_b1))

    def test_gamecube_gci_checksum_and_multihop_consistency(self) -> None:
        gc_dir = REF_ROOT / "chao" / "saves" / "gamecube"
        gba_dir = REF_ROOT / "chao" / "saves" / "gba"
        dc_dir = REF_ROOT / "chao" / "saves" / "dreamcast"

        # Verify all 6 real GameCube .gci saves pass exact checksum verification
        for gci in sorted(gc_dir.glob("*.gci")):
            self.assertTrue(verify_gc_gci_checksum(gci.read_bytes()), gci.name)

        # Multi-hop NGPC -> DC SA2 -> GC SA2B -> GBA -> GC SADX -> DC SA2 -> NGPC round-trip
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f_ngpc = tmp / "work.flash"
            f_gba = tmp / "work.srm"
            f_dc = tmp / "work.dci"
            f_sa2b = tmp / "work_sa2b.gci"
            f_sadx = tmp / "work_sadx.gci"

            start_chao = CanonicalChao(
                name="X-2",
                chao_type=0x02,
                happiness=72,
                belly=80,
                swim_level=1,
                fly_level=1,
                run_level=0,
                power_level=0,
                stamina_level=0,
                swim_exp=0,
                fly_exp=0,
                run_exp=30,
                power_exp=50,
                stamina_exp=40,
                swim_grade=2,
                fly_grade=2,
                run_grade=2,
                power_grade=2,
                stamina_grade=2,
                origin="NGPC",
            )
            f_ngpc.write_bytes(build_ngpc_record(start_chao, ring_bank=175))
            shutil.copy2(gba_dir / "Sonic Pinball Party (USA) (En,Ja,Fr,De,Es,It).srm", f_gba)
            shutil.copy2(dc_dir / "sonic-adventure-2.25713.dci", f_dc)
            shutil.copy2(gc_dir / "sonic-adventure-2.2154.gci", f_sa2b)
            shutil.copy2(gc_dir / "sonic-adventure.2956.gci", f_sadx)

            hops = [
                (f_ngpc, None, f_dc,   "dc-sa2-alf", 12),
                (f_dc,   12,   f_sa2b, "gc-sa2b",    15),
                (f_sa2b, 15,   f_gba,  "gba",        None),
                (f_gba,  None, f_sadx, "gc-sadx",    15),
                (f_sadx, 15,   f_dc,   "dc-sa2-alf", 13),
                (f_dc,   13,   f_gba,  "gba",        None),
                (f_gba,  None, f_ngpc, "ngpc",       None),
            ]
            for src, s_slot, dst, tgt, d_slot in hops:
                transfer_chao(
                    source=src,
                    dest=dst,
                    target=tgt,
                    source_slot=s_slot,
                    dest_slot=d_slot,
                    force=True,
                    ignore_in_use=True,
                )
                if tgt in ("gc-sa2b", "gc-sadx"):
                    self.assertTrue(verify_gc_gci_checksum(dst.read_bytes()))

            final_chao, meta = read_ngpc_chao(f_ngpc)
            self.assertIsNotNone(final_chao)
            assert final_chao is not None
            self.assertEqual(meta["ring_bank"], 175)
            self.assertEqual(final_chao.name, "X-2")
            self.assertEqual(final_chao.happiness, 72)
            self.assertEqual(
                (final_chao.swim_level, final_chao.fly_level, final_chao.run_level, final_chao.power_level, final_chao.stamina_level),
                (1, 1, 0, 0, 0),
            )
            self.assertEqual(
                (final_chao.swim_exp, final_chao.fly_exp, final_chao.run_exp, final_chao.power_exp, final_chao.stamina_exp),
                (0, 0, 30, 50, 40),
            )
            self.assertEqual(
                (final_chao.swim_grade, final_chao.fly_grade, final_chao.run_grade, final_chao.power_grade, final_chao.stamina_grade),
                (2, 2, 2, 2, 2),
            )


class TestT3GoldenVectors(unittest.TestCase):
    GOLDEN_DIR = Path(__file__).resolve().parents[2] / "spec" / "golden"

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[2] / "spec" / "golden" / "gba_tcg_sector_child.bin").is_file(),
        "optional local spec/golden vectors absent",
    )
    def test_gba_to_sndv_v4_to_gba_byte_exact(self) -> None:
        from chao_bridge.ngpc_tcg import (
            NGPC_VERSION_V4,
            find_latest_ngpc_record,
            gba_sector_to_sndv_v4,
            parse_ngpc_record,
            sndv_v4_to_gba_sector,
        )

        gba_sec = (self.GOLDEN_DIR / "gba_tcg_sector_child.bin").read_bytes()
        expected_v4 = (self.GOLDEN_DIR / "sndv_v4_from_gba.bin").read_bytes()

        v4 = gba_sector_to_sndv_v4(gba_sec)
        self.assertEqual(v4, expected_v4)

        rec = find_latest_ngpc_record(v4)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec.version, NGPC_VERSION_V4)
        self.assertEqual(rec.ring_bank, 500)

        chao = parse_ngpc_record(rec)
        self.assertIsNotNone(chao)
        assert chao is not None
        self.assertEqual(chao.name, "MINAN")
        self.assertEqual((chao.swim_level, chao.fly_level, chao.run_level, chao.power_level, chao.stamina_level), (5, 3, 8, 4, 6))
        self.assertEqual((chao.swim_grade, chao.fly_grade, chao.run_grade, chao.power_grade, chao.stamina_grade), (3, 0, 2, 4, 1))

        gba_rt = sndv_v4_to_gba_sector(v4)
        self.assertEqual(gba_rt, gba_sec)

    @unittest.skipUnless(
        (Path(__file__).resolve().parents[2] / "spec" / "golden" / "sndv_v3_devanced_story.bin").is_file(),
        "optional local spec/golden vectors absent",
    )
    def test_sndv_v3_to_v4_migration_preserves_devanced_story(self) -> None:
        from chao_bridge.ngpc_tcg import NGPC_VERSION_V4, find_latest_ngpc_record, migrate_v3_to_v4, parse_ngpc_record

        v3 = (self.GOLDEN_DIR / "sndv_v3_devanced_story.bin").read_bytes()
        expected_v4 = (self.GOLDEN_DIR / "sndv_v4_migrated_from_v3.bin").read_bytes()

        migrated = migrate_v3_to_v4(v3)
        self.assertEqual(migrated, expected_v4)
        # 0 story-progress loss across bytes 0x05..0x17
        self.assertEqual(migrated[0x05:0x18], v3[0x05:0x18])

        rec = find_latest_ngpc_record(migrated)
        self.assertIsNotNone(rec)
        assert rec is not None
        self.assertEqual(rec.version, NGPC_VERSION_V4)
        self.assertEqual(rec.ring_bank, 777)

        chao = parse_ngpc_record(rec)
        self.assertIsNotNone(chao)
        assert chao is not None
        self.assertEqual(chao.name, "TAILS")
        self.assertEqual(chao.fly_level, 7)


class TestOverhaulFeatures(unittest.TestCase):
    """Comprehensive tests for full charset, unhatched eggs, Passport, Undo, discovery, and GUI."""

    FIXTURE_FLASH = Path(__file__).resolve().parent / "fixtures" / "tcg_standalone.flash"

    def test_full_eu_jp_charset_roundtrip(self) -> None:
        samples = [
            "SHADOW",
            "Éclair",
            "Niños!",
            "チャオ★",
            "ソニック♪",
            "ヴーッ",
            "Müller",
            "「テスト」",
        ]
        for s in samples:
            enc = encode_sa2_name(s, 7)
            self.assertEqual(len(enc), 7)
            self.assertEqual(decode_sa2_name(enc), s)

    def test_real_tcg_standalone_flash_coexisting_chao_and_egg(self) -> None:
        from chao_bridge.ngpc_tcg import clear_ngpc_chao, clear_ngpc_egg, read_ngpc_slots, write_ngpc_egg

        self.assertTrue(self.FIXTURE_FLASH.is_file())
        chao, egg, meta = read_ngpc_slots(self.FIXTURE_FLASH)
        self.assertIsNotNone(chao)
        self.assertIsNotNone(egg)
        assert chao is not None and egg is not None
        self.assertEqual(chao.name, "Cheeky")
        self.assertTrue(egg.is_egg)
        self.assertEqual(meta["version"], 2)
        self.assertEqual(meta["ring_bank"], 20)

        # Moving/clearing ONLY the egg preserves active Chao "Cheeky" and NGF header
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tcg.flash"
            orig_bytes = self.FIXTURE_FLASH.read_bytes()
            p.write_bytes(orig_bytes)

            p.write_bytes(clear_ngpc_egg(p))
            self.assertEqual(p.read_bytes()[:16], orig_bytes[:16])
            c2, e2, m2 = read_ngpc_slots(p)
            self.assertIsNotNone(c2)
            assert c2 is not None
            self.assertEqual(c2.name, "Cheeky")
            self.assertIsNone(e2)
            self.assertGreater(m2["save_seq"], meta["save_seq"])

            # Inject a Sky Blue Egg (egg_id=5) and verify active Chao stays intact
            sky_egg = CanonicalChao(name="", chao_type=0x01, color=4, egg_color=4, origin="GBA_TCG")
            p.write_bytes(write_ngpc_egg(p, sky_egg))
            c3, e3, _ = read_ngpc_slots(p)
            self.assertIsNotNone(c3)
            self.assertIsNotNone(e3)
            assert c3 is not None and e3 is not None
            self.assertEqual(c3.name, "Cheeky")
            self.assertTrue(e3.is_egg)

            # Clearing ONLY the active Chao preserves the coexisting Egg
            p.write_bytes(clear_ngpc_chao(p))
            c4, e4, _ = read_ngpc_slots(p)
            self.assertIsNone(c4)
            self.assertIsNotNone(e4)

    def test_dc_sa2_and_sa1_jewel_egg_fallback_and_restore(self) -> None:
        from chao_bridge.model import apply_dropped_traits

        gold_egg = CanonicalChao(
            name="",
            chao_type=0x01,
            garden=1,
            color=1,
            egg_color=1,
            jewel=0x0C,  # Gold
            origin="GC_SA2B",
        )
        # DC SA2 fallback
        adapted_sa2, rep_sa2 = adapt_for_target(gold_egg, "dc-sa2-alf")
        self.assertEqual(adapted_sa2.jewel, 0)
        self.assertEqual(adapted_sa2.egg_color, 1)  # Yellow
        self.assertEqual(rep_sa2.dropped_traits.get("jewel"), 0x0C)

        # Restore when returning to GC SA2B
        restored, msgs = apply_dropped_traits(adapted_sa2, rep_sa2.dropped_traits, target="gc-sa2b")
        self.assertEqual(restored.jewel, 0x0C)
        self.assertTrue(any("jewel" in m for m in msgs))

        # DC SA1 fallback
        adapted_sa1, rep_sa1 = adapt_for_target(gold_egg, "dc-sa1-alf")
        self.assertEqual(adapted_sa1.jewel, 0)
        self.assertEqual(adapted_sa1.egg_color, 1)
        self.assertEqual(rep_sa1.dropped_traits.get("jewel"), 0x0C)

        # NGPC TCG2 verbatim sector does NOT emit false evolution_floats warning
        evo_chao = CanonicalChao(
            name="ソニック",
            chao_type=0x0E,
            run_power=-0.5,
            swim_fly=0.3,
            magnitude=0.9,
            lifespan1=1500,
            lifespan2=1800,
            origin="GC_SA2B",
        )
        _, rep_ngpc = adapt_for_target(evo_chao, "ngpc")
        self.assertNotIn("evolution_floats", rep_ngpc.dropped_traits)

    def test_verified_move_undo_and_passport_isolated(self) -> None:
        from chao_bridge import history
        from chao_bridge.ngpc_tcg import read_ngpc_slots

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_dir = td_path / "appdata"
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(data_dir)
            try:
                src = td_path / "src.flash"
                dst = td_path / "dst.flash"
                src_orig = self.FIXTURE_FLASH.read_bytes()
                dst_orig = bytearray(src_orig)
                src.write_bytes(src_orig)
                dst.write_bytes(dst_orig)

                # Clear dst egg so we have a clean empty egg destination
                from chao_bridge.ngpc_tcg import clear_ngpc_egg

                dst.write_bytes(clear_ngpc_egg(dst))
                dst_before_move = dst.read_bytes()

                logs = transfer_chao(
                    source=src,
                    dest=dst,
                    target="ngpc",
                    source_egg=True,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(any("Verified" in l or "verified" in l.lower() or "Egg" in l for l in logs))
                # Source egg cleared, active Chao "Cheeky" untouched
                sc, se, _ = read_ngpc_slots(src)
                self.assertIsNotNone(sc)
                self.assertIsNone(se)
                # Dest now has egg
                dc, de, _ = read_ngpc_slots(dst)
                self.assertIsNotNone(dc)
                self.assertIsNotNone(de)

                # Backups & Passport populated
                self.assertGreaterEqual(len(history.list_backups()), 1)
                self.assertGreaterEqual(len(history.list_passports()), 1)

                # Undo restores BOTH files byte-for-byte
                undo_logs = history.undo_last_transfer()
                self.assertTrue(undo_logs)
                self.assertEqual(src.read_bytes(), src_orig)
                self.assertEqual(dst.read_bytes(), dst_before_move)
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

    def test_discovery_magic_and_inuse_process_guard(self) -> None:
        from chao_bridge.discovery import discover_saves
        from chao_bridge.inuse import check_safe_to_write

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # Misleading extension (.dat) still detected as NGPC TCG2 by binary magic!
            misleading = d / "my_garden.dat"
            misleading.write_bytes(self.FIXTURE_FLASH.read_bytes())
            # Ignored backup file
            bak = d / "my_garden.flash.bak"
            bak.write_bytes(self.FIXTURE_FLASH.read_bytes())

            found = discover_saves(extra_scan_dirs=[str(d)], include_defaults=False)
            paths = {f.path.resolve() for f in found}
            self.assertIn(misleading.resolve(), paths)
            self.assertNotIn(bak.resolve(), paths)
            match = [f for f in found if f.path.resolve() == misleading.resolve()][0]
            self.assertEqual(match.kind, "ngpc")

            # Mocked tasklist detects running ares.exe
            def fake_tasklist(cmd):
                return '"ares.exe","1234","Console","1","50,000 K"\n'

            warnings = check_safe_to_write(
                [(misleading, "ngpc")],
                check_processes=True,
                runner=fake_tasklist,
            )
            self.assertTrue(any("ares" in (w.process_name or "").lower() for w in warnings))

    def test_gui_overhaul_smoke_with_gc_and_egg(self) -> None:
        import tkinter as tk
        from chao_bridge.gui import ChaoBridgeApp

        try:
            app = ChaoBridgeApp()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        try:
            app.update_idletasks()
            # Load real NGPC TCG2 fixture (has active Chao + Egg)
            app._load_into_pane(app.left_pane, self.FIXTURE_FLASH)
            labels = [s.label for s in app.left_pane.summary.slots] if app.left_pane.summary else []
            self.assertTrue(any("Cheeky" in lbl for lbl in labels))
            self.assertTrue(any("Egg" in lbl for lbl in labels))

            # Load GameCube .gci if reference saves exist
            gc_dir = REF_CHAO_ROOT / "saves" / "gamecube"
            gc_files = sorted(gc_dir.glob("sonic-adventure-2.*.gci")) if gc_dir.exists() else []
            if gc_files:
                app._load_into_pane(app.right_pane, gc_files[0])
                self.assertIsNotNone(app.right_pane.summary)
                self.assertEqual(app.right_pane.summary.kind, "gc-gci")
                self.assertEqual(len(app.right_pane.summary.slots), 24)

            # Switch across tabs cleanly
            app.tab_passport.refresh()
            app.tab_backups.refresh()
            app.update_idletasks()
        finally:
            app.destroy()

    def test_pc_steam_sadx_synthetic_roundtrip_and_guards(self) -> None:
        from chao_bridge.discovery import classify_save_bytes
        from chao_bridge.inuse import check_safe_to_write
        from chao_bridge.pc_chao import (
            PC_SADX_SIZE,
            clear_pc_sadx_slot,
            fix_pc_sadx_checksum,
            patch_pc_sadx_slot,
            read_pc_sadx_slots,
            verify_pc_sadx_checksum,
        )

        # Build a clean synthetic 51,232 B little-endian Steam SADX save
        buf = bytearray(PC_SADX_SIZE)
        buf[0:4] = b"\x11\x22\x33\x44"
        fix_pc_sadx_checksum(buf)
        self.assertTrue(verify_pc_sadx_checksum(buf))
        self.assertEqual(classify_save_bytes(bytes(buf))[0], "pc-sadx")

        chao_in = CanonicalChao(
            name="チャオ★",
            chao_type=0x02,
            garden=4,
            swim_level=12,
            swim_points=1234,
            happiness=42,
            alignment=0.5,
            color=5,
            origin="NGPC",
        )
        egg_in = CanonicalChao(name="", chao_type=0x01, garden=4, color=4, egg_color=4, origin="GBA_TCG")

        raw1, s0 = patch_pc_sadx_slot(bytes(buf), chao_in)
        raw2, s1 = patch_pc_sadx_slot(raw1, egg_in)
        self.assertEqual((s0, s1), (0, 1))
        self.assertTrue(verify_pc_sadx_checksum(raw2))

        slots = dict(read_pc_sadx_slots(raw2))
        self.assertEqual(slots[0].name, "チャオ★")
        self.assertEqual(slots[0].swim_points, 1234)
        self.assertEqual(slots[0].happiness, 42)
        self.assertAlmostEqual(slots[0].alignment, 0.5, places=3)
        self.assertTrue(slots[1].is_egg)
        self.assertEqual(slots[1].egg_color, 4)

        cleared = clear_pc_sadx_slot(raw2, 0)
        self.assertTrue(verify_pc_sadx_checksum(cleared))
        self.assertNotIn(0, dict(read_pc_sadx_slots(cleared)))
        self.assertIn(1, dict(read_pc_sadx_slots(cleared)))

        # Process guard blocks while Sonic Adventure DX.exe is running
        warnings = check_safe_to_write(
            [(Path("SonicAdventureChaoGarden.snc"), "pc-sadx")],
            check_processes=True,
            runner=lambda _cmd: '"Sonic Adventure DX.exe","4321","Console","1","200,000 K"\n',
        )
        self.assertTrue(any("sonic adventure dx" in (w.process_name or "").lower() for w in warnings))

        # Full CLI transfer NGPC TCG2 -> PC SADX .snc + Undo
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(tp / "appdata")
            try:
                src = tp / "src.flash"
                dst = tp / "SonicAdventureChaoGarden.snc"
                src.write_bytes(self.FIXTURE_FLASH.read_bytes())
                dst.write_bytes(bytes(buf))
                transfer_chao(src, dst, target="pc-sadx", copy_only=True, ignore_in_use=True)
                self.assertEqual(detect_file_kind(dst), "pc-sadx")
                self.assertTrue(verify_pc_sadx_checksum(dst.read_bytes()))
                got = read_pc_sadx_slots(dst)
                self.assertEqual(got[0][1].name, "Cheeky")
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

    def test_real_pc_steam_sadx_readonly_if_present(self) -> None:
        from chao_bridge.pc_chao import read_pc_sadx_slots, verify_pc_sadx_checksum

        real_snc = (
            Path.home()
            / "OneDrive"
            / "Documents"
            / "SEGA"
            / "Sonic Adventure DX"
            / "SAVEDATA"
            / "SonicAdventureChaoGarden.snc"
        )
        if not real_snc.is_file():
            self.skipTest("Steam SADX save not present on this machine")
        raw = real_snc.read_bytes()
        self.assertTrue(verify_pc_sadx_checksum(raw))
        slots = dict(read_pc_sadx_slots(raw))
        self.assertIn(0, slots)
        self.assertEqual(slots[0].name, "Meegi")

    def test_pc_steam_sa2_synthetic_roundtrip_and_guards(self) -> None:
        from chao_bridge.discovery import classify_save_bytes
        from chao_bridge.gc_chao import fix_gc_chao_checksum
        from chao_bridge.inuse import check_safe_to_write
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SUM_OFF,
            clear_pc_sa2_slot,
            patch_pc_sa2_slot,
            read_pc_sa2_slots,
            verify_pc_sa2_checksum,
        )

        # Build a clean synthetic 65,536 B little-endian Steam SA2 SONIC2B__ALF
        buf = bytearray(PC_SA2_SIZE)
        header = b"SONIC ADVENTURE 2 BATTLE        CHAO GARDEN DATA"
        buf[: len(header)] = header
        buf[0x3044:0x3048] = b"\xAA\xBB\xCC\xDD"
        fix_gc_chao_checksum(buf, PC_SA2_SUM_OFF)
        self.assertTrue(verify_pc_sa2_checksum(buf))
        self.assertEqual(classify_save_bytes(bytes(buf))[0], "pc-sa2")

        # Main-story files must be cleanly rejected
        self.assertIsNone(classify_save_bytes(b"\x00" * 24576))
        self.assertIsNone(classify_save_bytes(b"\x00" * 1392))

        chao_in = CanonicalChao(
            name="チャオ★",
            chao_type=0x0E,
            garden=1,
            run_level=25,
            run_points=2550,
            happiness=75,
            alignment=0.8,
            color=6,
            origin="NGPC",
        )
        gold_egg = CanonicalChao(
            name="",
            chao_type=0x01,
            garden=1,
            color=1,
            egg_color=1,
            jewel=0x0C,
            origin="GC_SA2B",
        )
        raw1, s0 = patch_pc_sa2_slot(bytes(buf), chao_in)
        raw2, s1 = patch_pc_sa2_slot(raw1, gold_egg)
        self.assertEqual((s0, s1), (0, 1))
        self.assertTrue(verify_pc_sa2_checksum(raw2))

        slots = dict(read_pc_sa2_slots(raw2))
        self.assertEqual(slots[0].name, "チャオ★")
        self.assertEqual(slots[0].run_points, 2550)
        self.assertEqual(slots[0].happiness, 75)
        self.assertAlmostEqual(slots[0].alignment, 0.8, places=3)
        self.assertTrue(slots[1].is_egg)
        self.assertEqual(slots[1].jewel, 0x0C)

        cleared = clear_pc_sa2_slot(raw2, 0)
        self.assertTrue(verify_pc_sa2_checksum(cleared))
        self.assertNotIn(0, dict(read_pc_sa2_slots(cleared)))
        self.assertIn(1, dict(read_pc_sa2_slots(cleared)))

        # Process guard blocks while sonic2app.exe is running
        warnings = check_safe_to_write(
            [(Path("SONIC2B__ALF"), "pc-sa2")],
            check_processes=True,
            runner=lambda _cmd: '"sonic2app.exe","9876","Console","1","300,000 K"\n',
        )
        self.assertTrue(any("sonic2app" in (w.process_name or "").lower() for w in warnings))

        # Full CLI transfer NGPC TCG2 -> PC SA2 SONIC2B__ALF
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(tp / "appdata")
            try:
                src = tp / "src.flash"
                dst = tp / "SONIC2B__ALF"
                src.write_bytes(self.FIXTURE_FLASH.read_bytes())
                dst.write_bytes(bytes(buf))
                transfer_chao(src, dst, target="pc-sa2", copy_only=True, ignore_in_use=True)
                self.assertEqual(detect_file_kind(dst), "pc-sa2")
                self.assertTrue(verify_pc_sa2_checksum(dst.read_bytes()))
                got = read_pc_sa2_slots(dst)
                self.assertEqual(got[0][1].name, "Cheeky")
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

    def test_real_pc_steam_sa2_readonly_if_present(self) -> None:
        from chao_bridge.pc_chao import read_pc_sa2_slots, verify_pc_sa2_checksum

        real_alf = Path(
            r"T:\SteamLibrary\steamapps\common\Sonic Adventure 2\resource\gd_PC\SAVEDATA\SONIC2B__ALF"
        )
        if not real_alf.is_file():
            self.skipTest("Steam SA2 SONIC2B__ALF save not present on this machine")
        raw = real_alf.read_bytes()
        self.assertTrue(verify_pc_sa2_checksum(raw))
        slots = dict(read_pc_sa2_slots(raw))
        self.assertIn(0, slots)
        self.assertEqual(slots[0].chao_type, 0x02)

    def test_sadx_garden_mapping_and_slot_init(self) -> None:
        from chao_bridge.gc_chao import (
            GC_DATA_BASE,
            GC_SADX_SLOTS_BASE,
            GC_SADX_SUM_OFF,
            GC_SLOT_SIZE,
            GCI_HEADER_SIZE,
            GCI_TOTAL_SIZE,
            fix_gc_chao_checksum,
            patch_gc_chao_slot,
        )
        from chao_bridge.pc_chao import (
            PC_SADX_SIZE,
            PC_SADX_SLOTS_BASE,
            PC_SLOT_SIZE,
            fix_pc_sadx_checksum,
            patch_pc_sadx_slot,
        )

        # SA2B Chao in Dark Garden (0x03) and Egg in Neutral Garden (0x01)
        chao_dark = CanonicalChao(name="CREEPY", chao_type=0x07, garden=0x03, origin="GC_SA2B")
        egg_neut = CanonicalChao(name="", chao_type=0x01, garden=0x01, color=0, egg_color=0, origin="GC_SA2B")

        # 1. PC Steam SADX (LE)
        pc_buf = bytearray(PC_SADX_SIZE)
        gid = bytes.fromhex("79d2e86e")
        pc_buf[0:4] = gid
        fix_pc_sadx_checksum(pc_buf)

        pc_raw, s0 = patch_pc_sadx_slot(bytes(pc_buf), chao_dark)
        pc_raw, s1 = patch_pc_sadx_slot(pc_raw, egg_neut)

        for idx, is_egg in ((s0, False), (s1, True)):
            off = PC_SADX_SLOTS_BASE + idx * PC_SLOT_SIZE
            slot = pc_raw[off : off + PC_SLOT_SIZE]
            self.assertEqual(slot[0x81], 0x04)
            self.assertEqual(slot[0x438], 0x01)
            self.assertEqual(slot[0x90:0x94], gid)
            self.assertEqual(slot[0x94:0x98], b"\x00\x00\x00\x00")
            self.assertNotEqual(slot[0x98:0x9C], b"\x00\x00\x00\x00")
            self.assertEqual(slot[0x11C:0x124], b"\xFF" * 8)
            self.assertEqual(slot[0x4E4:0x4EC], b"\xFF" * 8)
            if not is_egg:
                self.assertEqual(struct.unpack_from("<I", slot, 0x4DC)[0], 0xFF)

        # 2. GameCube SADX (BE)
        gc_buf = bytearray(GCI_TOTAL_SIZE)
        gc_buf[8:36] = b"SONICADVENTURE_DX_CHAOGARDEN"
        gc_buf[GCI_HEADER_SIZE + GC_DATA_BASE : GCI_HEADER_SIZE + GC_DATA_BASE + 4] = gid
        payload = bytearray(gc_buf[GCI_HEADER_SIZE:])
        fix_gc_chao_checksum(payload, GC_SADX_SUM_OFF)
        gc_buf[GCI_HEADER_SIZE:] = payload

        gc_raw, gs0, _ = patch_gc_chao_slot(bytes(gc_buf), chao_dark)
        gc_raw, gs1, _ = patch_gc_chao_slot(gc_raw, egg_neut)

        for idx, is_egg in ((gs0, False), (gs1, True)):
            off = GCI_HEADER_SIZE + GC_SADX_SLOTS_BASE + idx * GC_SLOT_SIZE
            slot = gc_raw[off : off + GC_SLOT_SIZE]
            self.assertEqual(slot[0x81], 0x04)
            self.assertEqual(slot[0x438], 0x01)
            self.assertEqual(slot[0x90:0x94], gid)
            self.assertEqual(slot[0x94:0x98], b"\x00\x00\x00\x00")
            self.assertNotEqual(slot[0x98:0x9C], b"\x00\x00\x00\x00")
            self.assertEqual(slot[0x11C:0x124], b"\xFF" * 8)
            self.assertEqual(slot[0x4E4:0x4EC], b"\xFF" * 8)
            if not is_egg:
                self.assertEqual(struct.unpack_from(">I", slot, 0x4DC)[0], 0xFF)

    def test_sa2_garden_mapping_and_slot_init(self) -> None:
        from chao_bridge.dc_chao import SA2_CHAO_SIZE, patch_dc_sa2_slot
        from chao_bridge.gc_chao import (
            GC_DATA_BASE,
            GC_SA2B_SLOTS_BASE,
            GC_SA2B_SUM_OFF,
            GC_SLOT_SIZE,
            GCI_HEADER_SIZE,
            GCI_TOTAL_SIZE,
            fix_gc_chao_checksum,
            patch_gc_chao_slot,
        )
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SLOTS_BASE,
            PC_SA2_SUM_OFF,
            PC_SLOT_SIZE,
            patch_pc_sa2_slot,
        )

        chao_sadx = CanonicalChao(name="Meegi", chao_type=0x02, garden=0x04, origin="PC_SADX")
        gid = bytes.fromhex("fbf250e5")

        # 1. PC Steam SA2 (LE)
        pc_buf = bytearray(PC_SA2_SIZE)
        pc_buf[0x3044:0x3048] = gid
        fix_gc_chao_checksum(pc_buf, PC_SA2_SUM_OFF)
        pc_raw, s0 = patch_pc_sa2_slot(bytes(pc_buf), chao_sadx)
        slot = pc_raw[PC_SA2_SLOTS_BASE + s0 * PC_SLOT_SIZE : PC_SA2_SLOTS_BASE + (s0 + 1) * PC_SLOT_SIZE]
        self.assertEqual(slot[0x81], 0x01)
        self.assertEqual(slot[0x438], 0x01)
        self.assertEqual(slot[0x90:0x94], gid)
        self.assertEqual(slot[0x94:0x98], b"\x00\x00\x00\x00")
        self.assertNotEqual(slot[0x98:0x9C], b"\x00\x00\x00\x00")
        self.assertEqual(slot[0x11C:0x124], b"\xFF" * 8)

        # 2. GameCube SA2B (BE)
        gc_buf = bytearray(GCI_TOTAL_SIZE)
        gc_buf[8:20] = b"SONIC2B__ALF"
        payload = bytearray(gc_buf[GCI_HEADER_SIZE:])
        payload[GC_DATA_BASE + 4 : GC_DATA_BASE + 8] = gid
        fix_gc_chao_checksum(payload, GC_SA2B_SUM_OFF)
        gc_buf[GCI_HEADER_SIZE:] = payload
        gc_raw, gs0, _ = patch_gc_chao_slot(bytes(gc_buf), chao_sadx)
        gslot = gc_raw[GCI_HEADER_SIZE + GC_SA2B_SLOTS_BASE + gs0 * GC_SLOT_SIZE : GCI_HEADER_SIZE + GC_SA2B_SLOTS_BASE + (gs0 + 1) * GC_SLOT_SIZE]
        self.assertEqual(gslot[0x81], 0x01)
        self.assertEqual(gslot[0x438], 0x01)
        self.assertEqual(gslot[0x90:0x94], gid)
        self.assertEqual(gslot[0x94:0x98], b"\x00\x00\x00\x00")
        self.assertNotEqual(gslot[0x98:0x9C], b"\x00\x00\x00\x00")
        self.assertEqual(gslot[0x11C:0x124], b"\xFF" * 8)

        # 3. Dreamcast SA2 slot
        dc_slot = patch_dc_sa2_slot(bytes(SA2_CHAO_SIZE), chao_sadx)
        self.assertEqual(dc_slot[0x01], 0x01)

    def test_3garden_unlock_detection_and_locked_garden_safety(self) -> None:
        from chao_bridge.gc_chao import fix_gc_chao_checksum
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SLOTS_BASE,
            PC_SA2_SUM_OFF,
            PC_SADX_SIZE,
            PC_SADX_SLOTS_BASE,
            PC_SLOT_SIZE,
            detect_pc_sa2_unlocked_gardens,
            detect_pc_sadx_unlocked_gardens,
            fix_pc_sadx_checksum,
            read_pc_sa2_slots,
        )

        # PC SA2: 0x06 = only Neutral unlocked; 0x56 = Neutral + Hero + Dark
        sa2_header = b"SONIC ADVENTURE 2 BATTLE        CHAO GARDEN DATA"
        sa2_locked = bytearray(PC_SA2_SIZE)
        sa2_locked[: len(sa2_header)] = sa2_header
        struct.pack_into("<I", sa2_locked, 0x304C, 0x06)
        fix_gc_chao_checksum(sa2_locked, PC_SA2_SUM_OFF)
        self.assertEqual(detect_pc_sa2_unlocked_gardens(bytes(sa2_locked)), {1})

        sa2_unlocked = bytearray(PC_SA2_SIZE)
        sa2_unlocked[: len(sa2_header)] = sa2_header
        struct.pack_into("<I", sa2_unlocked, 0x304C, 0x56)
        fix_gc_chao_checksum(sa2_unlocked, PC_SA2_SUM_OFF)
        self.assertEqual(detect_pc_sa2_unlocked_gardens(bytes(sa2_unlocked)), {1, 2, 3})

        # PC SADX: unvisited eggs (init=0x00) in 0x05/0x06 do NOT mark them unlocked
        sadx_fresh = bytearray(PC_SADX_SIZE)
        sadx_fresh[PC_SADX_SLOTS_BASE + 0 * PC_SLOT_SIZE + 0x80] = 0x02
        sadx_fresh[PC_SADX_SLOTS_BASE + 0 * PC_SLOT_SIZE + 0x81] = 0x04
        sadx_fresh[PC_SADX_SLOTS_BASE + 0 * PC_SLOT_SIZE + 0x84] = 0xFF
        sadx_fresh[PC_SADX_SLOTS_BASE + 1 * PC_SLOT_SIZE + 0x80] = 0x01
        sadx_fresh[PC_SADX_SLOTS_BASE + 1 * PC_SLOT_SIZE + 0x81] = 0x05
        sadx_fresh[PC_SADX_SLOTS_BASE + 1 * PC_SLOT_SIZE + 0x84] = 0x00
        fix_pc_sadx_checksum(sadx_fresh)
        self.assertEqual(detect_pc_sadx_unlocked_gardens(bytes(sadx_fresh)), {4})

        # Once a slot in Egg Carrier has init=0xFF, Egg Carrier is detected as unlocked
        sadx_fresh[PC_SADX_SLOTS_BASE + 1 * PC_SLOT_SIZE + 0x84] = 0xFF
        fix_pc_sadx_checksum(sadx_fresh)
        self.assertEqual(detect_pc_sadx_unlocked_gardens(bytes(sadx_fresh)), {4, 5})

        # Auto-fallback & locked-garden warning via transfer_chao / preview_transfer
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(tp / "appdata")
            try:
                src_sa2 = tp / "src_sa2_alf"
                src_buf = bytearray(PC_SA2_SIZE)
                src_buf[: len(sa2_header)] = sa2_header
                struct.pack_into("<I", src_buf, 0x304C, 0x56)
                from chao_bridge.pc_chao import patch_pc_sa2_slot

                fix_gc_chao_checksum(src_buf, PC_SA2_SUM_OFF)
                dark_chao = CanonicalChao(name="NIGHT", chao_type=0x07, garden=0x03, origin="PC_SA2")
                src_bytes, _ = patch_pc_sa2_slot(bytes(src_buf), dark_chao)
                src_sa2.write_bytes(src_bytes)

                dst_locked = tp / "dst_locked_alf"
                dst_locked.write_bytes(bytes(sa2_locked))

                dst_open = tp / "dst_open_alf"
                dst_open.write_bytes(bytes(sa2_unlocked))

                # Auto (dest_garden=None) into locked save moves Dark Chao to Neutral (1)
                transfer_chao(
                    src_sa2,
                    dst_locked,
                    target="pc-sa2",
                    source_slot=0,
                    copy_only=True,
                    ignore_in_use=True,
                    dest_garden=None,
                )
                got_locked = dict(read_pc_sa2_slots(dst_locked))
                self.assertEqual(got_locked[0].garden, 1)

                # Explicit locked garden (3) emits a clear warning
                prev_warn = preview_transfer(
                    src_sa2,
                    dst_locked,
                    target="pc-sa2",
                    source_slot=0,
                    copy_only=True,
                    dest_garden=3,
                    check_in_use=False,
                )
                self.assertTrue(any("not appear unlocked" in w for w in prev_warn.warnings))

                # Explicit unlocked garden (2) places cleanly in Hero (2) with no locked warning
                prev_open = preview_transfer(
                    src_sa2,
                    dst_open,
                    target="pc-sa2",
                    source_slot=0,
                    copy_only=True,
                    dest_garden=2,
                    check_in_use=False,
                )
                self.assertFalse(any("not appear unlocked" in w for w in prev_open.warnings))
                transfer_chao(
                    src_sa2,
                    dst_open,
                    target="pc-sa2",
                    source_slot=0,
                    copy_only=True,
                    ignore_in_use=True,
                    dest_garden=2,
                )
                got_open = dict(read_pc_sa2_slots(dst_open))
                self.assertEqual(got_open[0].garden, 2)
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

        # Icon assets exist and are valid
        assets_dir = Path(__file__).resolve().parents[1] / "chao_bridge" / "assets"
        self.assertTrue((assets_dir / "chao_bridge.ico").is_file())
        self.assertTrue((assets_dir / "chao_bridge.png").is_file())
        self.assertGreater((assets_dir / "chao_bridge.ico").stat().st_size, 1024)
        self.assertGreater((assets_dir / "chao_bridge.png").stat().st_size, 512)

    def test_official_garden_names_dc_sa1_and_unified_picker(self) -> None:
        import tkinter as tk
        from types import SimpleNamespace

        from chao_bridge.dc_chao import SA1_CHAO_SIZE, parse_dc_sa1_slot, patch_dc_sa1_slot
        from chao_bridge.gui_widgets import ConsolePane
        from chao_bridge.model import garden_name

        self.assertEqual(garden_name(0x01), "Neutral Garden")
        self.assertEqual(garden_name(0x02), "Hero Garden")
        self.assertEqual(garden_name(0x03), "Dark Garden")
        self.assertEqual(garden_name(0x04), "Station Square Garden")
        self.assertEqual(garden_name(0x05), "Egg Carrier Garden")
        self.assertEqual(garden_name(0x06), "Mystic Ruins Garden")

        # DC SA1 canonical 0x04..0x06 <-> raw 0..2 round-trip
        for canon_g, raw_g in ((0x04, 0), (0x05, 1), (0x06, 2)):
            c_in = CanonicalChao(name="SA1CHAO", chao_type=0x02, garden=canon_g, origin="PC_SADX")
            raw_slot = patch_dc_sa1_slot(bytes(SA1_CHAO_SIZE), c_in)
            self.assertEqual(raw_slot[0x01], raw_g)
            c_out = parse_dc_sa1_slot(raw_slot)
            self.assertIsNotNone(c_out)
            assert c_out is not None
            self.assertEqual(c_out.garden, canon_g)

        # Unified ConsolePane picker: deduplicates, skips missing, no raw C:\ paths
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            f1 = tp / "save_a.snc"
            f2 = tp / "save_b.snc"
            f_missing = tp / "deleted.snc"
            f1.write_bytes(b"a")
            f2.write_bytes(b"b")

            try:
                root = tk.Tk()
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable: {exc}")
            root.withdraw()
            try:
                p1 = ConsolePane(root, "Game 1", lambda: None, lambda _p: None, lambda: None, lambda _s: None)
                p2 = ConsolePane(root, "Game 2", lambda: None, lambda _p: None, lambda: None, lambda _s: None)
                disc = [SimpleNamespace(path=f1, friendly_label="Steam SADX", emulator="Steam")]
                rec = [str(f1), str(f2), str(f_missing)]
                for p in (p1, p2):
                    p.set_discovered_saves(disc)
                    p.set_recent_files(rec)
                vals = list(p1.save_combo["values"])
                self.assertEqual(len(vals), 2)
                self.assertEqual(vals, list(p2.save_combo["values"]))
                self.assertTrue(all(":\\" not in v for v in vals))

                # Dedupes filename when already present in friendly_label
                p1.set_discovered_saves([
                    SimpleNamespace(path=f1, friendly_label=f"Steam SADX ({f1.name})", emulator="Steam")
                ])
                p1.set_recent_files([])
                self.assertEqual(list(p1.save_combo["values"])[0].count(f1.name), 1)

                # load_summary populates exact full path in path_var
                from chao_bridge.cli import SaveSummary
                p1.load_summary(SaveSummary(path=f1, kind="pc-sadx", friendly_game="PC SADX", subtitle="0 / 24", slots=[]))
                self.assertEqual(p1.path_var.get(), str(f1))
            finally:
                root.destroy()

        # Verify pixel-art icon assets (256x256 RGBA PNG + multi-size ICO) via pure stdlib
        assets_dir = Path(__file__).resolve().parents[1] / "chao_bridge" / "assets"
        png_bytes = (assets_dir / "chao_bridge.png").read_bytes()
        self.assertEqual(png_bytes[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(png_bytes[12:16], b"IHDR")
        pw, ph = struct.unpack_from(">II", png_bytes, 16)
        self.assertEqual((pw, ph), (256, 256))
        self.assertEqual(png_bytes[25], 6)  # RGBA

        ico_bytes = (assets_dir / "chao_bridge.ico").read_bytes()
        ico_res, ico_type, ico_cnt = struct.unpack_from("<HHH", ico_bytes, 0)
        self.assertEqual((ico_res, ico_type), (0, 1))
        self.assertGreaterEqual(ico_cnt, 7)
        ico_sizes = {(ico_bytes[6 + i * 16], ico_bytes[7 + i * 16]) for i in range(ico_cnt)}
        self.assertIn((16, 16), ico_sizes)
        self.assertIn((0, 0), ico_sizes)  # 256x256 in ICO directory format

    def test_dc_sa2_lifespan_age_axes_and_no_instant_rebirth(self) -> None:
        from chao_bridge.dc_chao import SA2_CHAO_SIZE, parse_dc_sa2_slot, patch_dc_sa2_slot
        from chao_bridge.gc_chao import (
            GC_SA2B_SUM_OFF,
            fix_gc_chao_checksum,
        )
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SUM_OFF,
            patch_pc_sa2_slot,
            read_pc_sa2_slots,
        )

        # 1. Read real Dreamcast VMU saves if reference dumps are available
        if REF_ROOT.exists():
            b2 = REF_ROOT / "console_bios" / "dc" / "vmu_save_B2.bin"
            if b2.is_file():
                vmu_b2 = VmuImage.from_file(b2)
                sa2_slots = dict(read_sa2_alf_slots(vmu_b2.extract_file(VMU_NAME_SA2_ALF)))
                scrappy = sa2_slots[0]
                dark_chao = next((c for c in sa2_slots.values() if c.alignment < -0.5), None)
                self.assertGreater(scrappy.lifespan1, 3000)
                self.assertGreater(scrappy.lifespan2, 3000)
                self.assertEqual(scrappy.age, 68)
                self.assertAlmostEqual(scrappy.alignment, 1.0, places=2)
                self.assertIsNotNone(dark_chao)
                assert dark_chao is not None
                self.assertAlmostEqual(dark_chao.alignment, -1.0, places=2)

            cap_path = REF_ROOT / "chao" / "vmu_capsules" / "ChaoAdventure2.vms"
            if cap_path.is_file():
                cap_chao = read_sa2_vm_capsule(cap_path.read_bytes())
                self.assertIsNotNone(cap_chao)
                assert cap_chao is not None
                self.assertEqual(cap_chao.lifespan1, 3500)
                self.assertEqual(cap_chao.lifespan2, 3500)

        # 2. Patching into an empty DC SA2 slot writes exact offsets & seeds state timers
        src_chao = CanonicalChao(
            name="NOVA",
            chao_type=0x07,
            garden=0x03,
            age=120,
            clock=145,
            reincarnations=2,
            lifespan1=2450,
            lifespan2=2450,
            run_power=-0.75,
            swim_fly=0.25,
            alignment=-0.9,
            magnitude=0.8,
            origin="PC_SA2",
        )
        dc_raw = patch_dc_sa2_slot(bytes(SA2_CHAO_SIZE), src_chao)
        self.assertEqual(struct.unpack_from("<HH", dc_raw, 0x26), (120, 2))
        self.assertEqual(struct.unpack_from("<HH", dc_raw, 0x54), (2450, 2450))
        self.assertAlmostEqual(struct.unpack_from("<f", dc_raw, 0x58)[0], -0.75, places=3)
        self.assertAlmostEqual(struct.unpack_from("<f", dc_raw, 0x5C)[0], 0.25, places=3)
        self.assertAlmostEqual(struct.unpack_from("<f", dc_raw, 0x60)[0], -0.9, places=3)
        self.assertAlmostEqual(struct.unpack_from("<f", dc_raw, 0x70)[0], 0.8, places=3)
        self.assertTrue(any(dc_raw[0x44:0x52]))

        # Zero lifespan MUST safely fall back to 3500 (never trigger instant rebirth)
        zero_life = CanonicalChao(name="FRESH", chao_type=0x02, lifespan1=0, lifespan2=0, origin="GBA_TCG")
        dc_zero = patch_dc_sa2_slot(bytes(SA2_CHAO_SIZE), zero_life)
        self.assertEqual(struct.unpack_from("<HH", dc_zero, 0x54), (3500, 3500))

        # 3. Round-trip age/clock/reincarnations/lifespan through PC SA2
        pc_buf = bytearray(PC_SA2_SIZE)
        hdr = b"SONIC ADVENTURE 2 BATTLE        CHAO GARDEN DATA"
        pc_buf[: len(hdr)] = hdr
        fix_gc_chao_checksum(pc_buf, PC_SA2_SUM_OFF)
        pc_patched, s0 = patch_pc_sa2_slot(bytes(pc_buf), src_chao)
        got = dict(read_pc_sa2_slots(pc_patched))[s0]
        self.assertEqual(got.age, 120)
        self.assertEqual(got.clock, 145)
        self.assertEqual(got.reincarnations, 2)
        self.assertEqual(got.lifespan1, 2450)
        self.assertEqual(got.lifespan2, 2450)

        # Back into DC SA2 cleanly
        dc_rt = parse_dc_sa2_slot(patch_dc_sa2_slot(bytes(SA2_CHAO_SIZE), got))
        self.assertIsNotNone(dc_rt)
        assert dc_rt is not None
        self.assertEqual(dc_rt.age, 120)
        self.assertEqual(dc_rt.reincarnations, 2)
        self.assertEqual(dc_rt.lifespan1, 2450)
        self.assertEqual(dc_rt.lifespan2, 2450)
        self.assertAlmostEqual(dc_rt.alignment, -0.9, places=3)

    def test_sa2_kindergarten_header_and_enrolled_chao_preserved(self) -> None:
        from chao_bridge.gc_chao import fix_gc_chao_checksum
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SLOTS_BASE,
            PC_SA2_SUM_OFF,
            PC_SLOT_SIZE,
            is_pc_sa2_slot_in_kindergarten,
            patch_pc_sa2_slot,
            read_pc_sa2_slots,
            verify_pc_sa2_checksum,
        )

        # Build synthetic PC SA2 save with Kindergarten/Classroom header bytes
        buf = bytearray(PC_SA2_SIZE)
        hdr = b"SONIC ADVENTURE 2 BATTLE        CHAO GARDEN DATA"
        buf[: len(hdr)] = hdr
        for i in range(0x3058, PC_SA2_SLOTS_BASE):
            buf[i] = ((i * 37) + 11) & 0xFF
        # Put an enrolled Chao in Slot 0 with garden=0x09 (Kindergarten) and unique ID referenced in header
        kg_uid = bytes.fromhex("a1b2c3d4")
        buf[0x3100:0x3104] = kg_uid
        s0_off = PC_SA2_SLOTS_BASE
        buf[s0_off + 0x12 : s0_off + 0x17] = b"\x2B\x29\x24\x24\x39"  # sample name bytes
        buf[s0_off + 0x80] = 0x02
        buf[s0_off + 0x81] = 0x09  # Kindergarten
        buf[s0_off + 0x84] = 0xFF
        buf[s0_off + 0x98 : s0_off + 0x9C] = kg_uid
        buf[s0_off + 0x438] = 0x01
        fix_gc_chao_checksum(buf, PC_SA2_SUM_OFF)

        self.assertTrue(verify_pc_sa2_checksum(bytes(buf)))
        self.assertTrue(is_pc_sa2_slot_in_kindergarten(bytes(buf), 0))

        orig_header = bytes(buf[:PC_SA2_SLOTS_BASE])
        orig_slot0 = bytes(buf[s0_off : s0_off + PC_SLOT_SIZE])

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(tp / "appdata")
            try:
                sa2_path = tp / "SONIC2B__ALF"
                sa2_path.write_bytes(bytes(buf))

                other_path = tp / "other_alf"
                other_buf = bytearray(PC_SA2_SIZE)
                other_buf[: len(hdr)] = hdr
                fix_gc_chao_checksum(other_buf, PC_SA2_SUM_OFF)
                guest = CanonicalChao(name="GUEST", chao_type=0x06, garden=0x01, origin="PC_SA2")
                other_bytes, _ = patch_pc_sa2_slot(bytes(other_buf), guest)
                other_path.write_bytes(other_bytes)

                # Transfer guest into Slot 1 of sa2_path
                transfer_chao(
                    other_path,
                    sa2_path,
                    target="pc-sa2",
                    source_slot=0,
                    dest_slot=1,
                    copy_only=False,
                    ignore_in_use=True,
                )
                after_in = sa2_path.read_bytes()
                self.assertEqual(after_in[:PC_SA2_SLOTS_BASE], orig_header)
                self.assertEqual(after_in[s0_off : s0_off + PC_SLOT_SIZE], orig_slot0)

                # Move guest back out to other_path
                transfer_chao(
                    sa2_path,
                    other_path,
                    target="pc-sa2",
                    source_slot=1,
                    dest_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                after_out = sa2_path.read_bytes()
                self.assertEqual(after_out[:PC_SA2_SLOTS_BASE], orig_header)
                self.assertEqual(after_out[s0_off : s0_off + PC_SLOT_SIZE], orig_slot0)
                self.assertNotIn(1, dict(read_pc_sa2_slots(after_out)))

                # Attempting to Move or overwrite Kindergarten Slot 0 raises ValueError
                with self.assertRaises(ValueError) as ctx_move:
                    transfer_chao(
                        sa2_path,
                        other_path,
                        target="pc-sa2",
                        source_slot=0,
                        copy_only=False,
                        ignore_in_use=True,
                    )
                self.assertIn("Kindergarten", str(ctx_move.exception))

                with self.assertRaises(ValueError) as ctx_dst:
                    transfer_chao(
                        other_path,
                        sa2_path,
                        target="pc-sa2",
                        source_slot=0,
                        dest_slot=0,
                        copy_only=True,
                        ignore_in_use=True,
                    )
                self.assertIn("Kindergarten", str(ctx_dst.exception))
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

    def test_gc_gcs_datel_sav_and_friendly_story_raw_errors(self) -> None:
        from chao_bridge.discovery import classify_save_bytes
        from chao_bridge.gc_chao import (
            DATEL_GCI_OFFSET,
            DATEL_HEADER_PREFIX,
            GC_SA2B_SUM_OFF,
            GCS_GCI_OFFSET,
            GCS_HEADER_PREFIX,
            GCI_HEADER_SIZE,
            GCI_TOTAL_SIZE,
            clear_gc_chao_slot,
            fix_gc_chao_checksum,
            patch_gc_chao_slot,
            read_gc_chao_slots,
            verify_gc_gci_checksum,
        )

        # Build a valid synthetic 65,600 B SA2B .gci
        gci = bytearray(GCI_TOTAL_SIZE)
        gci[8:20] = b"SONIC2B__ALF"
        pay = bytearray(gci[GCI_HEADER_SIZE:])
        fix_gc_chao_checksum(pay, GC_SA2B_SUM_OFF)
        gci[GCI_HEADER_SIZE:] = pay

        chao_in = CanonicalChao(name="BUBBLY", chao_type=0x06, garden=0x01, origin="GC_SA2B")
        gcs_hdr = GCS_HEADER_PREFIX.ljust(GCS_GCI_OFFSET, b"\x00")
        datel_hdr = DATEL_HEADER_PREFIX.ljust(DATEL_GCI_OFFSET, b"\x00")

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            for ext, prefix in ((".gcs", gcs_hdr), (".sav", datel_hdr)):
                blob = prefix + bytes(gci)
                p = tp / f"chao_test{ext}"
                p.write_bytes(blob)
                self.assertEqual(detect_file_kind(p), "gc-gci")
                self.assertEqual(classify_save_bytes(blob)[0], "gc-gci")
                self.assertTrue(verify_gc_gci_checksum(blob))
                patched, slot_idx, var = patch_gc_chao_slot(blob, chao_in)
                self.assertEqual(var, "gc-sa2b")
                self.assertEqual(patched[: len(prefix)], prefix)
                self.assertTrue(verify_gc_gci_checksum(patched))
                _, slots = read_gc_chao_slots(patched)
                self.assertEqual(dict(slots)[slot_idx].name, "BUBBLY")
                cleared = clear_gc_chao_slot(patched, slot_idx)
                self.assertEqual(cleared[: len(prefix)], prefix)
                self.assertTrue(verify_gc_gci_checksum(cleared))

            # 24 KiB SONIC2B__S01 Main Story save gives clear friendly error in .gci/.gcs/.sav
            s01_gci = bytearray(0x40 + 24576)
            s01_gci[8:20] = b"SONIC2B__S01"
            for ext, prefix in ((".gci", b""), (".gcs", gcs_hdr), (".sav", datel_hdr)):
                sp = tp / f"story{ext}"
                sp.write_bytes(prefix + bytes(s01_gci))
                with self.assertRaises(ValueError) as ctx_s01:
                    read_gc_chao_slots(sp)
                self.assertIn("Main Story", str(ctx_s01.exception))
                self.assertIn("SONIC2B__ALF", str(ctx_s01.exception))

            # .raw Memory Card raises clear Export GCI guidance
            raw_p = tp / "MemoryCardA.USA.raw"
            raw_p.write_bytes(b"\x00" * 512)
            with self.assertRaises(ValueError) as ctx_raw:
                detect_file_kind(raw_p)
            self.assertIn("Memory Card Manager", str(ctx_raw.exception))
            self.assertIn("Export GCI", str(ctx_raw.exception))

    def test_real_sonic_devanced_flash_hybrid_sync_and_story_preservation(self) -> None:
        from chao_bridge.devanced import inspect_devanced_slots, write_devanced_chao
        from chao_bridge.discovery import classify_save_bytes
        from chao_bridge.ngpc_tcg import (
            clear_ngpc_egg,
            find_latest_ngpc_record,
            find_latest_tcg2_record,
            parse_ngpc_egg,
            parse_ngpc_record,
            parse_tcg2_egg,
            parse_tcg2_record,
            read_ngpc_slots,
            write_ngpc_chao,
            write_ngpc_egg,
        )

        fix_dev = Path(__file__).resolve().parent / "fixtures" / "sonic_devanced.flash"
        self.assertTrue(fix_dev.is_file(), f"Missing fixture: {fix_dev}")

        raw_orig = fix_dev.read_bytes()
        self.assertEqual(classify_save_bytes(raw_orig), ("ngpc", "NGPC Sonic Devanced (TCG2 + SNDV)"))

        rec2_orig = find_latest_tcg2_record(raw_orig)
        rec_sndv_orig = find_latest_ngpc_record(raw_orig)
        self.assertIsNotNone(rec2_orig)
        self.assertIsNotNone(rec_sndv_orig)
        assert rec2_orig is not None and rec_sndv_orig is not None
        self.assertEqual(rec_sndv_orig.version, 4)
        orig_story = rec_sndv_orig.raw[0x05:0x18]

        chao, egg, meta = read_ngpc_slots(fix_dev)
        self.assertIsNotNone(chao)
        assert chao is not None
        self.assertEqual(chao.name, "FurNMo")
        self.assertIsNone(egg)
        self.assertEqual(meta["is_devanced"], 1)
        self.assertEqual(meta["has_tcg2"], 1)
        self.assertEqual(meta["sndv_version"], 4)

        d_chao, d_egg, d_meta, d_warns = inspect_devanced_slots(fix_dev)
        self.assertIsNotNone(d_chao)
        assert d_chao is not None
        self.assertEqual(d_chao.name, "FurNMo")
        self.assertIsNone(d_egg)
        self.assertEqual(d_meta["has_tcg2"], 1)
        self.assertEqual(d_warns, [])

        summary = list_save_slots(fix_dev)
        self.assertEqual(summary.friendly_game, "Neo Geo Pocket - Sonic Devanced")
        self.assertIn("TCG2 + SNDV v4", summary.subtitle)

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "sonic_devanced.flash"
            shutil.copy2(fix_dev, work)

            new_chao = CanonicalChao(
                name="DEV★GO",
                chao_type=0x02,
                swim_level=22,
                fly_level=14,
                lifespan1=2800,
                lifespan2=2800,
                alignment=0.6,
                color=4,
                shiny=1,
                origin="GBA_TCG",
            )
            work.write_bytes(write_ngpc_chao(work, new_chao))
            after = work.read_bytes()
            r2 = find_latest_tcg2_record(after)
            rs = find_latest_ngpc_record(after)
            self.assertIsNotNone(r2)
            self.assertIsNotNone(rs)
            assert r2 is not None and rs is not None
            self.assertEqual(rs.raw[0x05:0x18], orig_story)
            c2 = parse_tcg2_record(r2)
            cs = parse_ngpc_record(rs)
            self.assertIsNotNone(c2)
            self.assertIsNotNone(cs)
            assert c2 is not None and cs is not None
            for got in (c2, cs):
                self.assertEqual(got.name, "DEV★GO")
                self.assertEqual(got.swim_level, 22)
                self.assertEqual(got.fly_level, 14)
                self.assertEqual(got.lifespan1, 2800)
                self.assertEqual(got.color, 4)
                self.assertEqual(got.shiny, 1)

            # Verify write_devanced_chao keeps both synced & story untouched
            out_dev, warns_dev = write_devanced_chao(work, new_chao)
            self.assertEqual(warns_dev, [])
            work.write_bytes(out_dev)
            rs_dev = find_latest_ngpc_record(work.read_bytes())
            self.assertIsNotNone(rs_dev)
            assert rs_dev is not None
            self.assertEqual(rs_dev.raw[0x05:0x18], orig_story)

            # Write coexisting Egg -> both TCG2 and SNDV v4 expose Egg & keep DEV★GO + story
            egg_in = CanonicalChao(name="", chao_type=0x01, color=3, egg_color=3, origin="GBA_TCG")
            work.write_bytes(write_ngpc_egg(work, egg_in))
            with_egg = work.read_bytes()
            r2_e = find_latest_tcg2_record(with_egg)
            rs_e = find_latest_ngpc_record(with_egg)
            assert r2_e is not None and rs_e is not None
            self.assertEqual(rs_e.raw[0x05:0x18], orig_story)
            self.assertIsNotNone(parse_tcg2_egg(r2_e))
            self.assertIsNotNone(parse_ngpc_egg(rs_e))
            self.assertEqual(parse_tcg2_egg(r2_e).egg_color, 3)
            self.assertEqual(parse_ngpc_egg(rs_e).egg_color, 3)
            self.assertEqual(parse_tcg2_record(r2_e).name, "DEV★GO")
            self.assertEqual(parse_ngpc_record(rs_e).name, "DEV★GO")

            # Clear ONLY Egg -> both clear Egg, keep DEV★GO + story intact
            work.write_bytes(clear_ngpc_egg(work))
            no_egg = work.read_bytes()
            r2_c = find_latest_tcg2_record(no_egg)
            rs_c = find_latest_ngpc_record(no_egg)
            assert r2_c is not None and rs_c is not None
            self.assertEqual(rs_c.raw[0x05:0x18], orig_story)
            self.assertIsNone(parse_tcg2_egg(r2_c))
            self.assertIsNone(parse_ngpc_egg(rs_c))
            self.assertEqual(parse_tcg2_record(r2_c).name, "DEV★GO")
            self.assertEqual(parse_ngpc_record(rs_c).name, "DEV★GO")

    def test_massive_all_platform_trade_sequence_with_sonic_devanced(self) -> None:
        from chao_bridge.checksums import crc16_x25
        from chao_bridge.dc_chao import (
            SA2_ALF_DATA_SIZE,
            SA2_ALF_HDR_SIZE,
            read_sa2_alf_slots,
            refresh_vms_data_crc,
        )
        from chao_bridge.vmu_fs import build_dci
        from chao_bridge.gba_tcg import MAGIC_SA1, TCG_STRUCT_SIZE, read_gba_chao
        from chao_bridge.gc_chao import (
            GC_SA2B_SUM_OFF,
            GC_SADX_SUM_OFF,
            GCI_HEADER_SIZE,
            GCI_TOTAL_SIZE,
            fix_gc_chao_checksum,
            read_gc_chao_slots,
            verify_gc_gci_checksum,
        )
        from chao_bridge.ngpc_tcg import (
            find_latest_ngpc_record,
            find_latest_tcg2_record,
            parse_ngpc_record,
            parse_tcg2_record,
            read_ngpc_slots,
            write_ngpc_chao,
        )
        from chao_bridge.pc_chao import (
            PC_SA2_SIZE,
            PC_SA2_SLOTS_BASE,
            PC_SA2_SUM_OFF,
            PC_SADX_SIZE,
            fix_pc_sadx_checksum,
            read_pc_sa2_slots,
            read_pc_sadx_slots,
            verify_pc_sa2_checksum,
            verify_pc_sadx_checksum,
        )

        fix_dir = Path(__file__).resolve().parent / "fixtures"
        fix_dev = fix_dir / "sonic_devanced.flash"
        fix_tcg2 = fix_dir / "tcg_standalone.flash"
        self.assertTrue(fix_dev.is_file())
        self.assertTrue(fix_tcg2.is_file())

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            old_env = os.environ.get("CHAO_BRIDGE_DATA_DIR")
            os.environ["CHAO_BRIDGE_DATA_DIR"] = str(tp / "appdata")
            try:
                f_dev = tp / "sonic_devanced.flash"
                f_tcg2 = tp / "tcg_standalone.flash"
                f_gba = tp / "gba_tcg.srm"
                f_dc = tp / "dc_sa2_alf.dci"
                f_gc_sa2b = tp / "gc_sa2b.gci"
                f_gc_sadx = tp / "gc_sadx.gci"
                f_pc_sa2 = tp / "SONIC2B__ALF"
                f_pc_sadx = tp / "SonicAdventureChaoGarden.snc"

                # Seed temp Sonic Devanced copy with COSMO and capture original 19-byte story header
                shutil.copy2(fix_dev, f_dev)
                orig_sndv = find_latest_ngpc_record(f_dev.read_bytes())
                assert orig_sndv is not None
                orig_story = orig_sndv.raw[0x05:0x18]

                cosmo = CanonicalChao(
                    name="COSMO",
                    chao_type=0x06,
                    garden=0x01,
                    happiness=64,
                    belly=85,
                    mood=90,
                    swim_level=24,
                    fly_level=18,
                    run_level=31,
                    power_level=15,
                    stamina_level=20,
                    swim_exp=12,
                    fly_exp=34,
                    run_exp=56,
                    power_exp=78,
                    stamina_exp=21,
                    swim_points=2412,
                    fly_points=1834,
                    run_points=3156,
                    power_points=1578,
                    stamina_points=2021,
                    swim_grade=3,
                    fly_grade=2,
                    run_grade=4,
                    power_grade=1,
                    stamina_grade=3,
                    alignment=0.75,
                    run_power=0.45,
                    swim_fly=-0.25,
                    magnitude=0.65,
                    age=42,
                    clock=42,
                    lifespan1=2900,
                    lifespan2=2900,
                    reincarnations=1,
                    color=0x05,
                    shiny=1,
                    monotone=1,
                    jewel=0x01,
                    origin="NGPC",
                )
                f_dev.write_bytes(write_ngpc_chao(f_dev, cosmo))

                # Copy real NGPC TCG2 fixture (has Cheeky + coexisting Egg)
                shutil.copy2(fix_tcg2, f_tcg2)

                # Build synthetic 64 KiB GBA .srm with valid CRC-16/X-25 sector at 0xA000
                gba_buf = bytearray(b"\xFF" * 65536)
                sec = bytearray(TCG_STRUCT_SIZE)
                struct.pack_into("<H", sec, 0x02, MAGIC_SA1)
                struct.pack_into("<I", sec, 0x04, 1)
                struct.pack_into("<I", sec, 0x0C, 321)
                sec[0x58] = 0xFF
                sec[0x59] = 0xFF
                struct.pack_into("<H", sec, 0x00, crc16_x25(bytes(sec[2:])))
                gba_buf[0xA000 : 0xA000 + TCG_STRUCT_SIZE] = sec
                f_gba.write_bytes(bytes(gba_buf))

                # Build synthetic Dreamcast SA2 SONIC2___ALF .dci with valid VMS CRC
                vms_sa2 = bytearray(SA2_ALF_HDR_SIZE + SA2_ALF_DATA_SIZE)
                vms_sa2[0x10:0x21] = b"SONIC ADVENTURE 2"
                refresh_vms_data_crc(vms_sa2)
                f_dc.write_bytes(build_dci(bytes(vms_sa2), "SONIC2___ALF", is_game=False))

                # Build synthetic GameCube SA2B & SADX .gci saves with valid Sega checksums
                gci2 = bytearray(GCI_TOTAL_SIZE)
                gci2[8:20] = b"SONIC2B__ALF"
                p2 = bytearray(gci2[GCI_HEADER_SIZE:])
                fix_gc_chao_checksum(p2, GC_SA2B_SUM_OFF)
                gci2[GCI_HEADER_SIZE:] = p2
                f_gc_sa2b.write_bytes(bytes(gci2))

                gcix = bytearray(GCI_TOTAL_SIZE)
                gcix[8:34] = b"SONICADVENTURE_DX_CHAOGARDEN"[:26]
                px = bytearray(gcix[GCI_HEADER_SIZE:])
                fix_gc_chao_checksum(px, GC_SADX_SUM_OFF)
                gcix[GCI_HEADER_SIZE:] = px
                f_gc_sadx.write_bytes(bytes(gcix))

                # Build synthetic PC Steam SA2 save with non-zero Kindergarten header bytes
                pc2 = bytearray(PC_SA2_SIZE)
                hdr2 = b"SONIC ADVENTURE 2 BATTLE        CHAO GARDEN DATA"
                pc2[: len(hdr2)] = hdr2
                for i in range(0x3058, PC_SA2_SLOTS_BASE):
                    pc2[i] = ((i * 29) + 7) & 0xFF
                fix_gc_chao_checksum(pc2, PC_SA2_SUM_OFF)
                orig_kg_hdr = bytes(pc2[:PC_SA2_SLOTS_BASE])
                f_pc_sa2.write_bytes(bytes(pc2))

                # Build synthetic PC Steam SADX save
                pcx = bytearray(PC_SADX_SIZE)
                fix_pc_sadx_checksum(pcx)
                f_pc_sadx.write_bytes(bytes(pcx))

                # Hop 1: Sonic Devanced -> NGPC TCG2 (coexisting Egg survives, Devanced Chao cleared)
                transfer_chao(f_dev, f_tcg2, target="ngpc", copy_only=False, ignore_in_use=True)
                dev_after, _, _ = read_ngpc_slots(f_dev)
                self.assertIsNone(dev_after)
                dev_sndv_1 = find_latest_ngpc_record(f_dev.read_bytes())
                assert dev_sndv_1 is not None
                self.assertEqual(dev_sndv_1.raw[0x05:0x18], orig_story)
                c1, e1, _ = read_ngpc_slots(f_tcg2)
                self.assertIsNotNone(c1)
                self.assertIsNotNone(e1)
                assert c1 is not None
                self.assertEqual(c1.name, "COSMO")

                # Hop 2: NGPC TCG2 -> GBA (.srm) (TCG2 Chao cleared, Egg survives)
                transfer_chao(f_tcg2, f_gba, target="gba", copy_only=False, ignore_in_use=True)
                c_tcg_after, e_tcg_after, _ = read_ngpc_slots(f_tcg2)
                self.assertIsNone(c_tcg_after)
                self.assertIsNotNone(e_tcg_after)
                c2, _ = read_gba_chao(f_gba)
                assert c2 is not None
                self.assertEqual(c2.name, "COSMO")

                # Hop 3: GBA (.srm) -> Dreamcast SA2 (.dci) (Jewel falls back, lifespan/age preserved)
                transfer_chao(
                    f_gba,
                    f_dc,
                    target="dc-sa2-alf",
                    dest_slot=0,
                    copy_only=False,
                    allow_experimental=True,
                    ignore_in_use=True,
                )
                gba_after, _ = read_gba_chao(f_gba)
                self.assertIsNone(gba_after)
                _, dc_vms = parse_dci(f_dc.read_bytes())
                dc_slots = dict(read_sa2_alf_slots(dc_vms))
                self.assertEqual(dc_slots[0].name, "COSMO")
                self.assertEqual(dc_slots[0].lifespan1, 2900)
                self.assertEqual(dc_slots[0].age, 42)
                self.assertEqual(dc_slots[0].jewel, 0)

                # Hop 4: Dreamcast SA2 -> GameCube SA2B (.gci) (Passport restores Jewel/Shiny/Monotone)
                transfer_chao(
                    f_dc,
                    f_gc_sa2b,
                    target="gc-sa2b",
                    source_slot=0,
                    dest_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(verify_gc_gci_checksum(f_gc_sa2b.read_bytes()))
                _, sa2b_slots = read_gc_chao_slots(f_gc_sa2b)
                c4 = dict(sa2b_slots)[0]
                self.assertEqual(c4.name, "COSMO")
                self.assertEqual(c4.jewel, 0x01)
                self.assertEqual(c4.shiny, 1)
                self.assertEqual(c4.monotone, 1)

                # Hop 5: GameCube SA2B (.gci) -> GameCube SADX (.gci) (Station Square 0x04)
                transfer_chao(
                    f_gc_sa2b,
                    f_gc_sadx,
                    target="gc-sadx",
                    source_slot=0,
                    dest_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(verify_gc_gci_checksum(f_gc_sa2b.read_bytes()))
                self.assertTrue(verify_gc_gci_checksum(f_gc_sadx.read_bytes()))
                self.assertEqual(read_gc_chao_slots(f_gc_sa2b)[1], [])
                c5 = dict(read_gc_chao_slots(f_gc_sadx)[1])[0]
                self.assertEqual(c5.name, "COSMO")
                self.assertEqual(c5.garden, 0x04)

                # Hop 6: GameCube SADX (.gci) -> PC Steam SA2 (Neutral 0x01, Kindergarten header intact)
                transfer_chao(
                    f_gc_sadx,
                    f_pc_sa2,
                    target="pc-sa2",
                    source_slot=0,
                    dest_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(verify_pc_sa2_checksum(f_pc_sa2.read_bytes()))
                self.assertEqual(f_pc_sa2.read_bytes()[:PC_SA2_SLOTS_BASE], orig_kg_hdr)
                c6 = dict(read_pc_sa2_slots(f_pc_sa2))[0]
                self.assertEqual(c6.name, "COSMO")
                self.assertEqual(c6.garden, 0x01)

                # Hop 7: PC Steam SA2 -> PC Steam SADX (.snc) (Station Square 0x04)
                transfer_chao(
                    f_pc_sa2,
                    f_pc_sadx,
                    target="pc-sadx",
                    source_slot=0,
                    dest_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(verify_pc_sa2_checksum(f_pc_sa2.read_bytes()))
                self.assertTrue(verify_pc_sadx_checksum(f_pc_sadx.read_bytes()))
                self.assertEqual(read_pc_sa2_slots(f_pc_sa2), [])
                c7 = dict(read_pc_sadx_slots(f_pc_sadx))[0]
                self.assertEqual(c7.name, "COSMO")
                self.assertEqual(c7.garden, 0x04)

                # Hop 8: PC Steam SADX (.snc) -> Sonic Devanced (TCG2 + SNDV v4 synced, story exact!)
                transfer_chao(
                    f_pc_sadx,
                    f_dev,
                    target="devanced",
                    source_slot=0,
                    copy_only=False,
                    ignore_in_use=True,
                )
                self.assertTrue(verify_pc_sadx_checksum(f_pc_sadx.read_bytes()))
                self.assertEqual(read_pc_sadx_slots(f_pc_sadx), [])

                final_bytes = f_dev.read_bytes()
                r2_f = find_latest_tcg2_record(final_bytes)
                rs_f = find_latest_ngpc_record(final_bytes)
                self.assertIsNotNone(r2_f)
                self.assertIsNotNone(rs_f)
                assert r2_f is not None and rs_f is not None
                self.assertEqual(rs_f.raw[0x05:0x18], orig_story)

                c_tcg2_final = parse_tcg2_record(r2_f)
                c_sndv_final = parse_ngpc_record(rs_f)
                self.assertIsNotNone(c_tcg2_final)
                self.assertIsNotNone(c_sndv_final)
                assert c_tcg2_final is not None and c_sndv_final is not None
                for got in (c_tcg2_final, c_sndv_final):
                    self.assertEqual(got.name, "COSMO")
                    self.assertEqual(
                        (got.swim_level, got.fly_level, got.run_level, got.power_level, got.stamina_level),
                        (24, 18, 31, 15, 20),
                    )
                    self.assertEqual(
                        (got.swim_grade, got.fly_grade, got.run_grade, got.power_grade, got.stamina_grade),
                        (3, 2, 4, 1, 3),
                    )
                    self.assertEqual(got.lifespan1, 2900)
                    self.assertEqual(got.jewel, 0x01)
                    self.assertEqual(got.shiny, 1)
                    self.assertEqual(got.monotone, 1)
            finally:
                if old_env is None:
                    os.environ.pop("CHAO_BRIDGE_DATA_DIR", None)
                else:
                    os.environ["CHAO_BRIDGE_DATA_DIR"] = old_env

    def test_beetle_neopop_split_ngf_srm_ares_sav_and_ngpcraft_ngc(self) -> None:
        from chao_bridge.discovery import classify_save_bytes
        from chao_bridge.gui import SUPPORTED_FILETYPES
        from chao_bridge.ngpc_tcg import (
            NGF_VERSION,
            find_latest_ngpc_record,
            find_latest_tcg2_record,
            is_ngf_container,
            parse_ngf_regions,
            parse_ngpc_record,
            parse_tcg2_record,
            read_ngpc_slots,
            write_ngpc_chao,
        )

        # 1. Verify GUI filetypes cover Ares (.sav), Beetle NeoPop (.srm), and NgpCraft (.ngc)
        ft_map = dict(SUPPORTED_FILETYPES)
        self.assertIn("*.ngc", ft_map["All Chao Game Saves"])
        for ext in ("*.ngf", "*.flash", "*.sav", "*.srm", "*.ngc"):
            self.assertIn(ext, ft_map["Neo Geo Pocket Saves"])

        fix_dev = Path(__file__).resolve().parent / "fixtures" / "sonic_devanced.flash"
        self.assertTrue(fix_dev.is_file())
        raw_dev = fix_dev.read_bytes()
        self.assertTrue(is_ngf_container(raw_dev))

        orig_regions = parse_ngf_regions(raw_dev)
        orig_sndv = find_latest_ngpc_record(raw_dev)
        assert orig_sndv is not None
        orig_story = orig_sndv.raw[0x05:0x18]

        # Build a split-block Beetle NeoPop / Mednafen .srm:
        # - Earlier stale 0xFF erase blocks at live TCG2 addresses (tests replay-order overwrite)
        # - Every 256 B page emitted as its own NGF block (9 separate 256 B blocks per TCG2 record!)
        # - Co-located 256 B SNTA Time Attack record at 0x009FB800
        snta_addr = 0x009FB800
        snta_payload = b"SNTA\x01" + bytes((i * 13 + 5) & 0xFF for i in range(251))
        split_blocks: list[tuple[int, bytes]] = []
        for base_addr, buf in orig_regions:
            split_blocks.append((base_addr, b"\xff" * 256))
            for off in range(0, len(buf), 256):
                split_blocks.append((base_addr + off, bytes(buf[off : off + 256])))
        split_blocks.append((snta_addr, snta_payload))

        total_len = 8 + sum(8 + len(p) for _, p in split_blocks)
        srm_bytes = bytearray()
        srm_bytes.extend(struct.pack("<HHI", NGF_VERSION, len(split_blocks), total_len))
        for addr, payload in split_blocks:
            srm_bytes.extend(struct.pack("<II", addr, len(payload)))
            srm_bytes.extend(payload)

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)
            p_srm = tp / "sonic_devanced.srm"
            p_srm.write_bytes(bytes(srm_bytes))

            self.assertTrue(is_ngf_container(bytes(srm_bytes)))
            self.assertEqual(detect_file_kind(p_srm), "ngpc")
            self.assertEqual(
                classify_save_bytes(bytes(srm_bytes)),
                ("ngpc", "NGPC Sonic Devanced (TCG2 + SNDV)"),
            )
            chao_srm, egg_srm, meta_srm = read_ngpc_slots(p_srm)
            self.assertIsNotNone(chao_srm)
            assert chao_srm is not None
            self.assertEqual(chao_srm.name, "FurNMo")
            self.assertIsNone(egg_srm)
            self.assertEqual(meta_srm["is_devanced"], 1)
            self.assertEqual(meta_srm["has_tcg2"], 1)

            neo_chao = CanonicalChao(
                name="NEO★SRM",
                chao_type=0x02,
                swim_level=19,
                lifespan1=3100,
                lifespan2=3100,
                origin="GBA_TCG",
            )
            p_srm.write_bytes(write_ngpc_chao(p_srm, neo_chao))
            after_srm = p_srm.read_bytes()
            self.assertTrue(is_ngf_container(after_srm))
            r2_s = find_latest_tcg2_record(after_srm)
            rs_s = find_latest_ngpc_record(after_srm)
            assert r2_s is not None and rs_s is not None
            self.assertEqual(rs_s.raw[0x05:0x18], orig_story)
            self.assertEqual(parse_tcg2_record(r2_s).name, "NEO★SRM")
            self.assertEqual(parse_tcg2_record(r2_s).swim_level, 19)
            self.assertEqual(parse_tcg2_record(r2_s).lifespan1, 3100)
            self.assertEqual(parse_ngpc_record(rs_s).name, "NEO★SRM")
            self.assertEqual(parse_ngpc_record(rs_s).swim_level, 19)
            self.assertEqual(parse_ngpc_record(rs_s).lifespan1, 3100)

            # Confirm co-located SNTA Time Attack block survived byte-for-byte
            snta_found = False
            for base_addr, reg in parse_ngf_regions(after_srm):
                if base_addr <= snta_addr and snta_addr + 256 <= base_addr + len(reg):
                    rel = snta_addr - base_addr
                    self.assertEqual(bytes(reg[rel : rel + 256]), snta_payload)
                    snta_found = True
            self.assertTrue(snta_found)

            # 2. Ares 4 MiB .sav & NgpCraft 4 MiB .ngc linear images
            # CS1 Block 32 = 0x3F8000, Block 33 = 0x3FA000, Block 34 = 0x3FC000..0x3FFFFF (untouched 0xFF)
            img_4m = bytearray(b"\xff" * (4 * 1024 * 1024))
            for base_addr, buf in orig_regions:
                if base_addr == 0x009F8000:
                    img_4m[0x3F8000 : 0x3F8000 + len(buf)] = buf
                elif base_addr == 0x009FA000:
                    img_4m[0x3FA000 : 0x3FA000 + len(buf)] = buf

            for ext, cname in ((".sav", "ARES4M"), (".ngc", "CRAFT4")):
                fp = tp / f"sonic_devanced{ext}"
                fp.write_bytes(bytes(img_4m))
                self.assertFalse(is_ngf_container(bytes(img_4m)))
                self.assertEqual(detect_file_kind(fp), "ngpc")
                self.assertEqual(
                    classify_save_bytes(bytes(img_4m)),
                    ("ngpc", "NGPC Sonic Devanced (TCG2 + SNDV)"),
                )
                c_in = CanonicalChao(name=cname, chao_type=0x02, swim_level=12, lifespan1=3500, lifespan2=3500, origin="NGPC")
                fp.write_bytes(write_ngpc_chao(fp, c_in))
                out_4m = fp.read_bytes()
                self.assertEqual(len(out_4m), 4 * 1024 * 1024)
                r2_4 = find_latest_tcg2_record(out_4m)
                rs_4 = find_latest_ngpc_record(out_4m)
                assert r2_4 is not None and rs_4 is not None
                self.assertEqual(parse_tcg2_record(r2_4).name, cname)
                self.assertEqual(parse_ngpc_record(rs_4).name, cname)
                self.assertEqual(rs_4.raw[0x05:0x18], orig_story)
                # CS1 Block 34 (0x3FC000..0x3FFFFF) MUST remain strictly all 0xFF
                self.assertEqual(out_4m[0x3FC000:0x400000], b"\xff" * 0x4000)

            # Blank .ngc raises friendly save-first message
            blank_ngc = tp / "empty.ngc"
            blank_ngc.write_bytes(b"\xff" * 4096)
            with self.assertRaises(ValueError) as ctx_ngc:
                detect_file_kind(blank_ngc)
            self.assertIn("NgpCraftEmulator", str(ctx_ngc.exception))

    def test_universal_gba_rom_sprite_extractor_and_zip_import(self) -> None:
        import json
        import zipfile

        from chao_bridge.art_loader import ArtPackLoader
        from chao_bridge.sprite_extractor import (
            export_art_pack_zip,
            install_art_pack_from_zip,
            locate_tcg_assets,
        )

        with tempfile.TemporaryDirectory() as td:
            tp = Path(td)

            # 1. Invalid .gba raises clear plain-English error
            bad_rom = tp / "not_a_chao_rom.gba"
            bad_rom.write_bytes(b"\x00" * 4096)
            with self.assertRaises(ValueError) as ctx_bad:
                locate_tcg_assets(bad_rom.read_bytes(), source_name=bad_rom.name)
            self.assertIn("Sonic Advance", str(ctx_bad.exception))

            # 2. Zip-slip traversal is strictly rejected
            evil_zip = tp / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("manifest.json", json.dumps({"schema": "chao-bridge-art-v1"}))
                zf.writestr("../escape.png", b"\x89PNG\r\n\x1a\n")
            with self.assertRaises(ValueError) as ctx_slip:
                install_art_pack_from_zip(evil_zip, dest_dir=tp / "out_evil")
            self.assertIn("Unsafe", str(ctx_slip.exception))

            # 3. Single top-level folder wrapped art pack zip imports cleanly
            tiny_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
            wrapped_zip = tp / "wrapped.zip"
            with zipfile.ZipFile(wrapped_zip, "w") as zf:
                zf.writestr(
                    "chao-bridge-art/manifest.json",
                    json.dumps({"schema": "chao-bridge-art-v1", "version": "1.2.0", "sprites": {}}),
                )
                zf.writestr("chao-bridge-art/sprites/chao_00_0.png", tiny_png)
            installed_dir, cnt = install_art_pack_from_zip(wrapped_zip, dest_dir=tp / "out_wrap")
            self.assertEqual(cnt, 1)
            self.assertTrue((installed_dir / "manifest.json").is_file())
            self.assertTrue((installed_dir / "sprites" / "chao_00_0.png").is_file())

            # 4. Real multi-ROM verification across ALL local Sonic Advance / SA2 / SPP / Multiboot ROMs
            rom_dir = REF_ROOT / "sonic_advance" / "roms"
            if rom_dir.is_dir():
                roms = sorted(rom_dir.glob("*.gba"))
                self.assertGreaterEqual(len(roms), 1)
                ref_tuple = None
                for rp in roms:
                    cp, ep, ct, ut, label = locate_tcg_assets(rp.read_bytes(), source_name=rp.name)
                    self.assertTrue(label)
                    if ref_tuple is None:
                        ref_tuple = (cp, ep, ct, ut)
                    else:
                        self.assertEqual((cp, ep, ct, ut), ref_tuple, f"Asset mismatch in {rp.name}")

                # Full export zip -> import zip -> ArtPackLoader round-trip
                out_zip = tp / "chao-bridge-art.zip"
                png_cnt, src_label = export_art_pack_zip(roms[0], out_zip, scale=2)
                self.assertGreater(png_cnt, 100)
                self.assertTrue(src_label)
                inst_dir, imp_cnt = install_art_pack_from_zip(out_zip, dest_dir=tp / "imported_art")
                self.assertEqual(imp_cnt, png_cnt)
                loader = ArtPackLoader(inst_dir)
                self.assertTrue(loader.is_loaded)


if __name__ == "__main__":
    unittest.main()
