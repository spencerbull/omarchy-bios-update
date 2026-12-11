# Omarchy BIOS Update (`spencerbull.bios-update`)

> [!WARNING]
> **Use at Your Own Risk — Unofficial Community Tool**
>
> This plugin is **not** an official Dell, Lenovo, HP, Framework, ASUS, or OEM firmware update utility, and it is **not** affiliated with any hardware manufacturer or the Linux Vendor Firmware Service (LVFS). It is simply a convenient, open-source way to check for and stage official vendor BIOS files on Linux machines whose firmware is not published to LVFS.
>
> Updating system firmware always carries inherent risk — including the possibility of rendering a motherboard unbootable if power is interrupted or firmware is incompatible. Always back up important data, verify your exact hardware model before proceeding, keep AC power plugged in with ≥60% battery, and never power off during a flash. If your device **is** supported on LVFS, prefer `fwupdmgr update`.

---

A native [Omarchy](https://omarchy.org) shell bar plugin and CI-maintained multi-vendor BIOS catalog for Linux laptops whose BIOS updates are **not** published to LVFS — starting with **Dell** (`XPS 13`, `XPS 16 Creator Edition · RTX Spark`) and designed to support additional vendors.

## Features

- **Native Omarchy Bar & Panel UX** — built with Omarchy's `qs.Ui` kit (`KeyboardPanel`, `PanelHero`, `Button`, `ConfirmDialog`), theme colors, keyboard navigation, and live UPower battery monitoring.
- **One-Click Setup & Updates** — installs its verified root helper and Polkit policy right from the panel via Omarchy's native Polkit prompt (`omarchy.polkit`); no manual terminal scripts required.
- **Automated Daily Catalog Sync** — GitHub Actions ([update-bios-catalog.yml](.github/workflows/update-bios-catalog.yml)) checks official vendor firmware catalogs daily, validates download URLs and SHA-256 digests, and updates [config/bios-catalog.json](config/bios-catalog.json). Clicking Refresh (`󰑐`) in the panel pulls the latest catalog over HTTPS.
- **Fail-Closed Safety Guards** — refuses to flash unless **every** check passes:
  - Exact DMI `sys_vendor`, device `product_sku` / System ID, `product_name`, and CPU architecture (`x86_64` / `aarch64`) match.
  - Multi-FD Insyde packages also match live x86 CPUID leaf 1 EAX against `platform.ini` `[MULTI_FD]`.
  - **AC power connected** and **battery charge ≥ 60%** (enforced in both the UI and the privileged helper).
  - **UEFI boot mode** and sufficient free space on the mounted FAT32 EFI System Partition.
  - HTTPS-only downloads from allowlisted official vendor CDNs with exact byte size + **SHA-256** verification, structural payload header verification, and atomic `fsync` + read-back SHA-256 verification on the EFI partition.

## Supported Devices

| Vendor | Device ID (`product_sku`) | Model | Arch | Flash Method |
|---|---|---|---|---|
| Dell | `0E53`, `0E54` | Dell XPS 13 (`DX13260`) | `x86_64` | `insyde-multifd-efi` |
| Dell | `0D8E` | Dell XPS 16 Creator Edition (`DX16263 · Spark`) | `aarch64` | `uefi-capsule-on-disk` |
| Dell | `0CC9`, `0DAB` | Dell XPS 13 (`9350`) | `x86_64` | `dell-pfs-capsule` |
| Dell | `0C69` | Dell XPS 13 (`9345`) | `aarch64` | `dell-pfs-capsule` |
| Dell | `0C87` | Dell XPS 13 (`9340`) | `x86_64` | `dell-pfs-capsule` |
| Dell | `0DBA` | Dell XPS 16 (`DA16260`) | `x86_64` | `dell-pfs-capsule` |

## Installation

1. Add and enable the plugin in Omarchy:
   ```bash
   omarchy plugin add https://github.com/spencerbull/omarchy-bios-update.git --enable
   omarchy restart shell
   ```
2. Open the **BIOS Update** icon in the bar and click **Install BIOS Flasher** (one-time administrator Polkit prompt that verifies `SHA256SUMS` and installs `/usr/local/bin/omarchy-bios-stage` and its Polkit policy).
3. When an update is available and your laptop is plugged in with ≥60% battery, click **Update BIOS to X.Y.Z & Reboot** (or **Stage without reboot** to stage first and reboot manually).

### Updating the Plugin

- **Catalog updates:** Click the Refresh (`󰑐`) icon inside the panel — it fetches the latest `config/bios-catalog.json` over HTTPS automatically without restarting the shell.
- **Plugin code updates:**
  ```bash
  omarchy plugin update spencerbull.bios-update
  omarchy restart shell
  ```
  If the privileged helper changed, the panel automatically detects the `SHA256SUMS` difference and displays an **Update BIOS Flasher** button.

### Uninstalling

```bash
~/.config/omarchy/plugins/spencerbull.bios-update/install-system.sh --uninstall
omarchy plugin remove spencerbull.bios-update --yes
omarchy restart shell
```

## How Staging Works Under the Hood

- **`uefi-capsule-on-disk`** (e.g. `XPS 16 DX16263`): extracts the signed UEFI FMP `Full.cap`, verifies the `EFI_FIRMWARE_MANAGEMENT_CAPSULE_ID_GUID` header and payload size, writes `<ESP>/EFI/UpdateCapsule/CapsuleUpdateFile0001.bin`, and sets bit `0x04` (`EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED`) in `OsIndications` (with `fwupdtool install-blob` fallback).
- **`insyde-multifd-efi`** (e.g. `XPS 13 DX13260`): extracts the embedded 7z archive, selects the exact CPUID-matched signed `.fd` image from `platform.ini`, verifies PE32+ / `$_IFLASH_BIOSIMG` / Authenticode signature, and stages via UEFI Capsule-on-Disk, `fwupd` ESRT capsule, or one-time `efibootmgr --create-only --bootnext` to `<ESP>/EFI/OmarchyBiosUpdate/BiosFlash.efi` (never modifying `BootOrder`).
- **`dell-pfs-capsule`** (e.g. `XPS 13 9350/9345/9340`, `XPS 16 DA16260`): verifies `PFS.HDR.` magic, prepends the 4096-byte `EFI_CAPSULE_HEADER` for the live System Firmware ESRT GUID, and stages via Capsule-on-Disk or `fwupdtool install-blob`.

## Contributing & Adding Devices

Want to add support for another non-LVFS laptop (Dell or another vendor)?

- Read **[CONTRIBUTING.md](CONTRIBUTING.md)** for commit conventions, testing commands, and the **mandatory proof checklist** required for every new device PR.
- Using an AI coding agent? Point it at **[AGENTS.md](AGENTS.md)** — it documents all safety invariants, binary verification steps, and PR requirements.

## License

[MIT](LICENSE) — provided **AS IS**, without warranty of any kind.
