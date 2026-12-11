.pragma library

// Pure JS state model and UI safety helpers for spencerbull.bios-update.
// Importable in QML (`import "Model.js" as Model`) and testable in Node.js.

var GLYPHS = {
  chip: "󰘚",
  update: "󰚰",
  check: "󰗠",
  checkOutline: "󰗡",
  alert: "󰀪",
  closeOutline: "󰅚",
  plug: "󰚥",
  plugOff: "󰚦",
  restart: "󰜉",
  refresh: "󰑐",
  download: "󰇚",
  shieldCheck: "󰕥",
  shieldAlert: "󰻌",
  openExternal: "󰏌",
  battery: "󰁿"
};

var MAX_TEXT_LEN = 180;
var MAX_CHECKS = 10;

// Neutralize HTML/QML rich-text markup before passing any dynamic text into
// shared Omarchy components (tooltips, notifications) whose Text.textFormat
// cannot be forced to PlainText by the plugin.
function sanitizePlainText(input, maxLen) {
  if (input === null || input === undefined) return "";
  var limit = typeof maxLen === "number" && maxLen > 0 ? maxLen : MAX_TEXT_LEN;
  var text = String(input)
    .replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/g, " ")
    .replace(/&/g, "\uFF06")
    .replace(/</g, "\u2039")
    .replace(/>/g, "\u203A")
    .replace(/\s+/g, " ")
    .trim();
  if (text.length > limit) {
    return text.slice(0, Math.max(1, limit - 1)) + "…";
  }
  return text;
}

function isSafeDetailsUrl(url) {
  if (typeof url !== "string") return false;
  var trimmed = url.trim();
  if (trimmed.indexOf("@") !== -1 || trimmed.indexOf("\\") !== -1) return false;
  return /^https:\/\/((www\.)?dell\.com\/support\/|(pc)?support\.lenovo\.com\/|support\.hp\.com\/|(knowledgebase\.)?frame\.work\/|(www\.)?asus\.com\/)[A-Za-z0-9\-._~:/?#[\]!$&'()*+,;=%]+$/.test(trimmed);
}

function formatBytesMiB(bytes) {
  var n = Number(bytes);
  if (!isFinite(n) || n <= 0) return "—";
  var mib = n / (1024 * 1024);
  return mib.toFixed(1) + " MiB";
}

function shortSha256(hex) {
  var s = String(hex || "").trim().toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(s)) return "—";
  return s.slice(0, 12) + "…" + s.slice(-8);
}

function clampPercent(val) {
  var n = Number(val);
  if (!isFinite(n)) return 0;
  return Math.max(0, Math.min(100, Math.round(n)));
}

function deriveViewModel(rawStatus, previewState) {
  var data = previewState ? buildPreviewPayload(previewState) : rawStatus;

  if (!data || typeof data !== "object") {
    return {
      statusKind: "loading",
      barIcon: GLYPHS.chip,
      barActive: false,
      barUrgent: false,
      deviceName: "BIOS Update",
      systemId: "",
      productName: "",
      currentVersion: "—",
      latestVersion: "—",
      releaseDate: "",
      criticality: "",
      fileName: "",
      sizeLabel: "—",
      sha256: "",
      sha256Short: "—",
      detailsUrl: "",
      catalogVersion: "",
      catalogPath: "",
      catalogDeviceCount: 0,
      updateAvailable: false,
      matched: false,
      canStage: false,
      canExecuteUpdate: false,
      needsHelperInstall: false,
      handoffReady: false,
      handoffStrategy: "",
      handoffTarget: "",
      handoffReason: "",
      helperInstalled: false,
      helperStatus: "ready",
      canSelfInstall: false,
      missingTools: "",
      acOnline: false,
      batteryPresent: false,
      batteryPercent: 0,
      minBatteryPercent: 60,
      powerReady: false,
      nonPowerBlocker: "",
      checks: [],
      blockers: [],
      staged: null,
      errorText: ""
    };
  }

  if (data.ok === false) {
    return {
      statusKind: "error",
      barIcon: GLYPHS.alert,
      barActive: false,
      barUrgent: true,
      deviceName: "BIOS Update",
      systemId: "",
      productName: "",
      currentVersion: "—",
      latestVersion: "—",
      releaseDate: "",
      criticality: "",
      fileName: "",
      sizeLabel: "—",
      sha256: "",
      sha256Short: "—",
      detailsUrl: "",
      catalogVersion: "",
      catalogPath: "",
      catalogDeviceCount: 0,
      updateAvailable: false,
      matched: false,
      canStage: false,
      canExecuteUpdate: false,
      needsHelperInstall: false,
      handoffReady: false,
      handoffStrategy: "",
      handoffTarget: "",
      handoffReason: "",
      helperInstalled: false,
      helperStatus: "ready",
      canSelfInstall: false,
      missingTools: "",
      acOnline: false,
      batteryPresent: false,
      batteryPercent: 0,
      minBatteryPercent: 60,
      powerReady: false,
      nonPowerBlocker: "",
      checks: [],
      blockers: [],
      staged: null,
      errorText: sanitizePlainText(data.error || "Unknown error")
    };
  }

  var hw = data.hardware || {};
  var power = hw.power || {};
  var match = data.match || {};
  var device = match.device || null;
  var latest = device && device.latest ? device.latest : {};
  var constraints = data.constraints || {};
  var handoff = data.handoff || {};
  var catalog = data.catalog || {};
  var staged = data.staged && typeof data.staged === "object" ? data.staged : null;
  var setup = data.setup && typeof data.setup === "object" ? data.setup : null;

  var helperInstalled = setup ? !!setup.installed : !!data.helperInstalled;
  var helperStatus = setup && setup.status
    ? sanitizePlainText(setup.status, 24)
    : (helperInstalled ? "ready" : "missing");
  var canSelfInstall = setup ? !!setup.canSelfInstall : !!data.pkexecAvailable;
  var missingTools = setup && Array.isArray(setup.missingTools)
    ? sanitizePlainText(setup.missingTools.join(", "), 120)
    : "";

  var matched = !!match.matched && !!device;
  var updateAvailable = matched && !!match.updateAvailable;
  var canStage = !!constraints.canStage;
  var handoffReady = !!handoff.ready;
  var needsHelperInstall = matched && !helperInstalled && canSelfInstall && (helperStatus === "missing" || helperStatus === "outdated");
  var canExecuteUpdate = matched && updateAvailable && canStage && handoffReady && helperInstalled;

  var statusKind = "unsupported";
  if (staged) {
    statusKind = "staged";
  } else if (!matched) {
    statusKind = "unsupported";
  } else if (!updateAvailable) {
    statusKind = "up_to_date";
  } else if (!canStage || !handoffReady || helperStatus === "missing_deps") {
    statusKind = "blocked";
  } else {
    statusKind = "update_available";
  }

  var barIcon = GLYPHS.chip;
  var barActive = false;
  var barUrgent = false;
  if (statusKind === "staged") {
    barIcon = GLYPHS.restart;
    barActive = true;
  } else if (statusKind === "update_available") {
    barIcon = GLYPHS.update;
    barActive = true;
  } else if (statusKind === "blocked") {
    barIcon = GLYPHS.update;
    barUrgent = true;
  }

  var rawChecks = Array.isArray(constraints.checks) ? constraints.checks : [];
  var checks = [];
  var nonPowerBlocker = "";
  for (var i = 0; i < Math.min(rawChecks.length, MAX_CHECKS); i++) {
    var c = rawChecks[i] || {};
    var checkItem = {
      id: sanitizePlainText(c.id || "", 40),
      ok: !!c.ok,
      blocking: c.blocking !== false,
      label: sanitizePlainText(c.label || "", 80),
      detail: sanitizePlainText(c.detail || "", 140)
    };
    checks.push(checkItem);
    if (!checkItem.ok && checkItem.blocking && checkItem.id !== "ac_power" && checkItem.id !== "battery_level" && nonPowerBlocker === "") {
      nonPowerBlocker = checkItem.detail || checkItem.label;
    }
  }
  if (matched && !handoffReady && handoff.reason && nonPowerBlocker === "") {
    nonPowerBlocker = sanitizePlainText(handoff.reason, 180);
  }
  if (matched && helperStatus === "missing_deps" && missingTools && nonPowerBlocker === "") {
    nonPowerBlocker = "Missing required tool(s): " + missingTools;
  }

  var rawBlockers = Array.isArray(constraints.blockers) ? constraints.blockers : [];
  var blockers = [];
  for (var j = 0; j < Math.min(rawBlockers.length, MAX_CHECKS); j++) {
    blockers.push(sanitizePlainText(rawBlockers[j], 160));
  }
  if (matched && !handoffReady && handoff.reason) {
    blockers.push(sanitizePlainText(handoff.reason, 160));
  }

  var acOnline = !!power.acOnline;
  var batteryPresent = !!power.batteryPresent;
  var batteryPercent = power.batteryPercent !== null && power.batteryPercent !== undefined ? clampPercent(power.batteryPercent) : 0;
  var minBatteryPercent = Number(constraints.minBatteryPercent) || 60;
  var powerReady = acOnline && (!batteryPresent || batteryPercent >= minBatteryPercent);

  var safeDetailsUrl = isSafeDetailsUrl(latest.detailsUrl) ? latest.detailsUrl.trim() : "";

  return {
    statusKind: statusKind,
    barIcon: barIcon,
    barActive: barActive,
    barUrgent: barUrgent,
    deviceName: sanitizePlainText((device && device.marketingName) || hw.productName || "BIOS Update", 80),
    systemId: sanitizePlainText(hw.systemId || "", 12),
    productName: sanitizePlainText(hw.productName || "Unknown", 80),
    currentVersion: sanitizePlainText(hw.biosVersion || "—", 32),
    latestVersion: sanitizePlainText(latest.version || "—", 32),
    releaseDate: sanitizePlainText(latest.releaseDate || "", 24),
    criticality: sanitizePlainText(latest.criticality || "", 24),
    fileName: sanitizePlainText(latest.fileName || "", 80),
    sizeLabel: formatBytesMiB(latest.sizeBytes),
    sha256: String(latest.sha256 || "").trim().toLowerCase(),
    sha256Short: shortSha256(latest.sha256),
    detailsUrl: safeDetailsUrl,
    catalogVersion: sanitizePlainText(catalog.version || "", 32),
    catalogPath: String(catalog.path || ""),
    catalogDeviceCount: Number(catalog.deviceCount) || 0,
    updateAvailable: updateAvailable,
    matched: matched,
    canStage: canStage,
    canExecuteUpdate: canExecuteUpdate,
    needsHelperInstall: needsHelperInstall,
    handoffReady: handoffReady,
    handoffStrategy: sanitizePlainText(handoff.strategy || "", 48),
    handoffTarget: sanitizePlainText(handoff.targetPath || "", 120),
    handoffReason: sanitizePlainText(handoff.reason || "", 180),
    helperInstalled: helperInstalled,
    helperStatus: helperStatus,
    canSelfInstall: canSelfInstall,
    missingTools: missingTools,
    acOnline: acOnline,
    batteryPresent: batteryPresent,
    batteryPercent: batteryPercent,
    minBatteryPercent: minBatteryPercent,
    powerReady: powerReady,
    nonPowerBlocker: nonPowerBlocker,
    checks: checks,
    blockers: blockers,
    staged: staged ? {
      targetVersion: sanitizePlainText(staged.targetVersion || "", 32),
      strategy: sanitizePlainText(staged.strategy || "", 48),
      stagedPath: sanitizePlainText(staged.stagedPath || "", 120),
      stagedAt: sanitizePlainText(staged.stagedAt || "", 40)
    } : null,
    errorText: ""
  };
}

function buildTooltip(vm, t) {
  var raw = "";
  if (vm.statusKind === "loading") {
    raw = t("tooltip.loading");
  } else if (vm.statusKind === "error") {
    raw = t("tooltip.error").arg(vm.errorText);
  } else if (vm.statusKind === "unsupported") {
    raw = t("tooltip.unsupported").arg(vm.productName).arg(vm.systemId || "—");
  } else if (vm.statusKind === "up_to_date") {
    raw = t("tooltip.upToDate").arg(vm.deviceName).arg(vm.currentVersion);
  } else if (vm.statusKind === "staged") {
    raw = t("tooltip.staged").arg(vm.staged ? vm.staged.targetVersion : vm.latestVersion);
  } else if (vm.statusKind === "blocked") {
    raw = t("tooltip.blocked").arg(vm.latestVersion);
  } else {
    raw = t("tooltip.updateAvailable").arg(vm.currentVersion).arg(vm.latestVersion);
  }
  return sanitizePlainText(raw, 200);
}

// Primary interactive actions for keyboard navigation.
function availableActions(vm) {
  var actions = [];
  if (vm.needsHelperInstall) {
    actions.push(vm.helperStatus === "outdated" ? "updateHelper" : "installHelper");
  }
  if (vm.statusKind === "staged") {
    actions.push("rebootNow");
    if (vm.helperInstalled) actions.push("clearStaged");
  } else if (vm.matched && vm.updateAvailable && vm.canExecuteUpdate) {
    actions.push("stageReboot");
    actions.push("stageOnly");
  }
  if (vm.detailsUrl) {
    actions.push("releaseNotes");
  }
  actions.push("refresh");
  return actions;
}

function moveActionCursor(currentIndex, delta, count) {
  if (count <= 0) return 0;
  var next = currentIndex + delta;
  if (next < 0) return 0;
  if (next >= count) return count - 1;
  return next;
}

// Deterministic preview payloads for `omarchy agent look plugin --set previewState=...`
function buildPreviewPayload(kind) {
  var base = {
    ok: true,
    catalog: {
      source: "bundled",
      path: "/config/bios-catalog.json",
      version: "2026.12.09",
      deviceCount: 8
    },
    hardware: {
      sysVendor: "Dell Inc.",
      productName: "XPS 13 DX13260",
      systemId: "0E53",
      biosVersion: "1.5.2",
      biosDate: "06/30/2026",
      arch: "x86_64",
      cpuidEax: "000C06C3",
      uefiBooted: true,
      capsuleOnDiskSupported: true,
      secureBootEnabled: true,
      esrtSystemFirmwareGuid: "96cf79fb-c159-4f0b-b31c-1c5f48016fb0",
      esp: { found: true, mountPoint: "/boot", source: "/dev/nvme0n1p1", freeMiB: 842, totalMiB: 2048 },
      power: { acPresent: true, acOnline: true, batteryPresent: true, batteryPercent: 84, batteryStatus: "Charging" }
    },
    match: {
      matched: true,
      reason: "matched",
      message: "Verified match: Dell XPS 13 (DX13260) (System ID 0E53).",
      updateAvailable: true,
      versionComparison: -1,
      device: {
        systemId: "0E53",
        marketingName: "Dell XPS 13 (DX13260)",
        flashMethod: "insyde-multifd-efi",
        constraints: { minBatteryPercent: 60, requireAcPower: true, minEspFreeMiB: 160 },
        latest: {
          version: "1.6.0",
          dellVersion: "A06",
          releaseDate: "2026-07-28",
          releaseId: "YHC27",
          criticality: "recommended",
          fileName: "Dell_XPS_13_DX13260_1.6.0.exe",
          downloadUrl: "https://downloads.dell.com/FOLDER14788257M/1/Dell_XPS_13_DX13260_1.6.0.exe",
          detailsUrl: "https://www.dell.com/support/home/us/en/19/Drivers/DriversDetails?driverId=YHC27",
          sizeBytes: 59746520,
          sha256: "9c29d5f1def699f15d1c7e6e255c817bd180e34caf7be050522b1aec47793552"
        }
      }
    },
    constraints: {
      canStage: true,
      minBatteryPercent: 60,
      requireAcPower: true,
      minEspFreeMiB: 160,
      checks: [
        { id: "device_match", ok: true, blocking: true, label: "Exact Dell device match", detail: "Dell XPS 13 (DX13260) · SKU 0E53" },
        { id: "uefi_mode", ok: true, blocking: true, label: "UEFI boot mode", detail: "UEFI firmware interface active" },
        { id: "ac_power", ok: true, blocking: true, label: "AC power connected", detail: "Plugged in" },
        { id: "battery_level", ok: true, blocking: true, label: "Battery at least 60%", detail: "84% charged (minimum 60%)" },
        { id: "esp_space", ok: true, blocking: true, label: "EFI System Partition ready", detail: "/boot (842 MiB free, need 160 MiB)" }
      ],
      blockers: []
    },
    handoff: {
      strategy: "capsule-on-disk-wrapped",
      targetPath: "/boot/EFI/UpdateCapsule/CapsuleUpdateFile0001.bin",
      trigger: "Set OsIndications |= 0x04",
      ready: true,
      reason: "UEFI Capsule-on-Disk + ESRT System Firmware GUID available."
    },
    staged: null,
    setup: {
      status: "ready",
      installed: true,
      needsUpdate: false,
      missingFiles: [],
      outdatedFiles: [],
      missingTools: [],
      canSelfInstall: true,
      summary: "BIOS flasher and Polkit policy are installed and verified."
    },
    helperInstalled: true,
    pkexecAvailable: true
  };

  if (kind === "needs_setup") {
    base.helperInstalled = false;
    base.setup = {
      status: "missing",
      installed: false,
      needsUpdate: false,
      missingFiles: ["/usr/local/bin/omarchy-bios-stage"],
      outdatedFiles: [],
      missingTools: [],
      canSelfInstall: true,
      summary: "One-time administrator setup will run automatically when updating."
    };
  } else if (kind === "blocked") {
    base.hardware.power.acOnline = false;
    base.hardware.power.batteryPercent = 42;
    base.constraints.canStage = false;
    base.constraints.checks[2] = { id: "ac_power", ok: false, blocking: true, label: "AC power connected", detail: "Connect AC power adapter before updating BIOS" };
    base.constraints.checks[3] = { id: "battery_level", ok: false, blocking: true, label: "Battery at least 60%", detail: "42% charged (minimum 60%)" };
    base.constraints.blockers = ["Connect AC power adapter before updating BIOS", "42% charged (minimum 60%)"];
  } else if (kind === "up_to_date") {
    base.hardware.biosVersion = "1.6.0";
    base.match.updateAvailable = false;
    base.match.versionComparison = 0;
  } else if (kind === "staged") {
    base.staged = {
      targetVersion: "1.6.0",
      strategy: "capsule-on-disk-wrapped",
      stagedPath: "/boot/EFI/UpdateCapsule/CapsuleUpdateFile0001.bin",
      stagedAt: "2026-12-10T19:20:00Z"
    };
  } else if (kind === "unsupported") {
    base.hardware.productName = "Dell Pro Max 16 Plus MB16250";
    base.hardware.systemId = "0D12";
    base.hardware.biosVersion = "3.3.2";
    base.match = {
      matched: false,
      reason: "unknown_system_id",
      message: "Dell System ID '0D12' (Dell Pro Max 16 Plus MB16250) is not in the non-LVFS BIOS catalog.",
      updateAvailable: false,
      versionComparison: 0,
      device: null
    };
    base.constraints.canStage = false;
    base.constraints.checks[0] = { id: "device_match", ok: false, blocking: true, label: "Exact Dell device match", detail: base.match.message };
    base.constraints.blockers = [base.match.message];
    base.handoff.ready = false;
  } else if (kind === "spark") {
    base.hardware.productName = "XPS 16 DX16263";
    base.hardware.systemId = "0D8E";
    base.hardware.arch = "aarch64";
    base.hardware.biosVersion = "1.2.0";
    base.match.device.systemId = "0D8E";
    base.match.device.marketingName = "Dell XPS 16 Creator Edition (DX16263 · Spark)";
    base.match.device.flashMethod = "uefi-capsule-on-disk";
    base.match.device.latest.version = "1.3.1";
    base.match.device.latest.releaseDate = "2026-11-22";
    base.match.device.latest.criticality = "urgent";
    base.match.device.latest.fileName = "XPS_16_DX16263_1_3_1.exe";
    base.match.device.latest.sizeBytes = 93151544;
    base.match.device.latest.sha256 = "60805168f3ef70f723eefd59d687b8655bee781a456953d128cda26ff7e4e9d9";
    base.constraints.checks[0].detail = "Dell XPS 16 Creator Edition (DX16263 · Spark) · SKU 0D8E";
    base.handoff.strategy = "capsule-on-disk";
  }
  return base;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    GLYPHS: GLYPHS,
    sanitizePlainText: sanitizePlainText,
    isSafeDetailsUrl: isSafeDetailsUrl,
    formatBytesMiB: formatBytesMiB,
    shortSha256: shortSha256,
    clampPercent: clampPercent,
    deriveViewModel: deriveViewModel,
    buildTooltip: buildTooltip,
    availableActions: availableActions,
    moveActionCursor: moveActionCursor,
    buildPreviewPayload: buildPreviewPayload
  };
}
