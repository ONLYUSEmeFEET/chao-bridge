# Chao Bridge

Zero-dependency Python CLI and Tkinter desktop tool for moving Chao between **Neo Geo Pocket Color (NGPC)**, **GBA Tiny Chao Garden**, **Sega Dreamcast**, and **Nintendo GameCube**.

## Supported Formats

- **Neo Geo Pocket Color (NGPC):**
  - Unified 256-byte `"SNDV"` v2 flash journal records (`TcgChaoExport128` + shared `ring_bank`) compatible with *NGPC Tiny Chao Garden* (`tcg_ngpc`) and *Sonic Devanced*.
- **GBA Tiny Chao Garden:**
  - Read and write raw 64 KiB Flash `.sav` and `.srm` files for *Sonic Advance 1* (magic `0x0817`), *Sonic Advance 2*, and *Sonic Pinball Party* (magic `0x1965`), with verified **CRC-16/X-25** (`poly=0x8408`) and 6-sector rotation (`0xA000-0xF000`).
  - Read-only unwrapping of GameShark / Action Replay `.sps` and `.xps` snapshots.
- **Nintendo GameCube (`.gci`):**
  - Read and write *Sonic Adventure 2: Battle* (`SONIC2B__ALF`, 24 Chao slots) and *Sonic Adventure DX* (`SONICADVENTURE_DX_CHAOGARDEN`, 24 Chao slots) with exact Sega `"chao"`/`"hoge"` checksum recalculation.
- **Sega Dreamcast:**
  - **Chao Transporter VMU Capsules (Default, Safest):** `SONIC2____VM` (`ChaoAdventure2.vms`, `0x0A00` little-endian `0x3E8`-byte Chao record) and `SONICADV__VM` (`ChaoAdventure.vms`), injectable directly into 128 KiB Flycast `vmu_save_*.bin` images or exported as standalone `.VMS` + `.VMI` + `.DCI`.
  - **Direct Garden Saves:** `SONIC2___ALF` (24 x `0x3E8`-byte Chao slots) and `SONICADV_ALF` (24 x `0x200`-byte Chao slots) with automatic VMU header CRC-16/XMODEM recalculation.

## Quick Start

Requires Python 3.11+ (standard library only, no `pip install` needed):

```powershell
# Launch the desktop GUI
python -m chao_bridge gui

# Inspect any NGPC, GBA, Dreamcast, or GameCube save
python -m chao_bridge inspect path\to\save.flash
python -m chao_bridge inspect path\to\save.srm
python -m chao_bridge inspect path\to\SONIC2B__ALF.gci
python -m chao_bridge inspect path\to\vmu_save_B2.bin

# Move a NGPC Chao into a GameCube SA2B .gci save
python -m chao_bridge convert `
  --source "ngpc_tiny_chao_garden.flash" `
  --dest "SONIC2B__ALF.gci" `
  --target gc-sa2b

# Move a GBA Chao into a Dreamcast Flycast VMU as a Chao Adventure 2 Transporter capsule
python -m chao_bridge convert `
  --source "Sonic Pinball Party.srm" `
  --dest "vmu_save_D1.bin" `
  --donor "ChaoAdventure2.vms" `
  --target dc-sa2-vm

# Copy without clearing the source slot
python -m chao_bridge convert --copy --source save.srm --dest vmu_save_D1.bin --donor ChaoAdventure2.vms --target dc-sa2-vm
```

## Safety Guarantees

- Automatic `.bak` backups are written before modifying any source or destination file.
- **Authentic Move** is enabled by default (clearing the source Chao slot after export, like retail GameCube-to-GBA link). Pass `--copy` (or uncheck Authentic Move in the GUI) to keep the source intact.
- Every transfer writes a `.chao.json` sidecar receipt recording any cross-generation fallback traits so round-tripping back to GBA or GameCube can restore dropped traits via `--sidecar`.
