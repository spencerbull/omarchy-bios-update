# Contributing to `omarchy-bios-update`

Thank you for helping expand safe, transparent BIOS updates for non-LVFS Linux hardware!

> [!CAUTION]
> **Safety First:** A mismatched BIOS entry can brick someone else's laptop. Pull requests that add a device **without verifiable proof** of official vendor provenance, exact DMI identity, payload structure, and real-hardware testing will not be merged.

---

## Commit Guidelines

Use clear [Conventional Commits](https://www.conventionalcommits.org/):

- `feat(device): add <Vendor> <Model> (<DeviceID>)` — adding a new tracked device
- `feat(vendor): add <Vendor> catalog sync provider` — adding a new OEM catalog source
- `feat(ux): ...` — panel / QML / i18n improvements
- `fix(...): ...` — bug fixes
- `chore(catalog): ...` — automated or manual `config/bios-catalog.json` syncs
- `docs: ...` — documentation updates

### Before You Commit

1. **If you modify any privileged file** (`scripts/bios_update_core.py`, `system/omarchy-bios-stage`, or `system/spencerbull.bios-update.policy`), you **must** regenerate `SHA256SUMS`:
   ```bash
   sha256sum scripts/bios_update_core.py system/omarchy-bios-stage system/spencerbull.bios-update.policy > SHA256SUMS
   sha256sum -c SHA256SUMS
   ```
2. **Run all local checks:**
   ```bash
   python3 -m unittest discover -s tests -v
   node --test Model.test.js
   bash -n install-system.sh
   omarchy plugin validate .
   ```
3. Keep PRs focused — one device (or closely related model family) per PR makes verification straightforward.

---

## Adding a New Device

### Step 1: Collect Exact Hardware Identity on the Target Machine

Run this read-only command on the laptop you want to add:

```bash
for f in sys_vendor product_name product_sku product_family board_name bios_version bios_date; do
  printf "%-16s: %s\n" "$f" "$(cat /sys/class/dmi/id/$f 2>/dev/null)"
done
uname -m
python3 scripts/bios-update-check status | jq '.hardware'
```

Confirm first that the device is **not already updated via LVFS** (`fwupdmgr refresh && fwupdmgr get-updates`).

### Step 2: Verify the Official Vendor Download & Payload Format

- **Dell devices:** Verify the 4-hex `product_sku` exists in Dell's official `https://downloads.dell.com/catalog/CatalogIndexPC.cab`. Add the device entry to [ci/tracked-devices.json](ci/tracked-devices.json) and run:
  ```bash
  python3 ci/update_catalog.py --check-urls
  ```
- **Other vendors (Lenovo, HP, Framework, ASUS, etc.):**
  1. Ensure the official vendor CDN hostname is in `VENDOR_DOWNLOAD_HOSTS` in [scripts/bios_update_core.py](scripts/bios_update_core.py) and official release-notes host in `isSafeDetailsUrl` in [Model.js](Model.js).
  2. Implement a deterministic catalog sync provider in [ci/update_catalog.py](ci/update_catalog.py) so CI can keep the entry up to date automatically (no hardcoded unverified links).
  3. Download the official vendor package and inspect its actual binary structure to confirm the correct `flashMethod`:
     - `uefi-capsule-on-disk` — signed UEFI FMP `.cap` (`6dcbd5ed-e82d-4c44-bda1-7194199ad92a`)
     - `insyde-multifd-efi` — Insyde 7z SFX with `platform.ini` `[MULTI_FD]` CPUID rules and signed `$_IFLASH_BIOSIMG` `.fd` images
     - `dell-pfs-capsule` — Dell `PFS.HDR.` `.exe` wrapped with ESRT `EFI_CAPSULE_HEADER`
     - Or add & unit-test a new verified `flashMethod` if required by the vendor.

### Step 3: Validate Matching, Dry-Run, and Real Hardware Update

1. Add a unit test for the new device in [tests/test_bios_update.py](tests/test_bios_update.py) (both positive match and fail-closed mismatch).
2. Run the read-only checks on the actual target laptop:
   ```bash
   python3 scripts/bios-update-check status | jq '{hardware, match, constraints, handoff}'
   python3 scripts/bios-update-check dry-run | jq .
   ```
3. Test staging and flashing on the real laptop (with AC plugged in and ≥60% battery) and verify `/sys/class/dmi/id/bios_version` updated cleanly after reboot.

---

## Required Proof in Every New Device PR

Every PR adding a device to `ci/tracked-devices.json` / `config/bios-catalog.json` **must** include all four pieces of proof in the PR description (see [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md)):

1. **Official Link & Provenance Proof:**
   - Official vendor support page URL for the exact model.
   - Output of `python3 ci/update_catalog.py --check-urls` showing the official CDN URL (e.g. `https://downloads.dell.com/...`), byte size, and SHA-256 pulled directly from the vendor's catalog.
2. **Binary & Flash-Method Proof:**
   - Evidence of the inspected package format (e.g. FMP Capsule GUID + item count, Insyde `[MULTI_FD]` CPUID table + Authenticode signer, or `PFS.HDR.` magic) showing why the chosen `flashMethod` matches the hardware.
3. **Read-Only Hardware Match & Dry-Run Proof:**
   - Sanitized output of `python3 scripts/bios-update-check status` and `python3 scripts/bios-update-check dry-run` from the real device confirming `match.matched: true`, `constraints.canStage: true`, and `handoff.ready: true`.
4. **End-to-End Working Proof:**
   - Before and after `cat /sys/class/dmi/id/bios_version` (and optionally `bios_date`) from a successful flash on the real device (or, if already on the latest BIOS, explicit proof of `--stage` verification + boot entry / capsule staging verification).
