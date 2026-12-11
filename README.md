# Omarchy Dell BIOS Updater (`spencerbull.dell-bios`)

A native Omarchy shell bar plugin and CI-maintained catalog for updating Dell laptops whose BIOS releases are **not** published to LVFS (starting with the **Dell XPS 13** and **Dell XPS 16 Creator Edition · RTX Spark**).

## How It Works

1. **Automated CI Catalog (`ci/update_catalog.py`)**
   - Pulls Dell's daily official `https://downloads.dell.com/catalog/CatalogIndexPC.cab`.
   - Resolves each tracked 4-hex Dell SMBIOS `systemID` in `ci/tracked-devices.json` to its per-model Dell `.cab` XML manifest.
   - Extracts the latest BIOS release version, release date, criticality, byte size, direct `https://downloads.dell.com/...` URL, Dell support release-notes URL, and official **SHA-256** digest.
   - Writes deterministic `config/bios-catalog.json` (kept up to date daily by `.github/workflows/update-bios-catalog.yml`).

2. **Fail-Closed Device Matching**
   Flashing is locked unless **every** check passes:
   - DMI `sys_vendor` is `Dell Inc.`
   - DMI `product_sku` (4-hex Dell System ID) matches a tracked device in `config/bios-catalog.json`
   - DMI `product_name` matches the expected model string for that System ID
   - CPU architecture (`uname -m`) matches (`x86_64` or `aarch64`)
   - For multi-FD Insyde packages (`XPS 13 DX13260`): live x86 CPUID leaf 1 EAX matches a `[MULTI_FD]` rule in `platform.ini` (`000C06C3` Panther Lake -> `DX13260PTL.fd`, `000D0651` Wildcat Lake -> `DX13260WCL.fd`)

3. **Hard Power & Storage Constraints**
   Enforced in **both** the Omarchy panel UI and the privileged `dell-bios-stage` helper:
   - **AC power adapter connected**
   - **Battery charge ≥ 60%** (with live progress bar and 60% threshold marker)
   - **UEFI boot mode active**
   - **Mounted FAT32 EFI System Partition** with enough free space (`128–256 MiB` depending on model)

4. **Format-Aware EFI Staging & Reboot Handoff**
   Dell ships three distinct BIOS package structures across modern XPS hardware; all three are verified by SHA-256 and structural headers before touching the EFI System Partition:
   - **XPS 16 Creator Edition (`DX16263`, `0D8E`, RTX Spark ARM64)** — `uefi-capsule-on-disk`: extracts signed UEFI FMP `Full.cap` (`6dcbd5ed-e82d-4c44-bda1-7194199ad92a`), atomically writes + `fsync` + read-back verifies `<ESP>/EFI/UpdateCapsule/CapsuleUpdateFile0001.bin`, and sets `OsIndications |= 0x04` (`EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED`), with `fwupdtool install-blob` fallback.
   - **XPS 13 (`DX13260`, `0E53`/`0E54`, Intel PTL/WCL)** — `insyde-multifd-efi`: extracts embedded 7z, selects the exact CPUID-matched signed `.fd` (`DX13260PTL.fd` / `DX13260WCL.fd`), verifies PE32+ + `$_IFLASH_BIOSIMG` + Authenticode signature, and stages via UEFI Capsule-on-Disk (`OsIndications |= 0x04`), `fwupd` ESRT capsule (`BootNext` -> `fwupdx64.efi`), or (when Secure Boot is disabled and ESRT is absent) one-time `efibootmgr --bootnext` to `<ESP>/EFI/DellBiosUpdate/DellBiosFlash.efi`.
   - **XPS 13 (`9350`, `9345`, `9340`) & XPS 16 (`DA16260`)** — `dell-pfs-capsule`: verifies `PFS.HDR.` magic, prepends the 4096-byte `EFI_CAPSULE_HEADER` for the live System Firmware ESRT GUID, and stages via UEFI Capsule-on-Disk or `fwupdtool install-blob`.

## Tracked Devices

| System ID | Model | Arch | Flash Method |
|---|---|---|---|
| `0E53`, `0E54` | Dell XPS 13 (`DX13260`) | `x86_64` | `insyde-multifd-efi` |
| `0D8E` | Dell XPS 16 Creator Edition (`DX16263 · Spark`) | `aarch64` | `uefi-capsule-on-disk` |
| `0CC9`, `0DAB` | Dell XPS 13 (`9350`) | `x86_64` | `dell-pfs-capsule` |
| `0C69` | Dell XPS 13 (`9345`) | `aarch64` | `dell-pfs-capsule` |
| `0C87` | Dell XPS 13 (`9340`) | `x86_64` | `dell-pfs-capsule` |
| `0DBA` | Dell XPS 16 (`DA16260`) | `x86_64` | `dell-pfs-capsule` |

## Installation

1. Add the plugin to Omarchy:
   ```bash
   omarchy plugin add git@github.com:spencerbull/omarchy-dell-bios.git --enable
   ```
2. Open the **Dell BIOS** panel from the bar. If the privileged EFI stager or Polkit policy is not installed yet (or is outdated after a plugin update), click **Set up BIOS flasher** (or **Update BIOS flasher**) directly inside the panel to verify `SHA256SUMS` and install via Omarchy's native Polkit prompt — no terminal needed.

*(Optional CLI fallback: `./install-system.sh` / `./install-system.sh --uninstall`.)*

## Testing Safely on Your XPS 13 (Read-Only First)

Before staging any BIOS on a target laptop, inspect the live detection and staging plan without touching the ESP or NVRAM:

```bash
python3 scripts/dell-bios-check status | jq .
python3 scripts/dell-bios-check dry-run | jq .
```

Verify that:
- `match.matched` is `true` and `hardware.systemId` matches your laptop
- `constraints.canStage` is `true` (AC plugged in, battery ≥ 60%, ESP free space OK)
- `handoff.ready` is `true` and shows the expected `strategy` and `targetPath`

Then stage from the Omarchy bar panel (or test **Stage to EFI partition** without immediate reboot first).

## Development & Validation

```bash
# Refresh config/bios-catalog.json from Dell CatalogIndexPC
python3 ci/update_catalog.py --check-urls

# Run unit tests (Python + QML Model JS)
python3 -m unittest discover -s tests -v
node --test Model.test.js

# Validate Omarchy plugin manifest & visually inspect rendered states
omarchy plugin validate .
omarchy agent look plugin . --set previewState=update_available --set previewOpen=true
```
