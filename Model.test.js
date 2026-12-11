const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// Load QML `.pragma library` file cleanly in Node.js by stripping the QML pragma line.
const rawJs = fs
  .readFileSync(path.join(__dirname, "Model.js"), "utf8")
  .replace(/^\.pragma library\s*\n/, "");
const sandbox = { module: { exports: {} }, exports: {} };
vm.runInNewContext(rawJs, sandbox);
const Model = sandbox.module.exports;

// Minimal QML String.prototype.arg polyfill for tooltip tests
function makeTranslator(dict) {
  return function t(key) {
    let str = String(dict[key] || key);
    let idx = 1;
    const obj = new String(str);
    obj.arg = function (val) {
      const replaced = String(this).replace("%" + idx, String(val));
      idx += 1;
      const next = new String(replaced);
      next.arg = obj.arg.bind(next);
      return next;
    };
    return obj;
  };
}

const en = JSON.parse(fs.readFileSync(path.join(__dirname, "i18n", "en.json"), "utf8"));

test("sanitizePlainText neutralizes HTML/QML markup and control chars", () => {
  const malicious = '<img src="https://evil.invalid/tracker"><b>Dell</b> &amp;\x07';
  const clean = Model.sanitizePlainText(malicious);
  assert.ok(!clean.includes("<"), "angle brackets must be neutralized");
  assert.ok(!clean.includes(">"), "angle brackets must be neutralized");
  assert.ok(!clean.includes("&"), "ampersand must be neutralized");
  assert.ok(!clean.includes("\x07"), "control chars must be removed");
});

test("buildTooltip neutralizes markup-shaped hardware names and errors", () => {
  const t = makeTranslator(en);
  const vmErr = Model.deriveViewModel({
    ok: false,
    error: '<a href="https://evil.invalid">click</a>'
  });
  const tip = Model.buildTooltip(vmErr, t);
  assert.ok(!tip.includes("<"));
  assert.ok(!tip.includes(">"));

  const payload = Model.buildPreviewPayload("unsupported");
  payload.hardware.productName = '<img src="https://tracker.invalid/p.png">';
  const vmUnsup = Model.deriveViewModel(payload);
  const tip2 = Model.buildTooltip(vmUnsup, t);
  assert.ok(!tip2.includes("<"));
  assert.ok(!tip2.includes(">"));
});

test("isSafeDetailsUrl allows only official vendor HTTPS support URLs", () => {
  assert.equal(
    Model.isSafeDetailsUrl("https://www.dell.com/support/home/us/en/19/Drivers/DriversDetails?driverId=YHC27"),
    true
  );
  assert.equal(
    Model.isSafeDetailsUrl("https://pcsupport.lenovo.com/us/en/downloads/ds123456"),
    true
  );
  assert.equal(Model.isSafeDetailsUrl("http://www.dell.com/support/test"), false);
  assert.equal(Model.isSafeDetailsUrl("https://evil.com/support/test"), false);
  assert.equal(Model.isSafeDetailsUrl("https://www.dell.com@evil.com/support/test"), false);
  assert.equal(Model.isSafeDetailsUrl("https://www.dell.com/support/foo\\bar"), false);
  assert.equal(Model.isSafeDetailsUrl("javascript:alert(1)"), false);
  assert.equal(Model.isSafeDetailsUrl("file:///etc/passwd"), false);
});

test("deriveViewModel produces accurate states across all preview scenarios", () => {
  const ready = Model.deriveViewModel(null, "update_available");
  assert.equal(ready.statusKind, "update_available");
  assert.equal(ready.barActive, true);
  assert.equal(ready.barUrgent, false);
  assert.deepEqual(Array.from(Model.availableActions(ready)), ["stageReboot", "stageOnly", "releaseNotes", "refresh"]);

  const blocked = Model.deriveViewModel(null, "blocked");
  assert.equal(blocked.statusKind, "blocked");
  assert.equal(blocked.barUrgent, true);
  assert.equal(blocked.canExecuteUpdate, false);
  assert.equal(blocked.batteryPercent, 42);
  assert.equal(blocked.acOnline, false);
  assert.deepEqual(Array.from(Model.availableActions(blocked)), ["releaseNotes", "refresh"]);

  const upToDate = Model.deriveViewModel(null, "up_to_date");
  assert.equal(upToDate.statusKind, "up_to_date");
  assert.equal(upToDate.barActive, false);

  const staged = Model.deriveViewModel(null, "staged");
  assert.equal(staged.statusKind, "staged");
  assert.equal(staged.barActive, true);
  assert.deepEqual(Array.from(Model.availableActions(staged)), ["rebootNow", "clearStaged", "releaseNotes", "refresh"]);

  const spark = Model.deriveViewModel(null, "spark");
  assert.equal(spark.statusKind, "update_available");
  assert.equal(spark.systemId, "0D8E");
  assert.equal(spark.latestVersion, "1.3.1");

  // When helper is not yet installed, needsHelperInstall exposes explicit Install BIOS Flasher button
  const needsSetup = Model.deriveViewModel(null, "needs_setup");
  assert.equal(needsSetup.helperStatus, "missing");
  assert.equal(needsSetup.helperInstalled, false);
  assert.equal(needsSetup.canSelfInstall, true);
  assert.equal(needsSetup.needsHelperInstall, true);
  assert.equal(needsSetup.canExecuteUpdate, false);
  assert.deepEqual(
    Array.from(Model.availableActions(needsSetup)),
    ["installHelper", "releaseNotes", "refresh"]
  );
});

test("moveActionCursor clamps cleanly within bounds", () => {
  assert.equal(Model.moveActionCursor(0, -1, 3), 0);
  assert.equal(Model.moveActionCursor(0, 1, 3), 1);
  assert.equal(Model.moveActionCursor(2, 1, 3), 2);
  assert.equal(Model.moveActionCursor(0, 1, 0), 0);
});

test("every strings.t() key in Panel.qml exists in i18n/en.json", () => {
  const qml = fs.readFileSync(path.join(__dirname, "Panel.qml"), "utf8");
  const missing = [];
  for (const m of qml.matchAll(/strings\.t\("([^"]+)"\)/g)) {
    if (!(m[1] in en)) missing.push(m[1]);
  }
  assert.deepEqual(missing, [], "Missing i18n keys: " + missing.join(", "));
  // Guard against newer Omarchy-only QML types/props that break older Omarchy releases
  assert.ok(!qml.includes("WheelScroll"), "Avoid WheelScroll for compatibility with older Omarchy shells");
  assert.ok(!/\byielding\s*:/.test(qml), "Bind KeyboardPanel.yielding dynamically via ('yielding' in panel) for compatibility");
});
