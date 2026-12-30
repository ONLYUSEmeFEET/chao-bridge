# Chao Bridge Internals

Technical reference for save container layouts, byte offsets, checksums, sprite extraction, and automated test commands. For player-facing instructions, read [`../README.md`](../README.md).

## Supported Targets & Save Formats

| Target Key | Platform / Game | Container & Size | Chao Record Layout | Egg Representation | Checksum |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ngpc` / `devanced` | Neo Geo Pocket Color - Sonic Devanced v1.0 | NGF delta `.srm`/`.ngf`/`.flash` (`ver=0x0053`), Ares 4 MiB `.sav`, or NgpCraft 4 MiB `.ngc` | `CS1` Blocks 32-33 (`0x3F8000..0x3FBFFF`); `TCG2` (`0x868` B, stride `0x900`) synced atomically with `SNDV v4` (256 B, `CHAO@+0x1C`) | `TCG2` `sector[0x059]` + `SNDV` `FLAG_EGG_PRESENT` | `TCG2`: inner + outer CRC-16/X-25 (`poly=0x8408`); `SNDV`: CRC-16-CCITT init `0xFFFF` |
| `gba` | GBA Tiny Chao Garden (SA1/SA2/SPP) | 64 KiB FLASH512 `.sav`/`.srm` (6 sectors at `0xA000..0xF000`); read-only `.sps`/`.xps` | `0x858` B sector, magic `0x0817` (SA1) or `0x1965` (SA2/SPP), `0x800` B BE block at `+0x58` | Coexisting 1-byte ID at `sector[0x059]` (`0xFF`=empty) | CRC-16/X-25 over `sector[0x002..0x857]` |
| `gc-sa2b` | GameCube SA2B | 65,600 B `.gci`, `.gcs` (`0x150` hdr), or Datel `.sav` (`0xC0` hdr) | 24 x `0x800` B BE slots at payload `+0x3AA4` | `chao_type == 0x01` at `+0x80` | 32-bit `"chao"`/`"hoge"` CRC at `sum_off=0x24C` |
| `gc-sadx` | GameCube SADX | 65,600 B `.gci`, `.gcs` (`0x150` hdr), or Datel `.sav` (`0xC0` hdr) | 24 x `0x800` B BE slots at payload `+0x3858` | `chao_type == 0x01` at `+0x80` | 32-bit `"chao"`/`"hoge"` CRC at `sum_off=0x000` |
| `pc-sa2` | PC Steam SA2 | 65,536 B (`0x10000`) `SONIC2B__ALF` | 24 x `0x800` B LE slots at `+0x3AA4` | `chao_type == 0x01` at `+0x80` | 32-bit `"chao"`/`"hoge"` CRC over `0x3040..0xFAAC` |
| `pc-sadx` | PC Steam SADX | 51,232 B (`0xC820`) `SonicAdventureChaoGarden.snc` | 24 x `0x800` B LE slots at `+0x0818` | `chao_type == 0x01` at `+0x80` | 32-bit `"chao"`/`"hoge"` CRC over `0x0000..0xC820` |
| `dc-sa2-vm` | Dreamcast SA2 Transporter | 65,536 B `.vms`/`.dci` (`SONIC2____VM`) or 128 KiB VMU `.bin` | 1 x `0x3E8` B LE slot at `0x0A00..0x0DE7` | `chao_type == 0x01` | None on capsule slot |
| `dc-sa2-alf` | Dreamcast SA2 Garden | 26,624 B `.vms`/`.dci` (`SONIC2___ALF`) or 128 KiB VMU `.bin` | 24 x `0x3E8` B LE slots at payload `+0x0380` | `chao_type == 0x01` | VMS header CRC-16/XMODEM |
| `dc-sa1-vm` | Dreamcast SA1 Transporter | 65,536 B `.vms`/`.dci` (`SONICADV__VM`) or 128 KiB VMU `.bin` | Block 127 (`0xFE00..0xFFFF`), compact stats at `0xFFF0..0xFFF3` | Unsupported (use `dc-sa1-alf`) | None on compact tail |
| `dc-sa1-alf` | Dreamcast SA1 Garden | 14,336 B `.vms`/`.dci` (`SONICADV_ALF`) or 128 KiB VMU `.bin` | 24 x `0x200` B LE slots at payload `+0x0180` | `sa1_type == 0x07` at `+0x00` | VMS header CRC-16/XMODEM |

For the full empirical audit and runtime verification matrix, see [`format_proofs.md`](format_proofs.md).

## Sonic Devanced v1.0 Flash Architecture (`ngpc_tcg.py`, `devanced.py`)

- **Cartridge Geometry:** 4 MiB dual-chip NGPC flash (`CS0` `0x200000..0x3FFFFF`, `CS1` `0x800000..0x9FFFFF`).
- **Save Journal:** `CS1` Block 32 (`F16_B32`, file offset `0x3F8000..0x3F9FFF`) and Block 33 (`F16_B33`, file offset `0x3FA000..0x3FBFFF`). Block 34 (`0x3FC000..0x3FFFFF`) is strictly untouched (`0xFF`).
- **Atomic Dual-Record Sync:** On hybrid `TCG2 + SNDV v4` saves, `write_ngpc_chao()`, `write_ngpc_egg()`, and `clear_ngpc_egg()` update both `TCG2` and `SNDV` in the same buffer while preserving:
  - `SNDV` main-game story bytes `0x05..0x17` (unlocks, Chaos Emeralds, OPTION flags).
  - Co-located `SNTA` v1 Time Attack personal bests (256 B records).
- **NGF Delta Container Replay:** Beetle NeoPop and Mednafen `.srm` saves wrap flash writes in NGF (`uint16 ver=0x0053`, `uint16 nblk`, `uint32 file_len`, followed by `(uint32 ngpc_addr, uint32 len, uint8 data[len])` blocks). `parse_ngf_regions()` replays blocks in file order so newer writes overwrite earlier `0xFF` erase writes across coalesced regions before scanning and patching.

## Garden Mapping, Kindergarten & Slot Initialization

- **Canonical Garden IDs (`model.py`):**
  - SA2 / SA2B / DC SA2: `0x01` Neutral Garden, `0x02` Hero Garden, `0x03` Dark Garden.
  - SA1 / SADX / DC SA1: `0x04` Station Square Garden, `0x05` Egg Carrier Garden, `0x06` Mystic Ruins Garden.
  - Special IDs: `0x07` Chao Race, `0x08` Chao Lobby, `0x09` Kindergarten.
- **Home ID & Empty Slot Initialization (`pc_chao.py`, `gc_chao.py`, `gba_tcg.py`):**
  - Active flag set at `slot[0x438] = 0x01` (with `slot[0x11C:0x124] = 0xFF * 8` for empty animal parts).
  - Garden home ID written at `slot[0x90:0x94]`, zeroed `0x94:0x98`, non-zero unique ID at `0x98:0x9C`.
  - Unlock detection inspects existing slot home IDs and header flags before placing a Chao into Hero/Dark or Egg Carrier/Mystic Ruins.
  - SA2/SA2B Kindergarten header bytes prior to `SLOTS_BASE` are preserved byte-for-byte; enrolled slots (`garden == 0x09` or referenced IDs) are blocked from Move/overwrite unless `--force` is passed.

## Dreamcast VMU & Lifespan Fixes (`vmu_fs.py`, `dc_chao.py`)

- **Fragmented `DATA` Relocation:** Dreamcast `GAME` files (128 blocks) must start at block 0. When a VMU has `<= 72` total `DATA` blocks blocking the lower range, `_make_room_for_game()` relocates `DATA` files into blocks `128..199` atomically (rolling back on error).
- **DC SA2 Life & Axis Offsets:** Verified empirically on 11 native DC SA2 Chao: `age` at `+0x26` (`<H`), `reincarnations` at `+0x28` (`<H`), `lifespan1/2` at `+0x54..+0x57` (`<HH`, safe default `3500`), `run_power` at `+0x58`, `swim_fly` at `+0x5C`, `alignment` at `+0x60`, and `magnitude` at `+0x70`.
- **Jewel Fallback & Passport Restoration:** Both `dc-sa1-*` and `dc-sa2-*` map unsupported Jewel IDs to standard colors (`JEWEL_TO_STD_COLOR`) and record `jewel`, `color`, and `appearance` (`color`, `jewel`, `shiny`, `monotone`, `egg_color`) in both `.chao.json` sidecars and `%APPDATA%\ChaoBridge\history.json` (`Chao Passport`) for automatic return-trip restoration.

## Full Name Charset (`model.py`)

Supports retail EU/JP SA2 and GBA Tiny Chao Garden 1-byte encodings (`0x00..0x5F` ASCII, `0x60..0x9F` accented Latin, `0xA0..0xFE` katakana, dakuten/handakuten, and symbols). Unknown bytes are preserved losslessly in `extra["raw_name_bytes"]`.

## Universal GBA ROM Sprite Extractor (`sprite_extractor.py`)

Zero hardcoded ROM offsets and zero copyrighted bytes stored in source:

- **Structural Locator:** Searches for standard GBA BIOS LZ77 headers (`0x10` + `0x5260` for 659 Chao tiles, `0x10` + `0x1800` for 192 UI/Object tiles) and validates BGR555 palette indices `1` (black `0x0000`) and `2` (white `0x7FFF`) at `ct - 0x340`.
- **Supported ROMs:**
  - Uncompressed multiboot `.gba` binaries (GameCube SA2B, SADX ChaoGC, PSO).
  - Full cartridge ROMs (any region/revision of *Sonic Advance*, *Sonic Advance 2*, *Sonic Pinball Party*, and *Sonic Advance + Sonic Pinball Party* 2-in-1 combo) via backward LZ77 stream scan around embedded headers, with an exhaustive ARM-branch fallback.
- **Zip Safety:** `install_art_pack_from_zip()` validates `manifest.json` (`schema == "chao-bridge-art-v1"`), supports root-level or single-folder-wrapped archives, ignores non-PNG entries, and rejects absolute paths or `..` traversal.

## Automated Tests & Build

Run from `chao-bridge/` with Python 3.11+ (zero third-party dependencies required):

```powershell
# Standalone CI mode (no external reference dumps required)
python -m unittest discover -s tests -v

# Full mode including optional local reference dumps
$env:CHAO_REF_ROOT = 'C:\path\to\reference'
python -m unittest discover -s tests -v

# Build standalone windowed ChaoBridge.exe (PyInstaller in isolated venv)
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```
