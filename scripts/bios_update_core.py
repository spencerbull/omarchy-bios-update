#!/usr/bin/env python3
"""Core hardware detection, multi-vendor catalog matching, constraint verification,
and EFI staging for Omarchy BIOS Update (non-LVFS devices, starting with Dell).

Security & Safety Design:
- Zero third-party Python dependencies (standard library only).
- Fail-closed multi-layer device matching:
    1. DMI sys_vendor matches expectedVendors for the device
    2. DMI product_sku (or vendor device key) matches catalog entry
    3. DMI product_name matches expectedProductNames
    4. Architecture (uname -m) matches catalog arch
    5. Multi-FD packages match live x86 CPUID against platform.ini [MULTI_FD]
- Hard power & storage constraints enforced both in UI and privileged stager:
    - AC power MUST be connected
    - Battery charge MUST be >= 60% (when battery is present)
    - EFI System Partition MUST have >= minEspFreeMiB free space
    - System MUST be booted in UEFI mode
- Cryptographic integrity:
    - HTTPS-only downloads restricted to per-vendor trusted CDN hosts
    - Exact byte size AND SHA-256 verification before extraction
    - Structural payload verification (UEFI FMP Capsule / Insyde $_IFLASH / Dell PFS)
    - Atomic write + fsync + read-back SHA-256 verification on ESP before arming boot
"""

from __future__ import annotations

import configparser
import ctypes
import datetime as dt
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

# UEFI constants
EFI_GLOBAL_VARIABLE_GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
EFI_FMP_CAPSULE_GUID = uuid.UUID("6dcbd5ed-e82d-4c44-bda1-7194199ad92a")

EFI_OS_INDICATIONS_BOOT_TO_FW_UI = 0x0000000000000001
EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED = 0x0000000000000004

EFI_VARIABLE_NON_VOLATILE = 0x00000001
EFI_VARIABLE_BOOTSERVICE_ACCESS = 0x00000002
EFI_VARIABLE_RUNTIME_ACCESS = 0x00000004
EFI_VAR_ATTR_NV_BS_RT = (
    EFI_VARIABLE_NON_VOLATILE
    | EFI_VARIABLE_BOOTSERVICE_ACCESS
    | EFI_VARIABLE_RUNTIME_ACCESS
)

CAPSULE_FLAGS_PERSIST_ACROSS_RESET = 0x00010000
CAPSULE_FLAGS_POPULATE_SYSTEM_TABLE = 0x00020000
CAPSULE_FLAGS_INITIATE_RESET = 0x00040000

# Linux ioctl constants for chattr -i on efivarfs
FS_IOC_GETFLAGS = 0x80086601
FS_IOC_SETFLAGS = 0x40086602
FS_IMMUTABLE_FL = 0x00000010

VENDOR_DOWNLOAD_HOSTS: dict[str, set[str]] = {
    "dell": {"downloads.dell.com"},
    "lenovo": {"download.lenovo.com"},
    "hp": {"ftp.hp.com", "ftp.ext.hp.com"},
    "framework": {"downloads.frame.work"},
    "asus": {"dlcdnets.asus.com"},
}
ALLOWED_DOWNLOAD_HOSTS = set().union(*VENDOR_DOWNLOAD_HOSTS.values())
MAX_BIOS_BYTES = 256 * 1024 * 1024  # 256 MiB hard safety cap
MAX_CATALOG_BYTES = 512 * 1024  # 512 KiB cap for JSON catalog
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SYSTEM_ID_RE = re.compile(r"^[A-Z0-9._-]{2,32}$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

STAGED_STATE_PATH = Path("/var/lib/omarchy-bios-update/last-staged.json")
CAPSULE_ON_DISK_REL = Path("EFI/UpdateCapsule/CapsuleUpdateFile0001.bin")
DIRECT_EFI_DIR_REL = Path("EFI/OmarchyBiosUpdate")
DIRECT_EFI_NAME = "BiosFlash.efi"
EFI_BOOT_LABEL_PREFIX = "Omarchy BIOS"


def parse_version_tuple(version: str) -> tuple[int, ...]:
    cleaned = (version or "").strip().lstrip("vV")
    parts: list[int] = []
    for token in re.split(r"[.\-_]+", cleaned):
        if not token:
            continue
        m = re.match(r"^(\d+)", token)
        parts.append(int(m.group(1)) if m else 0)
    return tuple(parts) if parts else (0,)


def compare_versions(current: str, latest: str) -> int:
    """Return -1 if current < latest, 0 if equal, 1 if current > latest."""
    a = list(parse_version_tuple(current))
    b = list(parse_version_tuple(latest))
    n = max(len(a), len(b))
    a.extend([0] * (n - len(a)))
    b.extend([0] * (n - len(b)))
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def compute_x86_cpuid_eax(family: int, model: int, stepping: int) -> int:
    """Reconstruct x86 CPUID leaf 1 EAX from /proc/cpuinfo family/model/stepping."""
    if family <= 0x0F:
        base_family = family & 0x0F
        ext_family = 0
    else:
        base_family = 0x0F
        ext_family = (family - 0x0F) & 0xFF

    if family in (0x06, 0x0F):
        base_model = model & 0x0F
        ext_model = (model >> 4) & 0x0F
    else:
        base_model = model & 0x0F
        ext_model = 0

    return (
        (ext_family << 20)
        | (ext_model << 16)
        | (base_family << 8)
        | (base_model << 4)
        | (stepping & 0x0F)
    )


def read_x86_cpuid_eax(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> int | None:
    """Read x86 CPUID leaf 1 EAX from /proc/cpuinfo (works unprivileged)."""
    text = _read_text(cpuinfo_path)
    if not text:
        return None
    family = model = stepping = None
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = [p.strip() for p in line.split(":", 1)]
        if k == "cpu family" and family is None:
            try:
                family = int(v)
            except ValueError:
                pass
        elif k == "model" and model is None:
            try:
                model = int(v)
            except ValueError:
                pass
        elif k == "stepping" and stepping is None:
            try:
                stepping = int(v)
            except ValueError:
                pass
        if family is not None and model is not None and stepping is not None:
            return compute_x86_cpuid_eax(family, model, stepping)
    return None


def read_efivar_bytes(name: str, guid: str = EFI_GLOBAL_VARIABLE_GUID, efivars_dir: Path = Path("/sys/firmware/efi/efivars")) -> bytes | None:
    path = efivars_dir / f"{name}-{guid}"
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) < 4:
        return None
    return raw[4:]  # Strip 4-byte attributes prefix


def read_os_indications_supported(efivars_dir: Path = Path("/sys/firmware/efi/efivars")) -> int | None:
    payload = read_efivar_bytes("OsIndicationsSupported", efivars_dir=efivars_dir)
    if payload is None or len(payload) < 8:
        return None
    return struct.unpack_from("<Q", payload, 0)[0]


def read_secure_boot_enabled(efivars_dir: Path = Path("/sys/firmware/efi/efivars")) -> bool | None:
    payload = read_efivar_bytes("SecureBoot", efivars_dir=efivars_dir)
    if payload is None or len(payload) < 1:
        return None
    return payload[0] == 1


def read_esrt_system_firmware_guid(esrt_dir: Path = Path("/sys/firmware/efi/esrt/entries")) -> str | None:
    """Return the System Firmware ESRT GUID (fw_type == 1) if readable."""
    if esrt_dir.is_dir():
        for entry in sorted(esrt_dir.iterdir()):
            if not entry.is_dir():
                continue
            fw_type = _read_text(entry / "fw_type")
            fw_class = _read_text(entry / "fw_class")
            if fw_type == "1" and fw_class:
                try:
                    return str(uuid.UUID(fw_class))
                except ValueError:
                    continue

    # Non-root fallback via fwupdmgr (which exposes ESRT GUIDs over D-Bus)
    if shutil.which("fwupdmgr"):
        try:
            res = subprocess.run(
                ["fwupdmgr", "get-devices", "--json"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                for dev in data.get("Devices") or []:
                    if dev.get("Plugin") in ("uefi_capsule", "uefi") and (
                        "system firmware" in (dev.get("Name") or "").lower()
                    ):
                        guids = dev.get("Guid") or []
                        if guids:
                            return str(uuid.UUID(guids[0]))
        except Exception:
            pass
    return None


def find_esp_mount(mounts_file: Path = Path("/proc/mounts")) -> dict[str, Any]:
    """Locate the mounted FAT/vfat EFI System Partition and measure free space."""
    candidates: list[tuple[int, str, str]] = []
    preferred = {"/boot/efi": 0, "/efi": 1, "/boot": 2}
    text = _read_text(mounts_file)
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        source, target, fstype = parts[0], parts[1], parts[2]
        if fstype not in ("vfat", "msdos", "fat32"):
            continue
        target_path = Path(target)
        has_efi_dir = (target_path / "EFI").is_dir() or (target_path / "efi").is_dir()
        if target in preferred or has_efi_dir:
            rank = preferred.get(target, 10)
            candidates.append((rank, target, source))

    if not candidates:
        return {"found": False, "mountPoint": "", "source": "", "freeMiB": 0, "totalMiB": 0}

    candidates.sort(key=lambda c: c[0])
    _, target, source = candidates[0]
    try:
        st = os.statvfs(target)
        free_mib = int((st.f_bavail * st.f_frsize) // (1024 * 1024))
        total_mib = int((st.f_blocks * st.f_frsize) // (1024 * 1024))
    except OSError:
        free_mib = 0
        total_mib = 0

    return {
        "found": True,
        "mountPoint": target,
        "source": source,
        "freeMiB": free_mib,
        "totalMiB": total_mib,
    }


def read_power_state(power_supply_dir: Path = Path("/sys/class/power_supply")) -> dict[str, Any]:
    """Read AC adapter online status and battery percentage directly from sysfs."""
    ac_present = False
    ac_online = False
    batteries: list[dict[str, Any]] = []

    if power_supply_dir.is_dir():
        for dev in sorted(power_supply_dir.iterdir()):
            if not dev.is_dir():
                continue
            ptype = _read_text(dev / "type")
            if ptype == "Mains":
                ac_present = True
                if _read_text(dev / "online") == "1":
                    ac_online = True
            elif ptype == "USB":
                # USB-C PD chargers can show up as USB power_supply with online=1
                scope = _read_text(dev / "scope")
                if scope != "Device" and _read_text(dev / "online") == "1":
                    ac_present = True
                    ac_online = True
            elif ptype == "Battery":
                scope = _read_text(dev / "scope")
                if scope == "Device":
                    continue  # Ignore peripheral batteries (mouse, stylus, etc.)
                cap_str = _read_text(dev / "capacity")
                status = _read_text(dev / "status") or "Unknown"
                try:
                    cap = int(cap_str)
                except ValueError:
                    continue
                batteries.append({"name": dev.name, "capacity": cap, "status": status})

    if batteries:
        # Use minimum battery percentage across system batteries (conservative) or single battery
        battery_percent = min(b["capacity"] for b in batteries)
        battery_status = batteries[0]["status"]
        # If any battery explicitly reports Charging or Full, AC is effectively present
        if not ac_online and any(b["status"] in ("Charging", "Full") for b in batteries):
            ac_online = True
    else:
        battery_percent = None
        battery_status = "NoBattery"

    return {
        "acPresent": ac_present,
        "acOnline": ac_online,
        "batteryPresent": len(batteries) > 0,
        "batteryPercent": battery_percent,
        "batteryStatus": battery_status,
    }


def detect_hardware(
    dmi_dir: Path = Path("/sys/class/dmi/id"),
    efi_dir: Path = Path("/sys/firmware/efi"),
    power_supply_dir: Path = Path("/sys/class/power_supply"),
    mounts_file: Path = Path("/proc/mounts"),
    cpuinfo_path: Path = Path("/proc/cpuinfo"),
    arch_override: str | None = None,
) -> dict[str, Any]:
    """Collect full read-only hardware, UEFI, ESP, and power telemetry."""
    sys_vendor = _read_text(dmi_dir / "sys_vendor")
    product_name = _read_text(dmi_dir / "product_name")
    product_sku = _read_text(dmi_dir / "product_sku").upper()
    product_family = _read_text(dmi_dir / "product_family")
    board_name = _read_text(dmi_dir / "board_name")
    bios_version = _read_text(dmi_dir / "bios_version")
    bios_date = _read_text(dmi_dir / "bios_date")
    arch = arch_override or platform.machine()

    uefi_booted = efi_dir.is_dir()
    efivars_dir = efi_dir / "efivars"
    os_ind_supported = read_os_indications_supported(efivars_dir) if uefi_booted else None
    capsule_on_disk = bool(
        os_ind_supported is not None
        and (os_ind_supported & EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED)
    )
    secure_boot = read_secure_boot_enabled(efivars_dir) if uefi_booted else None
    esrt_guid = read_esrt_system_firmware_guid(efi_dir / "esrt" / "entries") if uefi_booted else None

    cpuid_eax = read_x86_cpuid_eax(cpuinfo_path) if arch in ("x86_64", "i686") else None
    esp = find_esp_mount(mounts_file)
    power = read_power_state(power_supply_dir)

    return {
        "sysVendor": sys_vendor,
        "productName": product_name,
        "systemId": product_sku,
        "productFamily": product_family,
        "boardName": board_name,
        "biosVersion": bios_version,
        "biosDate": bios_date,
        "arch": arch,
        "cpuidEax": f"{cpuid_eax:08X}" if cpuid_eax is not None else "",
        "uefiBooted": uefi_booted,
        "osIndicationsSupported": f"0x{os_ind_supported:x}" if os_ind_supported is not None else "",
        "capsuleOnDiskSupported": capsule_on_disk,
        "secureBootEnabled": secure_boot,
        "esrtSystemFirmwareGuid": esrt_guid or "",
        "esp": esp,
        "power": power,
    }


def _validate_safe_filename(name: str, context: str = "filename") -> str:
    cleaned = (name or "").strip()
    if (
        not cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or cleaned in (".", "..")
        or not SAFE_FILENAME_RE.fullmatch(cleaned)
    ):
        raise ValueError(f"Unsafe {context} rejected: {name!r}")
    return cleaned


def load_and_validate_catalog(catalog_path: Path) -> dict[str, Any]:
    """Load bios-catalog.json with strict regular-file, bounded-size, and schema checks."""
    st = os.stat(catalog_path)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("Catalog path must be a regular file")
    with catalog_path.open("rb") as fh:
        raw = fh.read(MAX_CATALOG_BYTES + 1)
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError(f"Catalog file exceeds {MAX_CATALOG_BYTES} bytes")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("schemaVersion") != 1:
        raise ValueError("Unsupported catalog schemaVersion")
    devices = data.get("devices")
    if not isinstance(devices, dict):
        raise ValueError("Catalog missing devices map")

    for sid, entry in devices.items():
        if not SYSTEM_ID_RE.fullmatch(sid):
            raise ValueError(f"Invalid systemId key: {sid}")
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid device entry for {sid}")
        latest = entry.get("latest")
        if not isinstance(latest, dict):
            raise ValueError(f"Device {sid} missing latest BIOS object")
        _validate_safe_filename(latest.get("fileName", ""), f"catalog fileName for {sid}")
        vendor_key = (entry.get("vendor") or "dell").strip().lower()
        vendor_hosts = VENDOR_DOWNLOAD_HOSTS.get(vendor_key, set())
        url = latest.get("downloadUrl", "")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in vendor_hosts:
            raise ValueError(f"Device {sid} has untrusted downloadUrl for vendor '{vendor_key}': {url}")
        sha = latest.get("sha256", "")
        if not SHA256_RE.fullmatch(sha):
            raise ValueError(f"Device {sid} has invalid sha256: {sha}")
        size = int(latest.get("sizeBytes", 0))
        if size <= 0 or size > MAX_BIOS_BYTES:
            raise ValueError(f"Device {sid} has out-of-range sizeBytes: {size}")
    return data


def match_device(hw: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any]:
    """Strictly match detected hardware against bios-catalog.json (fail-closed)."""
    actual_vendor = (hw.get("sysVendor") or "").strip().lower()
    sid = (hw.get("systemId") or "").strip().upper()
    devices = catalog.get("devices") or {}

    if not SYSTEM_ID_RE.fullmatch(sid) or sid not in devices:
        return {
            "matched": False,
            "reason": "unknown_system_id",
            "message": f"Device '{hw.get('productName') or 'Unknown'}' (ID '{sid or 'Unknown'}', vendor '{hw.get('sysVendor') or 'Unknown'}') is not in the non-LVFS BIOS catalog.",
            "device": None,
            "updateAvailable": False,
            "versionComparison": 0,
        }

    entry = devices[sid]
    expected_vendors = [v.strip().lower() for v in (entry.get("expectedVendors") or []) if v.strip()]
    if not expected_vendors:
        vendor_key = (entry.get("vendor") or "dell").strip().lower()
        expected_vendors = [vendor_key]
    vendor_ok = any(
        actual_vendor == ev or (len(ev) >= 4 and ev in actual_vendor)
        for ev in expected_vendors
    )
    if not vendor_ok:
        return {
            "matched": False,
            "reason": "vendor_mismatch",
            "message": f"Detected vendor '{hw.get('sysVendor') or 'Unknown'}' does not match expected {entry.get('expectedVendors') or [entry.get('vendor', 'unknown')]} for device ID {sid}.",
            "device": None,
            "updateAvailable": False,
            "versionComparison": 0,
        }

    expected_names = [n.strip().lower() for n in (entry.get("expectedProductNames") or []) if n.strip()]
    actual_name = (hw.get("productName") or "").strip().lower()
    if expected_names and actual_name not in expected_names:
        return {
            "matched": False,
            "reason": "product_name_mismatch",
            "message": f"Product name '{hw.get('productName')}' does not match expected {entry.get('expectedProductNames')} for device ID {sid}.",
            "device": None,
            "updateAvailable": False,
            "versionComparison": 0,
        }

    expected_arch = (entry.get("arch") or "").strip()
    actual_arch = (hw.get("arch") or "").strip()
    if expected_arch and actual_arch != expected_arch:
        return {
            "matched": False,
            "reason": "arch_mismatch",
            "message": f"Architecture '{actual_arch}' does not match catalog architecture '{expected_arch}' for device ID {sid}.",
            "device": None,
            "updateAvailable": False,
            "versionComparison": 0,
        }

    latest_ver = entry["latest"]["version"]
    current_ver = hw.get("biosVersion") or ""
    cmp = compare_versions(current_ver, latest_ver) if current_ver else -1

    return {
        "matched": True,
        "reason": "matched",
        "message": f"Verified match: {entry['marketingName']} (ID {sid}).",
        "device": entry,
        "updateAvailable": cmp < 0,
        "versionComparison": cmp,
    }


def evaluate_constraints(hw: dict[str, Any], match: dict[str, Any]) -> dict[str, Any]:
    """Evaluate all safety constraints (60% battery, AC plugged in, UEFI, ESP, exact match).

    Hard security floors prevent a malformed or untrusted catalog from disabling AC
    power enforcement or lowering the minimum battery threshold below 60%.
    """
    device = match.get("device") or {}
    cfg = device.get("constraints") or {}
    min_battery = max(60, int(cfg.get("minBatteryPercent", 60)))
    require_ac = True
    min_esp_mib = max(64, int(cfg.get("minEspFreeMiB", 160)))

    power = hw.get("power") or {}
    esp = hw.get("esp") or {}
    ac_online = bool(power.get("acOnline"))
    bat_present = bool(power.get("batteryPresent"))
    bat_pct = power.get("batteryPercent")

    checks: list[dict[str, Any]] = []

    checks.append(
        {
            "id": "device_match",
            "ok": bool(match.get("matched")),
            "blocking": True,
            "label": "Exact hardware match",
            "detail": match.get("message") or "",
        }
    )

    checks.append(
        {
            "id": "uefi_mode",
            "ok": bool(hw.get("uefiBooted")),
            "blocking": True,
            "label": "UEFI boot mode",
            "detail": "UEFI firmware interface active" if hw.get("uefiBooted") else "System is not booted in UEFI mode",
        }
    )

    checks.append(
        {
            "id": "ac_power",
            "ok": (not require_ac) or ac_online,
            "blocking": True,
            "label": "AC power connected",
            "detail": "Plugged in" if ac_online else "Connect AC power adapter before updating BIOS",
        }
    )

    if bat_present:
        bat_ok = bat_pct is not None and bat_pct >= min_battery
        bat_detail = (
            f"{bat_pct}% charged (minimum {min_battery}%)"
            if bat_pct is not None
            else f"Battery level unreadable (minimum {min_battery}%)"
        )
    else:
        bat_ok = True
        bat_detail = "No internal battery detected (AC-only desktop/workstation)"

    checks.append(
        {
            "id": "battery_level",
            "ok": bat_ok,
            "blocking": True,
            "label": f"Battery at least {min_battery}%",
            "detail": bat_detail,
        }
    )

    esp_found = bool(esp.get("found"))
    esp_free = int(esp.get("freeMiB") or 0)
    esp_ok = esp_found and esp_free >= min_esp_mib
    esp_detail = (
        f"{esp.get('mountPoint')} ({esp_free} MiB free, need {min_esp_mib} MiB)"
        if esp_found
        else "No mounted FAT32 EFI System Partition found"
    )
    checks.append(
        {
            "id": "esp_space",
            "ok": esp_ok,
            "blocking": True,
            "label": "EFI System Partition ready",
            "detail": esp_detail,
        }
    )

    all_passed = all(c["ok"] for c in checks if c["blocking"])
    blockers = [c["detail"] for c in checks if c["blocking"] and not c["ok"]]

    return {
        "canStage": all_passed,
        "minBatteryPercent": min_battery,
        "requireAcPower": require_ac,
        "minEspFreeMiB": min_esp_mib,
        "checks": checks,
        "blockers": blockers,
    }


def read_staged_receipt(state_path: Path = STAGED_STATE_PATH) -> dict[str, Any] | None:
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except OSError:
        return None
    except json.JSONDecodeError:
        return None
    return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def download_and_verify_bios(url: str, expected_size: int, expected_sha256: str, dest: Path, timeout: int = 300) -> Path:
    """Download a Dell BIOS package over HTTPS (HTTP/2 curl with retries) and verify size + SHA-256."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"Refusing download from untrusted URL: {url}")
    if expected_size <= 0 or expected_size > MAX_BIOS_BYTES:
        raise ValueError(f"Invalid expected_size: {expected_size}")
    if not SHA256_RE.fullmatch(expected_sha256.lower()):
        raise ValueError("Invalid expected SHA-256")

    tmp_path = dest.with_suffix(dest.suffix + ".part")
    tmp_path.unlink(missing_ok=True)

    curl_bin = shutil.which("curl") or ("/usr/bin/curl" if Path("/usr/bin/curl").is_file() else None)
    if curl_bin:
        cmd = [
            curl_bin,
            "-fsSL",
            "--http2",
            "--proto", "=https",
            "--proto-redir", "=https",
            "--retry", "4",
            "--retry-all-errors",
            "--retry-delay", "2",
            "--connect-timeout", "20",
            "--max-time", str(timeout),
            "--max-filesize", str(expected_size),
            "-A", USER_AGENT,
            "-H", "Accept: */*",
            "--write-out", "%{url_effective}",
            "-o", str(tmp_path),
            url,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            tmp_path.unlink(missing_ok=True)
            err = (res.stderr or res.stdout or f"curl exited with code {res.returncode}").strip()
            raise RuntimeError(f"Download failed: {err}")
        final_url = (res.stdout or url).strip()
        final_parsed = urllib.parse.urlparse(final_url)
        if final_parsed.scheme != "https" or final_parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
            tmp_path.unlink(missing_ok=True)
            raise ValueError(f"Redirected to untrusted host: {final_url}")
    else:
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": "*/*",
                        "Connection": "close",
                    },
                )
                written = 0
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    final_parsed = urllib.parse.urlparse(resp.geturl())
                    if final_parsed.scheme != "https" or final_parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
                        raise ValueError(f"Redirected to untrusted host: {resp.geturl()}")
                    with tmp_path.open("wb") as fh:
                        while True:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > expected_size:
                                raise ValueError(
                                    f"Downloaded bytes ({written}) exceeded expected size ({expected_size})"
                                )
                            fh.write(chunk)
                        fh.flush()
                        os.fsync(fh.fileno())
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                tmp_path.unlink(missing_ok=True)
                if attempt < 3:
                    time.sleep(2 * (attempt + 1))
        if last_err is not None:
            raise last_err

    if not tmp_path.is_file():
        raise RuntimeError("Download produced no output file")

    actual_size = tmp_path.stat().st_size
    if actual_size != expected_size:
        tmp_path.unlink(missing_ok=True)
        raise ValueError(f"Size mismatch: downloaded {actual_size}, expected {expected_size}")

    actual_sha = sha256_file(tmp_path).lower()
    if actual_sha != expected_sha256.lower():
        tmp_path.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 mismatch: got {actual_sha}, expected {expected_sha256}")

    os.replace(tmp_path, dest)
    return dest


def extract_embedded_7z(exe_path: Path, out_dir: Path) -> list[Path]:
    """Locate and extract an embedded 7-Zip archive inside an Insyde H2OFFT .exe."""
    raw = exe_path.read_bytes()
    magic = b"7z\xbc\xaf\x27\x1c"
    idx = raw.find(magic)
    if idx == -1:
        raise ValueError("No embedded 7z archive signature found in Dell Insyde package")

    archive_path = out_dir / "payload.7z"
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path.write_bytes(raw[idx:])

    extract_dir = out_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    if shutil.which("bsdtar"):
        subprocess.run(
            ["bsdtar", "--no-same-owner", "--no-same-permissions", "-xf", str(archive_path), "-C", str(extract_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
    elif shutil.which("7z"):
        subprocess.run(
            ["7z", "x", "-y", f"-o{extract_dir}", str(archive_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        raise RuntimeError("Neither bsdtar nor 7z is installed to unpack embedded 7z BIOS archive")

    resolved_root = extract_dir.resolve()
    files: list[Path] = []
    for p in sorted(extract_dir.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"Refusing symlink inside BIOS archive: {p.name}")
        if p.is_file():
            if not p.resolve().is_relative_to(resolved_root):
                raise ValueError(f"Extracted file escaped sandbox: {p}")
            files.append(p)
    return files


def verify_fmp_capsule(cap_path: Path) -> dict[str, Any]:
    """Validate a UEFI FMP Capsule header (e.g. DX16263 Full.cap)."""
    data = cap_path.read_bytes()
    if len(data) < 64:
        raise ValueError("Capsule file too small")
    cguid = uuid.UUID(bytes_le=data[:16])
    hdrsz, flags, imgsz = struct.unpack_from("<III", data, 16)
    if cguid != EFI_FMP_CAPSULE_GUID:
        raise ValueError(f"Unexpected capsule GUID: {cguid} (expected {EFI_FMP_CAPSULE_GUID})")
    if imgsz != len(data):
        raise ValueError(f"Capsule ImageSize mismatch: header={imgsz}, file={len(data)}")
    if hdrsz < 28 or hdrsz >= len(data) - 8:
        raise ValueError(f"Invalid capsule HeaderSize: {hdrsz}")
    fmp_ver, drv_cnt, payload_cnt = struct.unpack_from("<IHH", data, hdrsz)
    if payload_cnt < 1:
        raise ValueError("FMP capsule contains zero payload items")
    return {
        "capsuleGuid": str(cguid),
        "headerSize": hdrsz,
        "flags": flags,
        "imageSize": imgsz,
        "fmpVersion": fmp_ver,
        "embeddedDriverCount": drv_cnt,
        "payloadItemCount": payload_cnt,
    }


def parse_insyde_multifd_rules(platform_ini_path: Path) -> list[dict[str, Any]]:
    """Parse [MULTI_FD] CPUID rules from Insyde platform.ini."""
    text = platform_ini_path.read_text(encoding="utf-8", errors="replace")
    rules: list[dict[str, Any]] = []
    in_section = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = line.upper() == "[MULTI_FD]"
            continue
        if not in_section or "=" not in line:
            continue
        key, val = [p.strip() for p in line.split("=", 1)]
        if not re.match(r"^FD#\d+$", key, re.I):
            continue
        parts = [p.strip() for p in val.split(",")]
        if len(parts) >= 4 and parts[0].upper() == "CPUID":
            rules.append(
                {
                    "id": key,
                    "type": "CPUID",
                    "mask": int(parts[1], 16),
                    "value": int(parts[2], 16),
                    "fileName": parts[3],
                }
            )
    return rules


def select_multifd_image(extracted_dir: Path, cpuid_hex: str) -> tuple[Path, dict[str, Any]]:
    """Select the exact Insyde .fd file matching live CPUID (fail closed if unmatched)."""
    ini_path = extracted_dir / "platform.ini"
    if not ini_path.is_file():
        raise ValueError("platform.ini missing from Insyde multi-FD package")
    rules = parse_insyde_multifd_rules(ini_path)
    if not rules:
        raise ValueError("No [MULTI_FD] CPUID rules found in platform.ini")
    if not cpuid_hex:
        raise ValueError("Live CPUID unavailable; refusing to guess between multiple .fd images")
    live_cpuid = int(cpuid_hex, 16)

    matched_rule = None
    for rule in rules:
        if (live_cpuid & rule["mask"]) == rule["value"]:
            matched_rule = rule
            break

    if matched_rule is None:
        expected = ", ".join(f"{r['fileName']} (0x{r['value']:08X})" for r in rules)
        raise ValueError(
            f"Live CPUID 0x{live_cpuid:08X} does not match any [MULTI_FD] rule in platform.ini: {expected}"
        )

    safe_fd_name = _validate_safe_filename(matched_rule["fileName"], "MULTI_FD fileName")
    fd_path = extracted_dir / safe_fd_name
    if fd_path.is_symlink() or not fd_path.is_file():
        raise ValueError(f"Matched FD file missing or unsafe in archive: {safe_fd_name}")
    if not fd_path.resolve().is_relative_to(extracted_dir.resolve()):
        raise ValueError(f"Matched FD path escaped extraction directory: {safe_fd_name}")

    # Structural verification of Insyde SecureFlash .fd (PE32+ + $_IFLASH_BIOSIMG + Authenticode cert)
    raw = fd_path.read_bytes()
    if raw[:2] != b"MZ":
        raise ValueError(f"Selected FD {fd_path.name} is not a PE/COFF Insyde image")
    pe_off = struct.unpack_from("<I", raw, 0x3C)[0]
    if raw[pe_off : pe_off + 4] != b"PE\0\0":
        raise ValueError(f"Selected FD {fd_path.name} has invalid PE signature")
    if b"$_IFLASH_BIOSIMG" not in raw:
        raise ValueError(f"Selected FD {fd_path.name} missing $_IFLASH_BIOSIMG payload marker")
    opt_off = pe_off + 24
    magic = struct.unpack_from("<H", raw, opt_off)[0]
    dd_off = opt_off + (112 if magic == 0x20B else 96)
    _, cert_sz = struct.unpack_from("<II", raw, dd_off + 4 * 8)
    if cert_sz <= 0:
        raise ValueError(f"Selected FD {fd_path.name} has no Authenticode signature")

    return fd_path, {
        "matchedRule": matched_rule,
        "liveCpuid": f"0x{live_cpuid:08X}",
        "fdFileName": fd_path.name,
        "fdSizeBytes": len(raw),
        "authenticodeBytes": cert_sz,
    }


def wrap_uefi_capsule_header(payload_path: Path, out_capsule_path: Path, esrt_guid: str) -> Path:
    """Prepend a 4096-byte UEFI EFI_CAPSULE_HEADER matching fwupd add_capsule_header.py."""
    guid = uuid.UUID(esrt_guid)
    bin_data = payload_path.read_bytes()
    hdrsz = 4096
    flags = (
        CAPSULE_FLAGS_PERSIST_ACROSS_RESET
        | CAPSULE_FLAGS_INITIATE_RESET
        | CAPSULE_FLAGS_POPULATE_SYSTEM_TABLE
    )
    imgsz = hdrsz + len(bin_data)
    hdr = ctypes.create_string_buffer(hdrsz)
    struct.pack_into("<16sIII", hdr, 0, guid.bytes_le, hdrsz, flags, imgsz)
    with out_capsule_path.open("wb") as fh:
        fh.write(hdr.raw)
        fh.write(bin_data)
        fh.flush()
        os.fsync(fh.fileno())
    return out_capsule_path


def determine_handoff_strategy(hw: dict[str, Any], device: dict[str, Any]) -> dict[str, Any]:
    """Decide the exact ESP staging & UEFI handoff strategy for the matched device."""
    method = device.get("flashMethod", "")
    cod_supported = bool(hw.get("capsuleOnDiskSupported"))
    esrt_guid = hw.get("esrtSystemFirmwareGuid") or ""
    secure_boot = hw.get("secureBootEnabled")
    esp_mount = (hw.get("esp") or {}).get("mountPoint") or "/boot/efi"

    if method == "uefi-capsule-on-disk":
        if cod_supported:
            return {
                "strategy": "capsule-on-disk",
                "targetPath": str(Path(esp_mount) / CAPSULE_ON_DISK_REL),
                "trigger": "Set OsIndications |= EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED (0x04)",
                "ready": True,
                "reason": "UEFI firmware advertises Capsule-on-Disk support for Full.cap.",
            }
        if esrt_guid and shutil.which("fwupdtool"):
            return {
                "strategy": "fwupd-install-blob",
                "targetPath": f"{esp_mount}/EFI/*/fw/ (managed by fwupd uefi_capsule)",
                "trigger": f"fwupdtool install-blob Full.cap (ESRT {esrt_guid})",
                "ready": True,
                "reason": "Firmware does not advertise Capsule-on-Disk; falling back to fwupd UEFI capsule staging.",
            }
        return {
            "strategy": "unsupported-handoff",
            "targetPath": "",
            "trigger": "",
            "ready": False,
            "reason": "Firmware advertises neither UEFI Capsule-on-Disk (OsIndications 0x04) nor ESRT System Firmware GUID.",
        }

    if method == "insyde-multifd-efi":
        if cod_supported and esrt_guid:
            return {
                "strategy": "capsule-on-disk-wrapped",
                "targetPath": str(Path(esp_mount) / CAPSULE_ON_DISK_REL),
                "trigger": f"Wrap matched .fd in EFI_CAPSULE_HEADER({esrt_guid}) + set OsIndications |= 0x04",
                "ready": True,
                "reason": "UEFI Capsule-on-Disk + ESRT System Firmware GUID available.",
            }
        if esrt_guid and shutil.which("fwupdtool"):
            return {
                "strategy": "fwupd-wrapped-capsule",
                "targetPath": f"{esp_mount}/EFI/*/fw/ (managed by fwupd uefi_capsule)",
                "trigger": f"Wrap matched .fd in EFI_CAPSULE_HEADER({esrt_guid}) + stage via fwupdtool",
                "ready": True,
                "reason": "ESRT System Firmware GUID available; staging wrapped Insyde capsule via fwupd BootNext.",
            }
        if secure_boot is False and shutil.which("efibootmgr"):
            return {
                "strategy": "efibootmgr-bootnext-efi",
                "targetPath": str(Path(esp_mount) / DIRECT_EFI_DIR_REL / DIRECT_EFI_NAME),
                "trigger": "Copy CPUID-matched signed isFlashApp .fd to ESP + set one-time efibootmgr BootNext",
                "ready": True,
                "reason": "Secure Boot is disabled; staging standalone Insyde isFlashApp EFI executable via BootNext.",
            }
        return {
            "strategy": "requires-esrt-or-disable-secureboot",
            "targetPath": "",
            "trigger": "",
            "ready": False,
            "reason": (
                "No ESRT System Firmware GUID detected and Secure Boot is enabled. "
                "Enable 'UEFI Capsule Firmware Updates' in BIOS Setup (F2) to expose ESRT."
            ),
        }

    if method == "dell-pfs-capsule":
        if not esrt_guid:
            return {
                "strategy": "requires-esrt",
                "targetPath": "",
                "trigger": "",
                "ready": False,
                "reason": "ESRT System Firmware GUID not found. Enable 'UEFI Capsule Firmware Updates' in Dell BIOS Setup (F2).",
            }
        if cod_supported:
            return {
                "strategy": "capsule-on-disk-wrapped",
                "targetPath": str(Path(esp_mount) / CAPSULE_ON_DISK_REL),
                "trigger": f"Wrap Dell PFS .exe in EFI_CAPSULE_HEADER({esrt_guid}) + set OsIndications |= 0x04",
                "ready": True,
                "reason": "UEFI Capsule-on-Disk + ESRT System Firmware GUID available.",
            }
        if shutil.which("fwupdtool"):
            return {
                "strategy": "fwupd-wrapped-capsule",
                "targetPath": f"{esp_mount}/EFI/*/fw/ (managed by fwupd uefi_capsule)",
                "trigger": f"Wrap Dell PFS .exe in EFI_CAPSULE_HEADER({esrt_guid}) + stage via fwupdtool",
                "ready": True,
                "reason": "Staging wrapped Dell PFS capsule via fwupd UEFI capsule BootNext.",
            }
        return {
            "strategy": "requires-fwupdtool",
            "targetPath": "",
            "trigger": "",
            "ready": False,
            "reason": "fwupdtool is required to stage UEFI capsules when Capsule-on-Disk is unavailable.",
        }

    return {
        "strategy": "unknown",
        "targetPath": "",
        "trigger": "",
        "ready": False,
        "reason": f"Unknown flashMethod '{method}' in catalog.",
    }


def _atomic_copy_and_verify(src: Path, dest: Path) -> str:
    """Write src to dest atomically on ESP, fsync, and verify read-back SHA-256."""
    expected_sha = sha256_file(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".staging.tmp")
    with src.open("rb") as rfh, tmp.open("wb") as wfh:
        while True:
            buf = rfh.read(1024 * 1024)
            if not buf:
                break
            wfh.write(buf)
        wfh.flush()
        os.fsync(wfh.fileno())
    os.replace(tmp, dest)
    # fsync parent directory
    dir_fd = os.open(str(dest.parent), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)

    actual_sha = sha256_file(dest)
    if actual_sha != expected_sha:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"ESP read-back SHA-256 verification failed ({actual_sha} != {expected_sha})")
    return actual_sha


def set_os_indications_capsule_bit(efivars_dir: Path = Path("/sys/firmware/efi/efivars")) -> int:
    """Set EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED (0x04) in OsIndications."""
    var_path = efivars_dir / f"OsIndications-{EFI_GLOBAL_VARIABLE_GUID}"
    current_val = 0
    if var_path.exists():
        raw = var_path.read_bytes()
        if len(raw) >= 12:
            current_val = struct.unpack_from("<Q", raw, 4)[0]
        # Clear FS_IMMUTABLE_FL before modifying existing efivar
        fd = os.open(str(var_path), os.O_RDONLY)
        try:
            buf = bytearray(8)
            fcntl.ioctl(fd, FS_IOC_GETFLAGS, buf, True)
            flags = struct.unpack("<Q", buf)[0]
            if flags & FS_IMMUTABLE_FL:
                new_flags = struct.pack("<Q", flags & ~FS_IMMUTABLE_FL)
                fcntl.ioctl(fd, FS_IOC_SETFLAGS, new_flags)
        finally:
            os.close(fd)

    new_val = current_val | EFI_OS_INDICATIONS_FILE_CAPSULE_DELIVERY_SUPPORTED
    payload = struct.pack("<IQ", EFI_VAR_ATTR_NV_BS_RT, new_val)
    with var_path.open("wb") as fh:
        fh.write(payload)
        fh.flush()
    return new_val


def _find_fwupd_uefi_device_id() -> str:
    res = subprocess.run(
        ["fwupdmgr", "get-devices", "--json"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    data = json.loads(res.stdout)
    for dev in data.get("Devices") or []:
        if dev.get("Plugin") in ("uefi_capsule", "uefi") and (
            "system firmware" in (dev.get("Name") or "").lower()
        ):
            dev_id = dev.get("DeviceId")
            if dev_id:
                return str(dev_id)
    raise RuntimeError("Could not locate System Firmware uefi_capsule device in fwupd")


def stage_bios_update(
    catalog_path: Path,
    expected_system_id: str | None = None,
    expected_version: str | None = None,
    expected_sha256: str | None = None,
    dry_run: bool = True,
    reboot: bool = False,
    allow_reinstall: bool = False,
    hw_override: dict[str, Any] | None = None,
    state_path: Path = STAGED_STATE_PATH,
    local_exe_path: Path | None = None,
) -> dict[str, Any]:
    """Full end-to-end validation, download/extraction, ESP staging, and optional reboot.

    When dry_run=True, performs zero writes to ESP/efivars and never reboots.
    """
    catalog = load_and_validate_catalog(catalog_path)
    hw = hw_override if hw_override is not None else detect_hardware()
    match = match_device(hw, catalog)
    constraints = evaluate_constraints(hw, match)

    if not match["matched"]:
        raise RuntimeError(f"Hardware match failed: {match['message']}")

    device = match["device"]
    latest = device["latest"]

    if expected_system_id and device["systemId"] != expected_system_id.upper():
        raise RuntimeError(
            f"System ID mismatch: caller requested {expected_system_id}, live hardware is {device['systemId']}"
        )
    if expected_version and latest["version"] != expected_version:
        raise RuntimeError(
            f"Catalog version mismatch: caller requested {expected_version}, catalog has {latest['version']}"
        )
    if expected_sha256 and latest["sha256"].lower() != expected_sha256.lower():
        raise RuntimeError("Catalog SHA-256 mismatch against requested digest")

    if not allow_reinstall and not match["updateAvailable"]:
        raise RuntimeError(
            f"BIOS is already up to date (installed {hw.get('biosVersion')}, catalog {latest['version']})"
        )

    if not constraints["canStage"]:
        raise RuntimeError("Preflight constraints not met: " + "; ".join(constraints["blockers"]))

    handoff = determine_handoff_strategy(hw, device)
    if not handoff["ready"]:
        raise RuntimeError(f"UEFI handoff not ready: {handoff['reason']}")

    plan = {
        "dryRun": dry_run,
        "systemId": device["systemId"],
        "marketingName": device["marketingName"],
        "currentVersion": hw.get("biosVersion") or "",
        "targetVersion": latest["version"],
        "downloadUrl": latest["downloadUrl"],
        "sha256": latest["sha256"],
        "flashMethod": device["flashMethod"],
        "handoff": handoff,
        "constraints": constraints,
        "rebootRequested": reboot,
    }

    if dry_run:
        return {"ok": True, "staged": False, "plan": plan}

    if os.geteuid() != 0:
        raise PermissionError("Staging BIOS updates to ESP/UEFI requires root privileges (via pkexec)")

    esp_mount = Path(hw["esp"]["mountPoint"])
    with tempfile.TemporaryDirectory(prefix="omarchy-bios-update-") as td:
        tmp = Path(td)
        safe_exe_name = _validate_safe_filename(latest["fileName"], "BIOS fileName")
        exe_file = tmp / safe_exe_name
        if not exe_file.resolve().is_relative_to(tmp.resolve()):
            raise ValueError("Resolved download destination escaped temporary directory")
        if local_exe_path is not None:
            shutil.copy2(local_exe_path, exe_file)
            if exe_file.stat().st_size != latest["sizeBytes"]:
                raise ValueError("Local EXE size mismatch")
            if sha256_file(exe_file) != latest["sha256"]:
                raise ValueError("Local EXE SHA-256 mismatch")
        else:
            download_and_verify_bios(
                latest["downloadUrl"],
                latest["sizeBytes"],
                latest["sha256"],
                exe_file,
            )

        # Extract / validate format-specific payload
        method = device["flashMethod"]
        payload_meta: dict[str, Any] = {}
        if method == "uefi-capsule-on-disk":
            extract_embedded_7z(exe_file, tmp / "unpack")
            cap_candidates = list((tmp / "unpack" / "extracted").rglob("*.cap"))
            if not cap_candidates:
                raise RuntimeError("No .cap UEFI FMP capsule found inside package")
            payload_file = cap_candidates[0]
            payload_meta = verify_fmp_capsule(payload_file)
        elif method == "insyde-multifd-efi":
            extract_embedded_7z(exe_file, tmp / "unpack")
            payload_file, payload_meta = select_multifd_image(
                tmp / "unpack" / "extracted", hw.get("cpuidEax") or ""
            )
        elif method == "dell-pfs-capsule":
            raw_head = exe_file.read_bytes()
            if b"PFS.HDR." not in raw_head:
                raise RuntimeError("Expected Dell PFS.HDR. signature not found in .exe")
            payload_file = exe_file
            payload_meta = {"format": "dell-pfs", "sizeBytes": len(raw_head)}
        else:
            raise RuntimeError(f"Unsupported flashMethod: {method}")

        strategy = handoff["strategy"]
        staged_esp_path = ""
        staged_sha256 = ""
        boot_entry_num = ""

        if strategy == "capsule-on-disk":
            dest = esp_mount / CAPSULE_ON_DISK_REL
            staged_sha256 = _atomic_copy_and_verify(payload_file, dest)
            set_os_indications_capsule_bit()
            staged_esp_path = str(dest)

        elif strategy == "capsule-on-disk-wrapped":
            wrapped = wrap_uefi_capsule_header(
                payload_file, tmp / "wrapped.cap", hw["esrtSystemFirmwareGuid"]
            )
            dest = esp_mount / CAPSULE_ON_DISK_REL
            staged_sha256 = _atomic_copy_and_verify(wrapped, dest)
            set_os_indications_capsule_bit()
            staged_esp_path = str(dest)

        elif strategy in ("fwupd-install-blob", "fwupd-wrapped-capsule"):
            if strategy == "fwupd-wrapped-capsule":
                capsule_input = wrap_uefi_capsule_header(
                    payload_file, tmp / "wrapped.cap", hw["esrtSystemFirmwareGuid"]
                )
            else:
                capsule_input = payload_file
            fwupd_dev_id = _find_fwupd_uefi_device_id()
            cmd = ["fwupdtool", "install-blob", "--no-reboot-check", str(capsule_input), fwupd_dev_id]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode != 0:
                raise RuntimeError(f"fwupdtool install-blob failed: {(res.stderr or res.stdout).strip()}")
            staged_esp_path = handoff["targetPath"]
            staged_sha256 = sha256_file(capsule_input)

        elif strategy == "efibootmgr-bootnext-efi":
            dest = esp_mount / DIRECT_EFI_DIR_REL / DIRECT_EFI_NAME
            staged_sha256 = _atomic_copy_and_verify(payload_file, dest)
            staged_esp_path = str(dest)
            # Determine ESP disk and partition number via lsblk
            esp_src = hw["esp"]["source"]
            pkname = subprocess.check_output(
                ["lsblk", "-no", "PKNAME", esp_src], text=True
            ).strip()
            partnum = subprocess.check_output(
                ["lsblk", "-no", "PARTN", esp_src], text=True
            ).strip()
            if not pkname or not partnum:
                raise RuntimeError(f"Could not determine disk/partition for ESP {esp_src}")

            # Remove any stale BIOS flash entries created by earlier runs
            before_out = subprocess.check_output(["efibootmgr"], text=True)
            for stale in re.findall(r"Boot([0-9A-Fa-f]{4})\*?\s+(?:Omarchy|Dell) BIOS\b", before_out):
                subprocess.run(
                    ["efibootmgr", "--delete-bootnum", "--bootnum", stale],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            loader = f"\\EFI\\OmarchyBiosUpdate\\{DIRECT_EFI_NAME}"
            label = f"{EFI_BOOT_LABEL_PREFIX} {latest['version']}"
            out = subprocess.check_output(
                [
                    "efibootmgr",
                    "--create-only",
                    "--disk",
                    f"/dev/{pkname}",
                    "--part",
                    partnum,
                    "--label",
                    label,
                    "--loader",
                    loader,
                ],
                text=True,
            )
            m = re.search(rf"Boot([0-9A-Fa-f]{{4}})\*?\s+{re.escape(label)}", out)
            if not m:
                raise RuntimeError("Failed to locate newly created efibootmgr Boot entry")
            boot_entry_num = m.group(1).upper()
            subprocess.run(
                ["efibootmgr", "--bootnext", boot_entry_num],
                capture_output=True,
                text=True,
                check=True,
            )
        else:
            raise RuntimeError(f"Unhandled strategy: {strategy}")

        receipt = {
            "stagedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
            "systemId": device["systemId"],
            "marketingName": device["marketingName"],
            "fromVersion": hw.get("biosVersion") or "",
            "targetVersion": latest["version"],
            "strategy": strategy,
            "stagedPath": staged_esp_path,
            "stagedSha256": staged_sha256,
            "bootNext": boot_entry_num,
            "payloadMeta": payload_meta,
        }
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    if reboot:
        subprocess.run(["systemctl", "reboot"], capture_output=True, text=True, check=True)

    return {"ok": True, "staged": True, "receipt": receipt, "plan": plan}


def clear_staged_update(
    esp_mount: Path | None = None,
    state_path: Path = STAGED_STATE_PATH,
) -> dict[str, Any]:
    """Remove staged capsule/EFI files, BootNext entry, and receipt (requires root)."""
    if os.geteuid() != 0:
        raise PermissionError("Clearing staged BIOS updates requires root privileges")
    removed: list[str] = []
    esp = esp_mount or Path((find_esp_mount().get("mountPoint") or "/boot/efi"))
    for rel in (
        CAPSULE_ON_DISK_REL,
        DIRECT_EFI_DIR_REL / DIRECT_EFI_NAME,
        Path("EFI/DellBiosUpdate/DellBiosFlash.efi"),
    ):
        p = esp / rel
        if p.exists():
            p.unlink()
            removed.append(str(p))
    if shutil.which("efibootmgr"):
        res = subprocess.run(["efibootmgr"], capture_output=True, text=True, check=False)
        if res.returncode == 0:
            for bootnum in re.findall(r"Boot([0-9A-Fa-f]{4})\*?\s+(?:Omarchy|Dell) BIOS\b", res.stdout):
                subprocess.run(
                    ["efibootmgr", "--delete-bootnum", "--bootnum", bootnum],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            subprocess.run(["efibootmgr", "--delete-bootnext"], capture_output=True, text=True, check=False)
    if state_path.exists():
        state_path.unlink()
        removed.append(str(state_path))
    return {"ok": True, "removed": removed}
