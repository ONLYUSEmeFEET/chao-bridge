# Chao Bridge

Zero-dependency Python CLI and Tkinter desktop tool for moving Chao and unhatched Eggs between **[Sonic Devanced](https://github.com/ONLYUSEmeFEET/sonic-devanced)** (Neo Geo Pocket Color), **GBA Tiny Chao Garden**, **Sega Dreamcast**, **Nintendo GameCube**, and **PC Steam (SA2/SADX)**.

## Supported Formats

- **Neo Geo Pocket Color - [Sonic Devanced](https://github.com/ONLYUSEmeFEET/sonic-devanced) v1.0:**
  - Plays on Neo Geo Pocket Color with a full integrated Tiny Chao Garden ([Sonic Devanced Releases](https://github.com/ONLYUSEmeFEET/sonic-devanced/releases)).
  - **Hybrid `TCG2 + SNDV v4` flash saves:** reads and writes both records atomically in sync while preserving the 19-byte main-game story header (`0x05..0x17`), Chaos Emeralds, OPTION flags, and co-located `SNTA` Time Attack personal bests.
  - **Emulator save containers:** supports **Ares** 4 MiB `.sav`, **RetroArch Beetle NeoPop / Mednafen** NGF delta `.srm` / `.ngf` / `.flash` (including split 256-byte NGF write blocks and erase replay), and **NgpCraftEmulator** in-place 4 MiB `.ngc` (CS1 Blocks 32-33 at `0x3F8000..0x3FBFFF`; Block 34 `0x3FC000..0x3FFFFF` is never touched).
  - **Legacy `SNDV v2/v3`:** backwards-compatible read/write support for older Sonic Devanced builds.
- **GBA Tiny Chao Garden:**
  - Read and write raw 64 KiB Flash `.sav` and `.srm` files for *Sonic Advance 1* (magic `0x0817`), *Sonic Advance 2*, and *Sonic Pinball Party* (magic `0x1965`), with verified **CRC-16/X-25** (`poly=0x8408`) and 6-sector rotation (`0xA000-0xF000`).
  - Read-only unwrapping of GameShark / Action Replay `.sps` and `.xps` snapshots.
- **Nintendo GameCube (`.gci`, `.gcs`, Datel `.sav`, CLI + GUI):**
  - Read and write *Sonic Adventure 2: Battle* (`SONIC2B__ALF`, 24 Chao slots) and *Sonic Adventure DX* (`SONICADVENTURE_DX_CHAOGARDEN`, 24 Chao slots) with exact Sega `"chao"`/`"hoge"` checksum recalculation.
  - Dolphin raw Memory Card `.raw` files are not edited directly for safety. Export `SONIC2B__ALF` or `SONICADVENTURE_DX_CHAOGARDEN` using Dolphin -> **Tools -> Memory Card Manager -> Export GCI**.
- **PC Steam (`*.snc`, `SONIC2B__ALF`, CLI + GUI):**
  - Read and write *Sonic Adventure DX* (`SonicAdventureChaoGarden.snc`, 51,232 B little-endian, 24 Chao and Egg slots) and *Sonic Adventure 2* (`SONIC2B__ALF`, 65,536 B little-endian, 24 Chao and Egg slots) with exact Sega `"chao"`/`"hoge"` checksum recalculation, multi-drive Steam library + OneDrive Documents auto-discovery, and running-game guards (`Sonic Adventure DX.exe` / `sonic2app.exe`).
- **Sega Dreamcast:**
  - **Chao Transporter VMU Capsules (Default, Safest):** `SONIC2____VM` (`ChaoAdventure2.vms`, `0x0A00` little-endian `0x3E8`-byte Chao record) and `SONICADV__VM` (`ChaoAdventure.vms`), injectable directly into 128 KiB Flycast `vmu_save_*.bin` images or exported as standalone `.VMS` + `.VMI` + `.DCI`.
  - **Direct Garden Saves:** `SONIC2___ALF` (24 x `0x3E8`-byte Chao slots) and `SONICADV_ALF` (24 x `0x200`-byte Chao slots) with automatic VMU header CRC-16/XMODEM recalculation.
  - When a VMU already has `*_ALF` and lacks space for a 128-block Transporter game, the VMU filesystem automatically relocates fragmented `DATA` files into blocks `128..199` when possible, and the GUI defaults to **Put Directly in Garden**.

## Key Features

- **Unhatched Eggs:** Read, preview, and transfer unhatched Chao eggs across supported gardens while keeping shell color and extended traits synced.
- **Full Name Charset:** Supports ASCII, accented European Latin (`0x60-0x9F`), and Japanese katakana plus symbols (`0xA0-0xFE`) matching retail EU Tiny Chao Garden font tables, with lossless raw-byte preservation on same-family round-trips.
- **Chao Passport:** Tracks every transferred Chao or Egg, logs a console visit timeline, and stores dropped cross-generation traits (Jewel shell, Stamina, alignment, grades, evolution axes) so returning home restores them automatically.
- **3-Garden Mapping & Locked-Garden Safety:** Uses official garden names across all console games (`Neutral Garden`, `Hero Garden`, `Dark Garden` for SA2/SA2B; `Station Square Garden`, `Egg Carrier Garden`, `Mystic Ruins Garden` for SA1/SADX) and warns before placing a Chao into a garden that does not appear unlocked yet.
- **SA2 Kindergarten Classroom Protection:** Preserves Kindergarten header bytes on every write and blocks moving or overwriting a Chao currently enrolled in the SA2/SA2B Kindergarten classroom unless forced.
- **Unified Save Picker & Path Tools:** Single symmetrical `Save:` dropdown per side combining auto-detected emulator/Steam saves with recent files, plus a copyable exact path bar and **Folder** button that opens the file location in Explorer.
- **Auto-Detect Saves:** Automatically scans common emulator and Steam save folders (including GameCube `.gci`/`.gcs`/`.sav`, PC Steam SA2/SADX, GBA `.sav`/`.srm`, Dreamcast VMU `.bin`, and Sonic Devanced NGPC `.sav`/`.srm`/`.ngf`/`.flash`/`.ngc`).
- **Emulator In-Use Guards:** Warns before modifying a save file that appears to be open in a running emulator, with an explicit override checkbox when needed.
- **Timestamped Backups & Undo:** Saves timestamped backups before every transfer, provides a **Backups & Undo** tab, and includes a one-click **Undo Last Transfer** toolbar button.
- **Animated Transporter GUI:** Includes a ~30 FPS Transporter pad with a warp beam animation on transfer, a **Confirm Transfer** dialog, and clean minimalist geometric badges by default.
- **External Art Pack Support (`chao-bridge-art`):** Optional sprite pack support with zero Sega assets committed in this repository.

## Quick Start

Requires Python 3.11+ (standard library only, no `pip install` needed):

```powershell
# Launch the desktop GUI
python -m chao_bridge gui

# Inspect any Sonic Devanced (NGPC), GBA, Dreamcast, GameCube, or PC Steam save
python -m chao_bridge inspect path\to\sonic_devanced.srm
python -m chao_bridge inspect path\to\sonic_devanced.sav
python -m chao_bridge inspect path\to\sonic_devanced.ngc
python -m chao_bridge inspect path\to\SONIC2B__ALF.gci
python -m chao_bridge inspect path\to\vmu_save_B2.bin

# Move a Sonic Devanced Chao into a GameCube SA2B .gci save
python -m chao_bridge convert `
  --source "sonic_devanced.srm" `
  --dest "SONIC2B__ALF.gci" `
  --target gc-sa2b

# Move a GBA Chao into a Dreamcast Flycast VMU as a Chao Adventure 2 Transporter capsule
python -m chao_bridge convert `
  --source "Sonic Pinball Party.srm" `
  --dest "vmu_save_D1.bin" `
  --donor "ChaoAdventure2.vms" `
  --target dc-sa2-vm

# Copy without clearing the source slot (Advanced mode)
python -m chao_bridge convert --copy --source save.srm --dest vmu_save_D1.bin --donor ChaoAdventure2.vms --target dc-sa2-vm
```

## Optional External Sprite Art Pack

No copyrighted sprites or PNGs are stored inside `chao-bridge/`. If you supply your own retail EU Sonic Advance Tiny Chao Garden binary (`sa1eu_tcg.gba`), you can extract animated Chao and Egg sprite frames to an external folder or distributable zip using pure Python stdlib:

```powershell
# Install directly to %APPDATA%\ChaoBridge\art (Windows) or ~/.chao_bridge/art
python scripts/extract_bridge_sprites.py --oracle path\to\sa1eu_tcg.gba --install

# Or build a zip archive outside the repo
python scripts/extract_bridge_sprites.py --oracle path\to\sa1eu_tcg.gba --zip C:\temp\chao-bridge-art.zip
```

Chao Bridge looks for an installed art pack in this order:
1. Custom folder chosen in **Setup & Help** (`config.art_pack_dir`).
2. `art/` folder next to the frozen executable (or local package root).
3. `%APPDATA%\ChaoBridge\art\` on Windows (or `~/.chao_bridge/art/`).

When no art pack is installed, the GUI renders clean geometric minimalist vector badges with color swatch, alignment ring, shiny sparkle pip, and jewel diamond pip.

## Windows Standalone Build

Build a single-file windowed executable (`ChaoBridge.exe`) using the bundled PyInstaller script:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

## Safety Guarantees

- **Authentic Move** is enabled by default (clearing the source Chao slot after export, like a retail link cable). Copy mode is available under **Advanced: Keep a Copy in Both Games** in the GUI or `--copy` on the CLI.
- Automatic timestamped backups and `.bak` files are written before modifying any save.
- Every transfer writes a `.chao.json` sidecar receipt and updates the Chao Passport so cross-generation round-trips can restore dropped traits automatically.
- Experimental target formats require explicit confirmation before writing.
