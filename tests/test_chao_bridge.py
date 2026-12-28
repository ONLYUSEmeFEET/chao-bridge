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
    build_ngpc_record,
    find_latest_ngpc_record,
    read_ngpc_chao,
    write_ngpc_chao,
)
from chao_bridge.vmu_fs import VmuImage, build_dci, build_vmi, parse_dci

REF_ROOT = Path(
    os.environ.get(
        "CHAO_REF_ROOT",
        r"c:\Users\onlyu\.gemini\antigravity\scratch\sonic-devanced\reference",
    )
)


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
        # VMI checksum: first 4 resource bytes AND "SEGA" (verified against real SONICADV.VMI: "SONI" & "SEGA" = "SEFA")
        self.assertEqual(vmi_checksum("SEGA"), struct.unpack("<I", b"SEGA")[0])
        self.assertEqual(vmi_checksum("SONICADV"), struct.unpack("<I", b"SEFA")[0])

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

            app = ChaoBridgeApp()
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
            ("Sonic Advance (USA) (En,Ja).srm", "Mururu", 0x0817),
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
            shutil.copy2(gba_dir / "Sonic Advance (USA) (En,Ja).srm", f_gba)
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
                transfer_chao(source=src, dest=dst, target=tgt, source_slot=s_slot, dest_slot=d_slot, force=True)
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


if __name__ == "__main__":
    unittest.main()
