## Summary

<!-- Briefly describe what this PR adds or fixes. -->

## Change Type

- [ ] Add new non-LVFS device (`ci/tracked-devices.json` + `config/bios-catalog.json`)
- [ ] Add new vendor catalog provider (`ci/update_catalog.py`)
- [ ] Plugin UI / UX / bug fix
- [ ] Documentation / CI

---

## New Device Proof Checklist *(Required for any PR adding a device)*

> **Safety notice:** BIOS flashing is use-at-your-own-risk and cannot be merged without concrete proof that the device identity, official download URL, payload format, and staging handoff all match real hardware.

### 1. Official Vendor Source & URL Verification
- **Official vendor support page URL:** <!-- e.g. https://www.dell.com/support/home/... -->
- **Why not LVFS?** <!-- e.g. fwupdmgr get-updates returns no System Firmware releases for this model -->
- **`python3 ci/update_catalog.py --check-urls` output:**
  ```text
  <!-- Paste output showing exact official HTTPS URL, version, size, and SHA-256 -->
  ```

### 2. Binary Payload & Flash Method Proof
- **Chosen `flashMethod`:** <!-- e.g. uefi-capsule-on-disk | insyde-multifd-efi | dell-pfs-capsule -->
- **Payload inspection summary:**
  ```text
  <!-- Paste evidence of inspected header/contents (e.g. FMP Capsule GUID & size, Insyde [MULTI_FD] CPUID table + $_IFLASH_BIOSIMG + Authenticode signer, or PFS.HDR.) -->
  ```

### 3. Live Hardware Match & Dry-Run Proof
- **`python3 scripts/bios-update-check status` & `dry-run` output (from target laptop):**
  ```json
  // Paste sanitized output showing match.matched=true, constraints.canStage=true, handoff.ready=true
  ```

### 4. Real-Hardware Verification
- **Before BIOS version (`/sys/class/dmi/id/bios_version`):** <!-- e.g. 1.5.2 -->
- **After BIOS version (`/sys/class/dmi/id/bios_version`):** <!-- e.g. 1.6.0 -->
- **Notes / caveats observed during flash:** <!-- e.g. Secure Boot state, boot time, AC/battery behavior -->

---

## Validation Checklist *(Required for all PRs)*

- [ ] `python3 -m unittest discover -s tests -v` passes
- [ ] `node --test Model.test.js` passes
- [ ] `bash -n install-system.sh` passes
- [ ] `sha256sum -c SHA256SUMS` passes (regenerated if privileged files changed)
- [ ] `omarchy plugin validate .` passes
- [ ] Confirmed no secrets, personal tokens, or untrusted download URLs were added
