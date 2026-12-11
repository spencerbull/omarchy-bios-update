# Omarchy BIOS Update (`spencerbull.bios-update`)

A native Omarchy shell bar plugin and CI-maintained multi-vendor BIOS catalog for laptops whose BIOS releases are **not** published to LVFS — starting with **Dell** (`XPS 13`, `XPS 16 Creator Edition · RTX Spark`) and structured to support additional vendors (Lenovo, HP, Framework, ASUS, etc.).

## How It Works

1. **Automated Multi-Vendor CI Catalog (`ci/update_catalog.py`)**
   - Syncs daily via `.github/workflows/update-bios-catalog.yml` from official vendor firmware feeds (currently Dell's `https://downloads.dell.com/catalog/CatalogIndexPC.cab` and per-model `.cab` manifests).
   - Verifies each download URL & byte size via HTTP HEAD (`--check-urls`), extracts official **SHA-256** digests, and writes deterministic `config/bios-catalog.json`.
   - Clicking **Refresh (`󰑐`)** inside the panel automatically fetches the latest `origin/main:config/bios-catalog.json` over SSH (or an optional HTTPS `catalogUrl`) into `~/.cache/omarchy-bios-update/bios-catalog.json` with zero working-tree changes.

2. **Fail-Closed Device Matching**
   Flashing is locked unless **every** check passes:
   - DMI `sys_vendor` matches the device's `expectedVendors`
   - DMI `product_sku` (System ID) matches a verified entry in `config/bios-catalog.json`
   - DMI `product_name` matches `expectedProductNames`
   - Architecture (`uname -m`) matches (`x86_64` or `aarch64`)
   - For multi-FD Insyde packages (`XPS 13 DX13260`): live x86 CPUID leaf 1 EAX matches a `[MULTI_FD]` rule in `platform.ini`

3. **Hard Power & Storage Constraints**
   Enforced in **both** the panel UI and the privileged `/usr/local/bin/omarchy-bios-stage` helper:
   - **AC power connected**
   - **Battery charge ≥ 60%** (live bar with 60% threshold marker)
   - **UEFI boot mode active**
   - **Mounted FAT32 EFI System Partition** with sufficient free space

4. **Format-Aware EFI Staging & Reboot Handoff**
   - **`uefi-capsule-on-disk`** (e.g. `Dell XPS 16 DX16263 · RTX Spark`): extracts signed UEFI FMP `Full.cap`, atomically writes + `fsync` + read-back verifies `<ESP>/EFI/UpdateCapsule/CapsuleUpdateFile0001.bin`, and sets `OsIndications |= 0x04` (`EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED`), with `fwupdtool install-blob` fallback.
   - **`insyde-multifd-efi`** (e.g. `Dell XPS 13 DX13260`): selects the exact CPUID-matched signed `.fd` (`DX13260PTL.fd` / `DX13260WCL.fd`), verifies PE32+ + `$_IFLASH_BIOSIMG` + Authenticode signature, and stages via UEFI Capsule-on-Disk, `fwupd` ESRT capsule, or one-time `efibootmgr --create-only --bootnext` to `<ESP>/EFI/OmarchyBiosUpdate/BiosFlash.efi`.
   - **`dell-pfs-capsule`** (e.g. `XPS 13 9350/9345/9340`, `XPS 16 DA16260`): verifies `PFS.HDR.` magic, prepends the 4096-byte `EFI_CAPSULE_HEADER` for the live System Firmware ESRT GUID, and stages via UEFI Capsule-on-Disk or `fwupdtool install-blob`.

## Tracked Devices

| Vendor | Device ID | Model | Arch | Flash Method |
|---|---|---|---|---|
| Dell | `0E53`, `0E54` | Dell XPS 13 (`DX13260`) | `x86_64` | `insyde-multifd-efi` |
| Dell | `0D8E` | Dell XPS 16 Creator Edition (`DX16263 · Spark`) | `aarch64` | `uefi-capsule-on-disk` |
| Dell | `0CC9`, `0DAB` | Dell XPS 13 (`9350`) | `x86_64` | `dell-pfs-capsule` |
| Dell | `0C69` | Dell XPS 13 (`9345`) | `aarch64` | `dell-pfs-capsule` |
| Dell | `0C87` | Dell XPS 13 (`9340`) | `x86_64` | `dell-pfs-capsule` |
| Dell | `0DBA` | Dell XPS 16 (`DA16260`) | `x86_64` | `dell-pfs-capsule` |

## Installation

1. Add the plugin to Omarchy:
   ```bash
   omarchy plugin add git@github.com:spencerbull/omarchy-bios-update.git --enable
   omarchy restart shell
   ```
2. Open the **BIOS Update** icon in the bar and click **Install BIOS Flasher** (one-time Polkit prompt; also cleans up any legacy `spencerbull.dell-bios` system files automatically).

## Migrating From `spencerbull.dell-bios`

```bash
omarchy plugin remove spencerbull.dell-bios --yes
omarchy plugin add git@github.com:spencerbull/omarchy-bios-update.git --enable
omarchy restart shell
```

## Development & Validation

```bash
python3 ci/update_catalog.py --check-urls
python3 -m unittest discover -s tests -v
node --test Model.test.js
omarchy plugin validate .
```
