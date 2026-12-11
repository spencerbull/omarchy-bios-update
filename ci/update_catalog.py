#!/usr/bin/env python3
"""Sync config/bios-catalog.json from official vendor firmware catalogs.

Currently implements the Dell CatalogIndexPC provider and is structured for
additional OEM providers (Lenovo, HP, Framework, ASUS, etc.) in `ci/tracked-devices.json`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ALLOWED_HOSTS = {"downloads.dell.com"}
ALLOWED_DETAILS_HOSTS = {"www.dell.com", "dell.com"}
MAX_CAB_BYTES = 16 * 1024 * 1024  # 16 MiB cap for catalog CAB files
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MD5_RE = re.compile(r"^[0-9a-f]{32}$")
SYSTEM_ID_RE = re.compile(r"^[0-9A-F]{4}$")
RELEASE_ID_RE = re.compile(r"^[A-Z0-9]{4,12}$")

CRITICALITY_MAP = {
    "1": "recommended",
    "2": "urgent",
    "3": "optional",
}


def parse_version_tuple(version: str) -> tuple[int, ...]:
    cleaned = version.strip().lstrip("vV")
    parts: list[int] = []
    for token in re.split(r"[.\-_]+", cleaned):
        if not token:
            continue
        m = re.match(r"^(\d+)", token)
        parts.append(int(m.group(1)) if m else 0)
    return tuple(parts) if parts else (0,)


def normalize_version(version: str) -> str:
    cleaned = version.strip()
    if re.fullmatch(r"\d+(?:\.\d+)+", cleaned):
        return ".".join(str(int(p)) for p in cleaned.split("."))
    return cleaned


def parse_release_date(raw_date: str) -> str:
    raw = raw_date.strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


def validate_https_url(url: str, allowed_hosts: set[str]) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"Non-HTTPS URL rejected: {url}")
    if parsed.hostname not in allowed_hosts:
        raise ValueError(f"Untrusted host rejected: {parsed.hostname} ({url})")
    if ".." in parsed.path.split("/"):
        raise ValueError(f"Path traversal in URL rejected: {url}")
    return url


def download_bounded(url: str, dest: Path, max_bytes: int = MAX_CAB_BYTES, timeout: int = 30) -> int:
    validate_https_url(url, ALLOWED_HOSTS)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    written = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        validate_https_url(final_url, ALLOWED_HOSTS)
        cl = resp.headers.get("Content-Length")
        if cl is not None and int(cl) > max_bytes:
            raise ValueError(f"Response exceeds max size ({cl} > {max_bytes}): {url}")
        with dest.open("wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(f"Download exceeded {max_bytes} bytes: {url}")
                fh.write(chunk)
    return written


def head_check_url(url: str, expected_size: int, timeout: int = 20) -> None:
    validate_https_url(url, ALLOWED_HOSTS)
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status} for {url}")
        cl = resp.headers.get("Content-Length")
        if cl is not None and expected_size > 0 and int(cl) != expected_size:
            raise RuntimeError(f"Size mismatch for {url}: HEAD={cl}, catalog={expected_size}")


def extract_cab(cab_path: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if shutil.which("bsdtar"):
        subprocess.run(
            ["bsdtar", "-xf", str(cab_path), "-C", str(out_dir)],
            check=True,
            capture_output=True,
            text=True,
        )
    elif shutil.which("cabextract"):
        subprocess.run(
            ["cabextract", "-q", "-d", str(out_dir), str(cab_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        raise RuntimeError("Neither bsdtar nor cabextract is installed to unpack vendor CAB catalogs")
    return sorted(p for p in out_dir.rglob("*") if p.is_file())


def parse_index_xml(xml_path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    base_location = (root.attrib.get("baseLocation") or "downloads.dell.com").strip()
    if base_location not in ALLOWED_HOSTS:
        raise ValueError(f"Unexpected baseLocation in CatalogIndexPC.xml: {base_location}")

    index_meta = {
        "baseLocation": base_location,
        "catalogVersion": root.attrib.get("version", ""),
        "catalogCreationDateTime": root.attrib.get("creationDateTime", ""),
    }

    by_system_id: dict[str, dict[str, Any]] = {}
    for gm in root.findall(".//{*}GroupManifest"):
        mi = gm.find(".//{*}ManifestInformation")
        if mi is None:
            continue
        rel_path = (mi.attrib.get("path") or "").strip().lstrip("/")
        if not rel_path:
            continue
        for model in gm.findall(".//{*}Model"):
            sid = (model.attrib.get("systemID") or "").strip().upper()
            if not SYSTEM_ID_RE.fullmatch(sid):
                continue
            display = "".join(t.text or "" for t in model.findall(".//{*}Display")).strip()
            by_system_id[sid] = {
                "systemId": sid,
                "catalogDisplayName": display,
                "manifestPath": rel_path,
                "manifestVersion": mi.attrib.get("version", ""),
                "manifestDateTime": mi.attrib.get("creationDateTime", ""),
                "inventoryCollectorType": mi.attrib.get("inventoryCollectorType", ""),
            }
    return index_meta, by_system_id


def parse_model_bios_components(
    xml_path: Path,
    system_id: str,
    base_location: str = "downloads.dell.com",
) -> list[dict[str, Any]]:
    tree = ET.parse(xml_path)
    root = tree.getroot()
    entries: list[dict[str, Any]] = []

    for sc in root.findall(".//{*}SoftwareComponent"):
        cat = sc.find("./{*}Category")
        ct = sc.find("./{*}ComponentType")
        cat_val = (cat.attrib.get("value", "") if cat is not None else "").upper()
        ct_val = (ct.attrib.get("value", "") if ct is not None else "").upper()
        if cat_val != "BI" and ct_val != "BIOS":
            continue

        supported_ids = {
            (m.attrib.get("systemID") or "").strip().upper()
            for m in sc.findall(".//{*}SupportedSystems//{*}Model")
        }
        if supported_ids and system_id not in supported_ids:
            continue

        rel_path = (sc.attrib.get("path") or "").strip().lstrip("/")
        if not rel_path:
            continue
        download_url = validate_https_url(f"https://{base_location}/{rel_path}", ALLOWED_HOSTS)

        hashes: dict[str, str] = {}
        for h in sc.findall(".//{*}Cryptography/{*}Hash"):
            alg = (h.attrib.get("algorithm") or "").strip().upper()
            val = (h.text or "").strip().lower()
            if alg and val:
                hashes[alg] = val
        if not hashes.get("MD5") and sc.attrib.get("hashMD5"):
            hashes["MD5"] = sc.attrib["hashMD5"].strip().lower()

        sha256 = hashes.get("SHA256", "")
        if not SHA256_RE.fullmatch(sha256):
            continue

        md5 = hashes.get("MD5", "")
        if md5 and not MD5_RE.fullmatch(md5):
            md5 = ""

        size_bytes = int(sc.attrib.get("size") or "0")
        if size_bytes <= 0:
            continue

        raw_vendor_ver = (sc.attrib.get("vendorVersion") or "").strip()
        version = normalize_version(raw_vendor_ver)
        dell_version = (sc.attrib.get("dellVersion") or "").strip()
        release_id = (sc.attrib.get("releaseID") or sc.attrib.get("packageID") or "").strip().upper()
        if release_id and not RELEASE_ID_RE.fullmatch(release_id):
            release_id = ""

        crit_el = sc.find("./{*}Criticality")
        crit_code = (crit_el.attrib.get("value", "") if crit_el is not None else "").strip()
        criticality = CRITICALITY_MAP.get(crit_code, "recommended")

        info_el = sc.find("./{*}ImportantInfo")
        details_url = (info_el.attrib.get("URL", "") if info_el is not None else "").strip()
        if details_url:
            try:
                details_url = validate_https_url(details_url, ALLOWED_DETAILS_HOSTS)
            except ValueError:
                details_url = ""

        name = "".join(t.text or "" for t in sc.findall("./{*}Name/{*}Display")).strip()
        release_date_iso = parse_release_date(sc.attrib.get("releaseDate") or "")

        entries.append(
            {
                "version": version,
                "rawVendorVersion": raw_vendor_ver,
                "dellVersion": dell_version,
                "releaseDate": release_date_iso,
                "releaseDateTime": (sc.attrib.get("dateTime") or "").strip(),
                "releaseId": release_id,
                "criticality": criticality,
                "title": name or f"System BIOS {version}",
                "fileName": Path(rel_path).name,
                "downloadUrl": download_url,
                "detailsUrl": details_url,
                "sizeBytes": size_bytes,
                "sha256": sha256,
                "md5": md5,
            }
        )

    entries.sort(
        key=lambda e: (
            parse_version_tuple(e["version"]),
            e["releaseDate"],
            e["releaseDateTime"],
        )
    )
    return entries


def sync_dell_devices(
    dell_cfg: dict[str, Any],
    dell_devices: list[dict[str, Any]],
    defaults: dict[str, Any],
    check_urls: bool,
    local_index_xml: Path | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    index_url = dell_cfg["catalogIndexUrl"]
    expected_vendors = dell_cfg.get("expectedVendors") or ["Dell Inc."]

    with tempfile.TemporaryDirectory(prefix="omarchy-bios-ci-dell-") as td:
        tmp = Path(td)
        if local_index_xml is not None:
            index_xml = local_index_xml
        else:
            index_cab = tmp / "CatalogIndexPC.cab"
            download_bounded(index_url, index_cab)
            extracted = extract_cab(index_cab, tmp / "index")
            xmls = [p for p in extracted if p.suffix.lower() == ".xml"]
            if not xmls:
                raise RuntimeError("No XML found inside CatalogIndexPC.cab")
            index_xml = xmls[0]

        index_meta, index_map = parse_index_xml(index_xml)
        base_location = index_meta["baseLocation"]

        devices_out: dict[str, Any] = {}
        for dev in dell_devices:
            sid = dev["systemId"].strip().upper()
            if not SYSTEM_ID_RE.fullmatch(sid):
                raise ValueError(f"Invalid systemId in tracked-devices.json: {sid}")
            if sid not in index_map:
                raise RuntimeError(f"System ID {sid} ({dev['marketingName']}) not found in Dell CatalogIndexPC.xml")

            manifest = index_map[sid]
            model_cab_url = f"https://{base_location}/{manifest['manifestPath']}"
            model_cab = tmp / f"model_{sid}.cab"
            download_bounded(model_cab_url, model_cab)
            model_files = extract_cab(model_cab, tmp / f"model_{sid}")
            model_xmls = [p for p in model_files if p.suffix.lower() == ".xml"]
            if not model_xmls:
                raise RuntimeError(f"No XML found inside per-model CAB for {sid}")

            bios_entries = parse_model_bios_components(model_xmls[0], sid, base_location)
            if not bios_entries:
                raise RuntimeError(f"No valid BIOS component with SHA-256 found for {sid}")

            latest = bios_entries[-1]
            if check_urls:
                head_check_url(latest["downloadUrl"], latest["sizeBytes"])

            constraints = {
                "minBatteryPercent": int(
                    dev.get("constraints", {}).get(
                        "minBatteryPercent", defaults.get("minBatteryPercent", 60)
                    )
                ),
                "requireAcPower": bool(
                    dev.get("constraints", {}).get(
                        "requireAcPower", defaults.get("requireAcPower", True)
                    )
                ),
                "minEspFreeMiB": int(
                    dev.get("constraints", {}).get(
                        "minEspFreeMiB", defaults.get("minEspFreeMiB", 160)
                    )
                ),
            }

            devices_out[sid] = {
                "vendor": "dell",
                "expectedVendors": expected_vendors,
                "systemId": sid,
                "marketingName": dev["marketingName"],
                "family": dev["family"],
                "catalogDisplayName": manifest["catalogDisplayName"],
                "expectedProductNames": dev["expectedProductNames"],
                "arch": dev["arch"],
                "flashMethod": dev["flashMethod"],
                "lvfsStatus": dev.get("lvfsStatus", "unavailable"),
                "constraints": constraints,
                "notes": dev.get("notes", ""),
                "modelCatalogVersion": manifest["manifestVersion"],
                "latest": {
                    "version": latest["version"],
                    "vendorRelease": latest["dellVersion"],
                    "releaseDate": latest["releaseDate"],
                    "releaseId": latest["releaseId"],
                    "criticality": latest["criticality"],
                    "title": latest["title"],
                    "fileName": latest["fileName"],
                    "downloadUrl": latest["downloadUrl"],
                    "detailsUrl": latest["detailsUrl"],
                    "sizeBytes": latest["sizeBytes"],
                    "sha256": latest["sha256"],
                },
            }

        return index_meta, devices_out


def build_catalog(
    tracked_path: Path,
    check_urls: bool = False,
    local_index_xml: Path | None = None,
) -> dict[str, Any]:
    tracked = json.loads(tracked_path.read_text(encoding="utf-8"))
    vendors_cfg = tracked.get("vendors") or {}
    defaults = tracked.get("defaultConstraints", {})
    all_devices = tracked.get("devices") or []

    dell_devices = [d for d in all_devices if (d.get("vendor") or "dell").lower() == "dell"]
    unknown_vendors = sorted(
        {(d.get("vendor") or "dell").lower() for d in all_devices} - {"dell"}
    )
    if unknown_vendors:
        raise NotImplementedError(f"Catalog CI provider not implemented yet for vendors: {unknown_vendors}")

    dell_meta, dell_out = sync_dell_devices(
        vendors_cfg["dell"], dell_devices, defaults, check_urls, local_index_xml
    )

    return {
        "schemaVersion": 1,
        "catalogVersion": dell_meta["catalogVersion"],
        "catalogCreationDateTime": dell_meta["catalogCreationDateTime"],
        "sources": {
            "dell": {
                "name": "Dell CatalogIndexPC",
                "url": vendors_cfg["dell"]["catalogIndexUrl"],
                "version": dell_meta["catalogVersion"],
                "creationDateTime": dell_meta["catalogCreationDateTime"],
            }
        },
        "devices": dict(sorted(dell_out.items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update config/bios-catalog.json from official vendor catalogs")
    repo_root = Path(__file__).resolve().parent.parent
    parser.add_argument(
        "--tracked",
        type=Path,
        default=repo_root / "ci" / "tracked-devices.json",
        help="Path to tracked-devices.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "config" / "bios-catalog.json",
        help="Output path for bios-catalog.json",
    )
    parser.add_argument(
        "--check-urls",
        action="store_true",
        help="Verify each BIOS download URL with HTTP HEAD and Content-Length check",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Exit with code 2 if generated catalog differs from existing output (do not write)",
    )
    args = parser.parse_args(argv)

    catalog = build_catalog(args.tracked, check_urls=args.check_urls)
    rendered = json.dumps(catalog, indent=2, sort_keys=False) + "\n"

    existing = args.output.read_text(encoding="utf-8") if args.output.exists() else ""
    if args.check_only:
        if existing != rendered:
            print("Catalog is out of date.", file=sys.stderr)
            return 2
        print("Catalog is up to date.")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = args.output.with_suffix(".json.tmp")
    tmp_out.write_text(rendered, encoding="utf-8")
    os.replace(tmp_out, args.output)

    print(f"Wrote {args.output} ({len(catalog['devices'])} devices, catalog {catalog['catalogVersion']})")
    for sid, entry in catalog["devices"].items():
        lat = entry["latest"]
        print(f"  [{entry['vendor']}] {sid}  {entry['marketingName']:44s}  v{lat['version']:8s}  ({lat['releaseDate']})  {lat['fileName']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
