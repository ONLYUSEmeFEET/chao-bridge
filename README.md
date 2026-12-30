# Chao Bridge

Chao Bridge is a free Windows desktop app and Python tool that moves your Chao and unhatched Eggs between classic Sonic games. It works with **[Sonic Devanced](https://github.com/ONLYUSEmeFEET/sonic-devanced)** on Neo Geo Pocket Color, Game Boy Advance Tiny Chao Garden, PC Steam, Nintendo GameCube, and Sega Dreamcast.

*AI Disclosure: Developed with AI assistance from Gemini 4 (Gemini 4 Neon) in Google Antigravity.*

## Supported Games

- **Neo Geo Pocket Color:** [Sonic Devanced](https://github.com/ONLYUSEmeFEET/sonic-devanced) v1.0 (works with Ares, RetroArch Beetle NeoPop, Mednafen, and NgpCraftEmulator saves).
- **Game Boy Advance:** *Sonic Advance*, *Sonic Advance 2*, and *Sonic Pinball Party* saves (plus read-only `.sps` and `.xps` snapshots).
- **PC (Steam):** *Sonic Adventure DX* and *Sonic Adventure 2*.
- **Nintendo GameCube:** *Sonic Adventure 2: Battle* and *Sonic Adventure DX* (`.gci`, `.gcs`, and Datel `.sav` files).
- **Sega Dreamcast:** *Sonic Adventure* and *Sonic Adventure 2* (Flycast VMU `.bin` cards, `.vms`, and `.dci` files).

## What's Included

- **Hatched Chao and Unhatched Eggs:** Move either your Chao or an unhatched Egg without wiping the other one.
- **Link-Cable Style Move:** Moving a Chao removes it from the old game once the new save is verified. If you want a copy in both games, check **Advanced: Keep a Copy in Both Games**.
- **Automatic Backups and Undo:** Chao Bridge saves a backup before every transfer. Use **Undo Last Transfer** or the **Backups & Undo** tab to roll back anytime.
- **Chao Passport:** Tracks every game your Chao has visited. If a console cannot hold a special trait like a Jewel shell or Stamina, Passport saves it and puts it back when your Chao returns home.
- **Official Garden Names:** Shows real garden names for every console game (`Neutral Garden`, `Hero Garden`, `Dark Garden`, `Station Square Garden`, `Egg Carrier Garden`, and `Mystic Ruins Garden`). It also warns you before putting a Chao into a garden that looks locked.
- **Kindergarten Protection:** Keeps SA2 Kindergarten classroom data safe. It stops you from moving or overwriting a Chao currently enrolled in class.
- **Auto-Found Saves and Game Guards:** Finds saves from common emulator folders and Steam libraries automatically. It warns you if an emulator or Steam game is still open so your save stays safe.
- **Unified Save Picker and Path Bar:** Pick from one clean `Save:` menu on each side. Copy the exact file path or click **Folder** to open it in Explorer.

## How to Use

*Note: No game ROMs, save files, or copyrighted sprites are included here. You need your own legally obtained game saves.*

1. Download `ChaoBridge-v1.0.1-win64.zip` from the [Releases page](https://github.com/ONLYUSEmeFEET/chao-bridge/releases) and unzip it.
2. Double-click `ChaoBridge.exe` (or `Launch Chao Bridge.cmd`).
3. Pick a save file on **Game 1** and another save file on **Game 2**.
4. Click a Chao or Egg in the list and press **Send Chao**.

### Optional Animated Sprites

By default, Chao Bridge shows clean geometric color badges with zero copyrighted art bundled. To turn on real animated GBA Chao and Egg sprites:

1. Open the **Setup & Help** tab in Chao Bridge.
2. Click **Extract from GBA ROM...** and pick any region or version of *Sonic Advance*, *Sonic Advance 2*, *Sonic Pinball Party*, *Sonic Advance + Sonic Pinball Party*, or a GameCube *Tiny Chao Garden* multiboot `.gba` file.
3. If you downloaded an external `chao-bridge-art.zip` hosted outside GitHub, click **Import Art Pack (.zip)...** instead.

## Good to Know

- **Dolphin raw cards:** Chao Bridge does not edit `.raw` GameCube memory cards directly. Open Dolphin, go to **Tools > Memory Card Manager**, select `SONIC2B__ALF` or `SONICADVENTURE_DX_CHAOGARDEN`, click **Export GCI**, and open that `.gci` file in Chao Bridge.
- **Close games first:** Save and close your emulator or Steam game before transferring. Otherwise, the game may overwrite your transferred Chao when you quit.
- **Dreamcast options:** Chao Transporter files (`ChaoAdventure2.vms` and `ChaoAdventure.vms`) are the safest way to send one Chao into Dreamcast. If your VMU is low on free blocks, Chao Bridge automatically defaults to **Put Directly in Garden**.
- **Japanese and accented names:** Names with accents, katakana, and stars transfer across games that support them.

## Command-Line Options

You can also run Chao Bridge from a terminal with `python -m chao_bridge <command>`:

| Command | What It Does |
| :--- | :--- |
| `gui` | Opens the desktop app. |
| `inspect <file>` | Prints the Chao, Eggs, and details inside a save file. |
| `convert --source <a> --dest <b> --target <t>` | Moves a Chao or Egg between two saves. Add `--copy` to keep both, or `--source-egg` to move an Egg. |
| `undo` | Undoes the most recent transfer using saved backups. |
| `backups` | Lists saved backup snapshots. |
| `passport` | Lists Chao Passport records and visit counts. |
| `discover` | Scans emulator and Steam folders for supported saves. |
| `extract-art --rom <file.gba> --install` | Extracts optional animated sprites from any supported GBA ROM. |

## Building from Source

Requires Python 3.11 or newer. No extra packages are needed.

```powershell
# Launch from source
python -m chao_bridge gui

# Build standalone Windows ChaoBridge.exe
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

## Technical Details

For binary format layouts, hex offsets, checksums, save container notes, and test commands, read [`docs/internals.md`](docs/internals.md) and [`docs/format_proofs.md`](docs/format_proofs.md).

---

Created by [ONLYUSEmeFEET](https://github.com/ONLYUSEmeFEET) with AI assistance from Gemini 4 (Gemini 4 Neon) in Google Antigravity. Licensed under the MIT License.
