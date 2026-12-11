#!/usr/bin/env python3
"""Comprehensive unit & safety tests for Dell BIOS catalog, matcher, constraints, and stager.

All tests are strictly non-destructive: no real ESP writes, no efivars writes, no reboots.
"""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "ci"))

import bios_update_core as core  # noqa: E402
import update_catalog as ci_cat  # noqa: E402

CATALOG_PATH = REPO_ROOT / "config" / "bios-catalog.json"


def make_hw(
    *,
    vendor: str = "Dell Inc.",
    product_name: str = "XPS 13 DX13260",
    system_id: str = "0E53",
    bios_version: str = "1.3.0",
    arch: str = "x86_64",
    cpuid_eax: str = "000C06C3",
    uefi_booted: bool = True,
    capsule_on_disk: bool = True,
    secure_boot: bool = True,
    esrt_guid: str = "96cf79fb-c159-4f0b-b31c-1c5f48016fb0",
    ac_online: bool = True,
    battery_present: bool = True,
    battery_percent: int | None = 75,
    esp_found: bool = True,
    esp_free_mib: int = 512,
) -> dict:
    return {
        "sysVendor": vendor,
        "productName": product_name,
        "systemId": system_id,
        "productFamily": "XPS",
        "boardName": "0TEST0",
        "biosVersion": bios_version,
        "biosDate": "06/30/2026",
        "arch": arch,
        "cpuidEax": cpuid_eax,
        "uefiBooted": uefi_booted,
        "osIndicationsSupported": "0x45" if capsule_on_disk else "0x41",
        "capsuleOnDiskSupported": capsule_on_disk,
        "secureBootEnabled": secure_boot,
        "esrtSystemFirmwareGuid": esrt_guid,
        "esp": {
            "found": esp_found,
            "mountPoint": "/boot/efi" if esp_found else "",
            "source": "/dev/nvme0n1p1" if esp_found else "",
            "freeMiB": esp_free_mib,
            "totalMiB": 1024,
        },
        "power": {
            "acPresent": True,
            "acOnline": ac_online,
            "batteryPresent": battery_present,
            "batteryPercent": battery_percent,
            "batteryStatus": "Charging" if ac_online else "Discharging",
        },
    }


class TestCatalogValidation(unittest.TestCase):
    def test_bundled_catalog_valid(self):
        cat = core.load_and_validate_catalog(CATALOG_PATH)
        self.assertEqual(cat["schemaVersion"], 1)
        self.assertIn("0E53", cat["devices"])
        self.assertIn("0E54", cat["devices"])
        self.assertIn("0D8E", cat["devices"])
        self.assertEqual(cat["devices"]["0D8E"]["arch"], "aarch64")
        self.assertEqual(cat["devices"]["0D8E"]["flashMethod"], "uefi-capsule-on-disk")
        self.assertEqual(cat["devices"]["0E53"]["flashMethod"], "insyde-multifd-efi")

    def test_rejects_untrusted_download_url(self):
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cat["devices"]["0E53"]["latest"]["downloadUrl"] = "https://evil.example.com/bios.exe"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps(cat), encoding="utf-8")
            with self.assertRaises(ValueError):
                core.load_and_validate_catalog(p)

    def test_rejects_bad_sha256(self):
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cat["devices"]["0E53"]["latest"]["sha256"] = "not-a-sha"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps(cat), encoding="utf-8")
            with self.assertRaises(ValueError):
                core.load_and_validate_catalog(p)

    def test_rejects_filename_path_traversal(self):
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cat["devices"]["0E53"]["latest"]["fileName"] = "../../etc/cron.d/pwn"
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.json"
            p.write_text(json.dumps(cat), encoding="utf-8")
            with self.assertRaises(ValueError):
                core.load_and_validate_catalog(p)

    def test_ci_version_and_date_parsing(self):
        self.assertEqual(ci_cat.normalize_version("01.00.01"), "1.0.1")
        self.assertEqual(ci_cat.parse_version_tuple("1.26.0"), (1, 26, 0))
        self.assertEqual(ci_cat.parse_release_date("November 22, 2026"), "2026-11-22")
        self.assertEqual(core.compare_versions("1.3.0", "1.6.0"), -1)
        self.assertEqual(core.compare_versions("1.6.0", "1.6.0"), 0)
        self.assertEqual(core.compare_versions("1.7.0", "1.6.0"), 1)


class TestStrictDeviceMatching(unittest.TestCase):
    def setUp(self):
        self.catalog = core.load_and_validate_catalog(CATALOG_PATH)

    def test_matches_xps13_dx13260(self):
        hw = make_hw(system_id="0E53", product_name="XPS 13 DX13260", bios_version="1.3.0", arch="x86_64")
        m = core.match_device(hw, self.catalog)
        self.assertTrue(m["matched"])
        self.assertTrue(m["updateAvailable"])

    def test_matches_xps16_spark_dx16263(self):
        hw = make_hw(system_id="0D8E", product_name="XPS 16 DX16263", bios_version="1.2.0", arch="aarch64")
        m = core.match_device(hw, self.catalog)
        self.assertTrue(m["matched"])
        self.assertTrue(m["updateAvailable"])
        self.assertEqual(m["device"]["flashMethod"], "uefi-capsule-on-disk")

    def test_rejects_non_matching_vendor(self):
        hw = make_hw(vendor="LENOVO")
        m = core.match_device(hw, self.catalog)
        self.assertFalse(m["matched"])
        self.assertEqual(m["reason"], "vendor_mismatch")

    def test_rejects_unknown_system_id(self):
        hw = make_hw(system_id="0D12", product_name="Dell Pro Max 16 Plus MB16250")
        m = core.match_device(hw, self.catalog)
        self.assertFalse(m["matched"])
        self.assertEqual(m["reason"], "unknown_system_id")

    def test_rejects_product_name_mismatch_for_same_sku(self):
        hw = make_hw(system_id="0E53", product_name="XPS 15 9530")
        m = core.match_device(hw, self.catalog)
        self.assertFalse(m["matched"])
        self.assertEqual(m["reason"], "product_name_mismatch")

    def test_rejects_arch_mismatch(self):
        hw = make_hw(system_id="0D8E", product_name="XPS 16 DX16263", arch="x86_64")
        m = core.match_device(hw, self.catalog)
        self.assertFalse(m["matched"])
        self.assertEqual(m["reason"], "arch_mismatch")


class TestPowerAndStorageConstraints(unittest.TestCase):
    def setUp(self):
        self.catalog = core.load_and_validate_catalog(CATALOG_PATH)

    def test_requires_at_least_60_percent_battery(self):
        hw59 = make_hw(ac_online=True, battery_percent=59)
        m = core.match_device(hw59, self.catalog)
        c59 = core.evaluate_constraints(hw59, m)
        self.assertFalse(c59["canStage"])
        self.assertTrue(any("59%" in b for b in c59["blockers"]))

        hw60 = make_hw(ac_online=True, battery_percent=60)
        c60 = core.evaluate_constraints(hw60, m)
        self.assertTrue(c60["canStage"])

    def test_requires_ac_power_connected(self):
        hw = make_hw(ac_online=False, battery_percent=95)
        m = core.match_device(hw, self.catalog)
        c = core.evaluate_constraints(hw, m)
        self.assertFalse(c["canStage"])
        self.assertTrue(any("AC power" in b for b in c["blockers"]))

    def test_catalog_cannot_weaken_60_percent_or_ac_power_floor(self):
        hw = make_hw(ac_online=False, battery_percent=20)
        m = core.match_device(hw, self.catalog)
        # Attempt to weaken constraints via a crafted catalog entry
        tampered = json.loads(json.dumps(m))
        tampered["device"]["constraints"] = {
            "minBatteryPercent": 0,
            "requireAcPower": False,
            "minEspFreeMiB": 1,
        }
        c = core.evaluate_constraints(hw, tampered)
        self.assertFalse(c["canStage"])
        self.assertEqual(c["minBatteryPercent"], 60)
        self.assertTrue(c["requireAcPower"])
        self.assertEqual(c["minEspFreeMiB"], 64)

    def test_requires_esp_free_space(self):
        hw = make_hw(ac_online=True, battery_percent=80, esp_free_mib=40)
        m = core.match_device(hw, self.catalog)
        c = core.evaluate_constraints(hw, m)
        self.assertFalse(c["canStage"])
        self.assertTrue(any("40 MiB" in b for b in c["blockers"]))

    def test_sysfs_power_reader(self):
        with tempfile.TemporaryDirectory() as td:
            ps = Path(td)
            (ps / "AC").mkdir()
            (ps / "AC" / "type").write_text("Mains\n")
            (ps / "AC" / "online").write_text("1\n")
            (ps / "BAT0").mkdir()
            (ps / "BAT0" / "type").write_text("Battery\n")
            (ps / "BAT0" / "capacity").write_text("64\n")
            (ps / "BAT0" / "status").write_text("Charging\n")
            # Peripheral device battery should be ignored
            (ps / "hidpp_battery_0").mkdir()
            (ps / "hidpp_battery_0" / "type").write_text("Battery\n")
            (ps / "hidpp_battery_0" / "scope").write_text("Device\n")
            (ps / "hidpp_battery_0" / "capacity").write_text("10\n")

            state = core.read_power_state(ps)
            self.assertTrue(state["acOnline"])
            self.assertEqual(state["batteryPercent"], 64)


class TestPayloadStructuresAndDryRun(unittest.TestCase):
    def test_cpuid_eax_reconstruction(self):
        # Panther Lake: 0x000C06C3 -> family 6, model 0xCC (204), stepping 3
        self.assertEqual(f"{core.compute_x86_cpuid_eax(6, 0xCC, 3):08X}", "000C06C3")
        # Wildcat Lake: 0x000D0651 -> family 6, model 0xD5 (213), stepping 1
        self.assertEqual(f"{core.compute_x86_cpuid_eax(6, 0xD5, 1):08X}", "000D0651")

    def test_multifd_selection_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "platform.ini").write_text(
                "[MULTI_FD]\n"
                "Flag=1\n"
                "FD#01=CPUID,FFFFFFFF,000D0651,DX13260WCL.fd\n"
                "FD#02=CPUID,FFFFFFFF,000C06C3,DX13260PTL.fd\n",
                encoding="utf-8",
            )
            # Build minimal synthetic PE32+ with $_IFLASH_BIOSIMG and non-zero security dir
            pe = bytearray(0x400)
            pe[0:2] = b"MZ"
            struct.pack_into("<I", pe, 0x3C, 0x80)
            pe[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", pe, 0x80 + 24, 0x20B)  # PE32+
            dd_off = 0x80 + 24 + 112
            struct.pack_into("<II", pe, dd_off + 4 * 8, 0x300, 128)  # non-zero cert
            pe[0x200:0x210] = b"$_IFLASH_BIOSIMG"
            (d / "DX13260PTL.fd").write_bytes(bytes(pe))
            (d / "DX13260WCL.fd").write_bytes(bytes(pe))

            fd_path, meta = core.select_multifd_image(d, "000C06C3")
            self.assertEqual(fd_path.name, "DX13260PTL.fd")
            self.assertEqual(meta["liveCpuid"], "0x000C06C3")

            with self.assertRaises(ValueError):
                core.select_multifd_image(d, "00099999")  # Unmatched CPUID must fail closed

            # Path traversal in platform.ini [MULTI_FD] must be rejected
            (d / "platform.ini").write_text(
                "[MULTI_FD]\nFD#01=CPUID,FFFFFFFF,000C06C3,../../evil.fd\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                core.select_multifd_image(d, "000C06C3")

            # Symlinked .fd file must be rejected
            (d / "platform.ini").write_text(
                "[MULTI_FD]\nFD#01=CPUID,FFFFFFFF,000C06C3,link.fd\n",
                encoding="utf-8",
            )
            (d / "link.fd").symlink_to(d / "DX13260PTL.fd")
            with self.assertRaises(ValueError):
                core.select_multifd_image(d, "000C06C3")

    def test_verify_fmp_capsule_and_wrap_header(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # Build minimal valid FMP capsule
            payload = b"\xAA" * 64
            hdr_sz = 32
            fmp_hdr = struct.pack("<IHH", 1, 0, 1)
            total = hdr_sz + len(fmp_hdr) + len(payload)
            cap = bytearray(total)
            cap[:16] = core.EFI_FMP_CAPSULE_GUID.bytes_le
            struct.pack_into("<III", cap, 16, hdr_sz, 0, total)
            cap[hdr_sz : hdr_sz + len(fmp_hdr)] = fmp_hdr
            cap[hdr_sz + len(fmp_hdr) :] = payload
            cap_path = d / "Full.cap"
            cap_path.write_bytes(bytes(cap))

            info = core.verify_fmp_capsule(cap_path)
            self.assertEqual(info["payloadItemCount"], 1)
            self.assertEqual(info["imageSize"], total)

            # Corrupt size must fail
            bad_path = d / "Bad.cap"
            bad_path.write_bytes(bytes(cap) + b"\x00")
            with self.assertRaises(ValueError):
                core.verify_fmp_capsule(bad_path)

            # Wrap header check
            raw_in = d / "raw.bin"
            raw_in.write_bytes(b"TESTPAYLOAD")
            wrapped = d / "wrapped.cap"
            esrt = "96cf79fb-c159-4f0b-b31c-1c5f48016fb0"
            core.wrap_uefi_capsule_header(raw_in, wrapped, esrt)
            wbytes = wrapped.read_bytes()
            self.assertEqual(len(wbytes), 4096 + len(b"TESTPAYLOAD"))
            self.assertEqual(uuid.UUID(bytes_le=wbytes[:16]), uuid.UUID(esrt))
            whdr, wflags, wsize = struct.unpack_from("<III", wbytes, 16)
            self.assertEqual(whdr, 4096)
            self.assertEqual(wflags, 0x00070000)
            self.assertEqual(wsize, len(wbytes))

    def test_dry_run_stage_does_not_mutate_and_blocks_under_60_percent(self):
        hw_ok = make_hw(
            system_id="0D8E",
            product_name="XPS 16 DX16263",
            arch="aarch64",
            bios_version="1.2.0",
            ac_online=True,
            battery_percent=82,
            capsule_on_disk=True,
        )
        res = core.stage_bios_update(CATALOG_PATH, dry_run=True, hw_override=hw_ok)
        self.assertTrue(res["ok"])
        self.assertFalse(res["staged"])
        self.assertEqual(res["plan"]["handoff"]["strategy"], "capsule-on-disk")

        hw_low = make_hw(
            system_id="0D8E",
            product_name="XPS 16 DX16263",
            arch="aarch64",
            bios_version="1.2.0",
            ac_online=True,
            battery_percent=55,
            capsule_on_disk=True,
        )
        with self.assertRaises(RuntimeError):
            core.stage_bios_update(CATALOG_PATH, dry_run=True, hw_override=hw_low)

    def test_real_inspected_dell_payloads_if_present(self):
        dx13_dir = Path("/tmp/dell-bios-inspect/DX13260_1.6.0.exe_ex")
        dx16_cap = Path("/tmp/dell-bios-inspect/DX16263_1.3.1.exe_ex/Full.cap")
        if dx13_dir.is_dir():
            ptl, meta = core.select_multifd_image(dx13_dir, "000C06C3")
            self.assertEqual(ptl.name, "DX13260PTL.fd")
            self.assertGreater(meta["authenticodeBytes"], 0)
            wcl, _ = core.select_multifd_image(dx13_dir, "000D0651")
            self.assertEqual(wcl.name, "DX13260WCL.fd")
        if dx16_cap.is_file():
            info = core.verify_fmp_capsule(dx16_cap)
            self.assertEqual(info["payloadItemCount"], 10)


class TestSetupStateInspection(unittest.TestCase):
    def _load_check_module(self):
        import importlib.machinery
        import importlib.util

        script = REPO_ROOT / "scripts" / "bios-update-check"
        loader = importlib.machinery.SourceFileLoader("bios_update_check", str(script))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_detects_missing_outdated_ready_and_missing_deps(self):
        mod = self._load_check_module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = root / "plugin"
            sysroot = root / "sys"
            plugin.mkdir()
            sysroot.mkdir()

            src_a = plugin / "a.py"
            src_a.write_text("v2", encoding="utf-8")
            sha_a = core.sha256_file(src_a)
            (plugin / "SHA256SUMS").write_text(f"{sha_a}  a.py\n", encoding="utf-8")
            (plugin / "install-system.sh").write_text("#!/bin/bash\n", encoding="utf-8")

            dest_a = sysroot / "a.py"
            fmap = {"a.py": dest_a}
            ok_which = lambda name: f"/usr/bin/{name}" if name in ("pkexec", "bsdtar") else None

            # 1. Missing installed file
            s_missing = mod.inspect_setup_state(plugin, fmap, ok_which)
            self.assertEqual(s_missing["status"], "missing")
            self.assertFalse(s_missing["installed"])
            self.assertTrue(s_missing["canSelfInstall"])

            # 2. Outdated installed file (digest mismatch)
            dest_a.write_text("v1", encoding="utf-8")
            s_outdated = mod.inspect_setup_state(plugin, fmap, ok_which)
            self.assertEqual(s_outdated["status"], "outdated")
            self.assertFalse(s_outdated["installed"])
            self.assertTrue(s_outdated["needsUpdate"])

            # 3. Matching installed file -> ready
            dest_a.write_text("v2", encoding="utf-8")
            s_ready = mod.inspect_setup_state(plugin, fmap, ok_which)
            self.assertEqual(s_ready["status"], "ready")
            self.assertTrue(s_ready["installed"])

            # 4. Missing required tool -> missing_deps
            s_deps = mod.inspect_setup_state(plugin, fmap, lambda name: None)
            self.assertEqual(s_deps["status"], "missing_deps")
            self.assertFalse(s_deps["canSelfInstall"])
            self.assertIn("pkexec", s_deps["missingTools"])


if __name__ == "__main__":
    unittest.main()
