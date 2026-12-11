# AGENTS.md — Coding Agent Instructions for `omarchy-bios-update`

This file guides AI coding agents (Claude, Codex, Gemini, Antigravity, etc.) contributing to **`spencerbull/omarchy-bios-update`** — especially when adding a new non-LVFS device or opening a pull request.

> [!IMPORTANT]
> **This repository flashes motherboard firmware.** Treat every change as high-stakes systems code. Never guess a BIOS URL, System ID, CPUID, or flash format; always inspect the real vendor catalog and binary payload, fail closed on ambiguity, and **never** trigger an actual BIOS flash or reboot without explicit user approval.

---

## Repository Map

| Path | Role |
|---|---|
| `manifest.json` | Omarchy shell plugin manifest (`id: spencerbull.bios-update`, default HTTPS `catalogUrl`) |
| `Panel.qml` | Native Omarchy Quickshell bar widget + `KeyboardPanel` UI |
| `Model.js` / `Model.test.js` | Pure JS view model, markup neutralization (`sanitizePlainText`), URL allowlist, Node tests |
| `i18n/en.json` | Flat translation catalog (every `strings.t("...")` key in `Panel.qml` must exist here) |
| `ci/tracked-devices.json` | Source-of-truth list of tracked non-LVFS devices and constraints |
| `ci/update_catalog.py` | Official vendor catalog sync script -> generates `config/bios-catalog.json` |
| `config/bios-catalog.json` | Generated BIOS catalog (versions, HTTPS URLs, byte sizes, SHA-256 digests) |
| `scripts/bios_update_core.py` | Shared stdlib-only core: DMI/CPUID/UEFI/power detection, strict matcher, verifier, ESP stager |
| `scripts/bios-update-check` | Unprivileged JSON CLI (`status`, `refresh-catalog`, `dry-run`) called by `Panel.qml` |
| `system/omarchy-bios-stage` | Privileged `pkexec` entry point installed at `/usr/local/bin/omarchy-bios-stage` |
| `system/spencerbull.bios-update.policy` | Polkit `auth_admin` policy for `/usr/local/bin/omarchy-bios-stage` |
| `install-system.sh` / `SHA256SUMS` | Digest-verified root installer (supports `--json`, `--install-and-stage`, `--uninstall`) |
| `tests/test_bios_update.py` | Python unit test suite (strictly non-destructive) |

---

## Non-Negotiable Safety Invariants

1. **Fail-Closed Device Matching:** Never weaken vendor, `systemId`, `product_name`, `arch`, or CPUID matching in `scripts/bios_update_core.py`.
2. **Power & Storage Constraints:** Keep `minBatteryPercent >= 60`, `requireAcPower: true`, UEFI mode check, and ESP free-space check enforced in **both** the UI and the privileged helper.
3. **Trusted Download Origins & Integrity:** Only allow HTTPS downloads from official vendor CDNs listed in `VENDOR_DOWNLOAD_HOSTS`. Every catalog entry **must** include an exact `sizeBytes` and 64-hex `sha256`. Never execute downloaded vendor `.exe` binaries under Wine or Linux.
4. **Non-Destructive Boot Handoff:**
   - Prefer UEFI Capsule-on-Disk (`EFI/UpdateCapsule/` + `OsIndications |= 0x04`) or `fwupdtool install-blob`.
   - For direct EFI binaries (`efibootmgr-bootnext-efi`), **always** use `efibootmgr --create-only` + `--bootnext` (never modify permanent `BootOrder`), and capture subprocess stdout so JSON output to `Panel.qml` is never corrupted.
5. **Omarchy Plugin UI Safety:**
   - Every QML `Text` element must set `textFormat: Text.PlainText`.
   - Any dynamic text sent to tooltips or notifications must pass through `Model.sanitizePlainText(...)`.
   - Always pass required properties to `qs.Ui` components (e.g. `PanelHero { iconComponent: Component { ... } }`) and avoid newer-only shell helpers like `WheelScroll` or static `KeyboardPanel { yielding: ... }` bindings so the plugin works across Omarchy releases.
6. **Keep `SHA256SUMS` In Sync:** Whenever `scripts/bios_update_core.py`, `system/omarchy-bios-stage`, or `system/spencerbull.bios-update.policy` changes, regenerate `SHA256SUMS`:
   ```bash
   sha256sum scripts/bios_update_core.py system/omarchy-bios-stage system/spencerbull.bios-update.policy > SHA256SUMS
   ```

---

## Agent Procedure: Adding a New Device & Opening a PR

Follow these steps in order when a user asks you to add support for a new laptop:

### 1. Gather Live Hardware Telemetry (Read-Only)
Inspect DMI, architecture, CPUID, UEFI, ESRT, and ESP on the target device (or ask the user for the output):
```bash
python3 scripts/bios-update-check status | jq '.hardware'
```
Confirm the device is not already supported on LVFS (`fwupdmgr get-devices` / `fwupdmgr get-updates`).

### 2. Research & Verify the Official Vendor Package (Never Guess)
- **For Dell:** Download `https://downloads.dell.com/catalog/CatalogIndexPC.cab`, confirm the exact 4-hex `systemID` and per-model `.cab` exist, and verify the latest BIOS `SoftwareComponent` has a valid `SHA256` and `downloads.dell.com` URL.
- **For other vendors:** Locate the official vendor catalog/feed, add the official CDN domain to `VENDOR_DOWNLOAD_HOSTS` and support domain to `Model.js` `isSafeDetailsUrl`, and implement a deterministic provider function in `ci/update_catalog.py`.
- **Inspect the actual downloaded BIOS binary in `/tmp` (read-only, never execute):**
  - Check for embedded 7z archive (`7z\xbc\xaf\x27\x1c`), `platform.ini` `[MULTI_FD]` CPUID rules, UEFI FMP Capsule GUID (`6dcbd5ed-e82d-4c44-bda1-7194199ad92a`), Insyde `$_IFLASH_BIOSIMG` + PE Authenticode cert, or Dell `PFS.HDR.`.
  - Confirm the exact `flashMethod` matches the binary structure AND the laptop's live UEFI capabilities (`capsuleOnDiskSupported`, `esrtSystemFirmwareGuid`, `secureBootEnabled`).
  - Clean up any temporary files in `/tmp` afterwards.

### 3. Update Config, Catalog, and Unit Tests
1. Add the device entry to `ci/tracked-devices.json` with accurate `vendor`, `systemId`, `marketingName`, `expectedProductNames`, `arch`, `flashMethod`, and `constraints` (`minBatteryPercent: 60`, `requireAcPower: true`, appropriate `minEspFreeMiB`).
2. Run the CI updater to populate `config/bios-catalog.json` and verify the live download URL & byte size:
   ```bash
   python3 ci/update_catalog.py --check-urls
   ```
3. Add positive & negative device-matching tests in `tests/test_bios_update.py`.
4. Update the supported devices table in `README.md`.

### 4. Validate Without Flashing
Run the full local validation suite (strictly non-destructive):
```bash
sha256sum -c SHA256SUMS
bash -n install-system.sh
python3 -m unittest discover -s tests -v
node --test Model.test.js
omarchy plugin validate .
python3 scripts/bios-update-check status | jq '{hardware, match, constraints, handoff}'
python3 scripts/bios-update-check dry-run | jq .
```
Do **not** run `--stage`, `--stage-and-reboot`, or `systemctl reboot` unless the user explicitly asks to perform the live test on their machine.

### 5. Open a Well-Evidenced PR
Create a feature branch (`feat/device-<slug>`), commit with a Conventional Commit message (`feat(device): add <Vendor> <Model> (<ID>)`), and open a PR using `.github/PULL_REQUEST_TEMPLATE.md` containing:
- Official vendor support link + `ci/update_catalog.py --check-urls` output (URL, size, SHA-256).
- Binary structure inspection summary proving `flashMethod` is correct.
- Read-only `bios-update-check status` and `dry-run` JSON output from real hardware.
- Before/after `bios_version` confirmation from real-hardware test (note clearly as `Draft` / `WIP` if awaiting user's live flash confirmation).
