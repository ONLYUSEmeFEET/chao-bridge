"""Unit and real-dump round-trip verification tests for chao-bridge."""

from __future__ import annotations

import shutil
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
from chao_bridge.gba_tcg import read_gba_chao
from chao_bridge.gc_chao import read_gc_chao_slots, verify_gc_gci_checksum
from chao_bridge.model import CanonicalChao, decode_sa2_name, encode_sa2_name
from chao_bridge.ngpc_tcg import build_ngpc_record, read_ngpc_chao
from chao_bridge.vmu_fs import VmuImage, build_dci, build_vmi, parse_dci

REF_ROOT = Path(r"c:\Users\onlyu\.gemini\antigravity\scratch\sonic-devanced\reference")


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
        # VMI checksum: "SEGA" XOR "SEGA" == 0
        self.assertEqual(vmi_checksum("SEGA"), 0)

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
            )

            # Backup exists and still has Two-cut
            bak = src_srm.with_suffix(".srm.bak")
            self.assertTrue(bak.exists())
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
                transfer_chao(source=src, dest=dst, target=tgt, source_slot=s_slot, dest_slot=d_slot)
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


if __name__ == "__main__":
    unittest.main()
