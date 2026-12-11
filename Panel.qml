import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.UPower
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "spencerbull.bios-update"
  ipcTarget: "spencerbull.bios-update"

  // Optional deterministic preview state for `omarchy agent look plugin --set previewState=...`
  property string previewState: ""
  property bool previewOpen: false

  property var rawStatus: null
  property bool busy: false
  property string busyKind: ""
  property bool detailsExpanded: false
  property string actionMessage: ""
  property bool actionIsError: false
  property string pendingConfirmAction: ""

  readonly property string pluginDir: {
    var url = Qt.resolvedUrl(".").toString()
    if (url.indexOf("file://") === 0) url = url.slice(7)
    if (url.length > 1 && url.charAt(url.length - 1) === "/") url = url.slice(0, -1)
    return url
  }
  readonly property string checkScript: pluginDir + "/scripts/bios-update-check"
  readonly property string installScript: pluginDir + "/install-system.sh"
  readonly property bool showWhenUpToDate: setting("showWhenUpToDate", true) !== false
  readonly property string remoteCatalogUrl: String(setting("catalogUrl", "") || "").trim()

  readonly property var vm: Model.deriveViewModel(rawStatus, previewState)
  readonly property bool widgetVisible: {
    if (previewState !== "" || previewOpen) return true
    if (vm.statusKind === "update_available" || vm.statusKind === "blocked" || vm.statusKind === "staged") return true
    return showWhenUpToDate
  }

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property color dim: Qt.darker(foreground, 1.45)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function heroMetaText() {
    if (busy) return busyKind === "setup" ? strings.t("meta.installing") : strings.t("meta.staging")
    if (vm.statusKind === "loading") return strings.t("meta.loading")
    if (vm.statusKind === "error") return strings.t("meta.error")
    if (vm.statusKind === "unsupported") return strings.t("meta.unsupported")
    if (vm.statusKind === "up_to_date") return strings.t("meta.upToDate").arg(vm.currentVersion)
    if (vm.statusKind === "staged") return strings.t("meta.staged").arg(vm.staged ? vm.staged.targetVersion : vm.latestVersion)
    if (vm.statusKind === "blocked") return strings.t("meta.blocked")
    return strings.t("meta.updateAvailable")
  }

  function blockerBannerText() {
    if (!vm.acOnline && vm.batteryPresent && vm.batteryPercent < vm.minBatteryPercent) {
      return strings.t("blocker.power").arg(Commons.I18n.formatNumber(vm.minBatteryPercent))
    }
    if (!vm.acOnline) {
      return strings.t("blocker.acOnly")
    }
    if (vm.batteryPresent && vm.batteryPercent < vm.minBatteryPercent) {
      return strings.t("blocker.batteryOnly")
        .arg(Commons.I18n.formatNumber(vm.minBatteryPercent))
        .arg(Commons.I18n.formatNumber(vm.batteryPercent))
    }
    if (vm.nonPowerBlocker !== "") {
      return vm.nonPowerBlocker
    }
    return ""
  }

  function confirmMessageFor(actionId) {
    if (actionId === "stageReboot") {
      return strings.t("confirm.stageReboot").arg(vm.currentVersion).arg(vm.latestVersion)
    }
    if (actionId === "stageOnly") {
      return strings.t("confirm.stageOnly").arg(vm.latestVersion)
    }
    if (actionId === "rebootNow") {
      return strings.t("confirm.rebootNow").arg(vm.staged ? vm.staged.targetVersion : vm.latestVersion)
    }
    if (actionId === "clearStaged") {
      return strings.t("confirm.clearStaged")
    }
    return ""
  }

  function refreshStatus() {
    if (previewState !== "" || statusProc.running) return
    statusProc.command = ["python3", checkScript, "status"]
    statusProc.running = true
  }

  function refreshRemoteAndStatus() {
    if (previewState !== "") return
    actionMessage = ""
    actionIsError = false
    if (!remoteProc.running) {
      if (remoteCatalogUrl !== "") {
        remoteProc.command = ["python3", checkScript, "refresh-catalog", "--url", remoteCatalogUrl]
      } else {
        remoteProc.command = ["python3", checkScript, "refresh-catalog", "--from-git"]
      }
      remoteProc.running = true
      return
    }
    refreshStatus()
  }

  function runInstallHelper() {
    if (previewState !== "" || setupProc.running || stageProc.running) return
    if (!vm.canSelfInstall) return
    busy = true
    busyKind = "setup"
    actionMessage = ""
    actionIsError = false
    setupProc.command = ["pkexec", "/usr/bin/bash", installScript, "--json"]
    setupProc.running = true
  }

  function runPrivilegedStage(flag) {
    if (previewState !== "" || stageProc.running || setupProc.running) return
    if (!vm.matched || !vm.catalogPath || !vm.helperInstalled) return
    busy = true
    busyKind = "stage"
    actionMessage = ""
    actionIsError = false
    stageProc.command = [
      "pkexec",
      "/usr/local/bin/omarchy-bios-stage",
      "--catalog", vm.catalogPath,
      "--system-id", vm.systemId,
      "--expected-version", vm.latestVersion,
      "--expected-sha256", vm.sha256,
      flag
    ]
    stageProc.running = true
  }

  function runRebootNow() {
    if (previewState !== "") return
    Quickshell.execDetached(["systemctl", "reboot"])
  }

  function openReleaseNotes() {
    if (!Model.isSafeDetailsUrl(vm.detailsUrl)) return
    Quickshell.execDetached(["xdg-open", vm.detailsUrl])
  }

  function executeConfirmedAction() {
    var actionId = pendingConfirmAction
    pendingConfirmAction = ""
    if (actionId === "stageReboot") {
      runPrivilegedStage("--stage-and-reboot")
    } else if (actionId === "stageOnly") {
      runPrivilegedStage("--stage")
    } else if (actionId === "clearStaged") {
      runPrivilegedStage("--clear-staged")
    } else if (actionId === "rebootNow") {
      runRebootNow()
    }
  }

  Component.onCompleted: {
    if (previewOpen) open()
    if (previewState === "") refreshStatus()
  }

  onPreviewOpenChanged: {
    if (previewOpen) open()
    else close()
  }

  onOpenedChanged: {
    if (opened) {
      pendingConfirmAction = ""
      if (previewState === "") refreshStatus()
    } else {
      pendingConfirmAction = ""
    }
  }

  // Live power refresh while panel is open (plugging in AC or crossing 60% unlocks button immediately)
  Connections {
    target: UPower
    function onOnBatteryChanged() {
      if (root.opened && root.previewState === "") root.refreshStatus()
    }
  }

  Timer {
    interval: 8000
    running: root.opened && root.previewState === "" && !root.busy
    repeat: true
    onTriggered: root.refreshStatus()
  }

  Process {
    id: statusProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var parsed = JSON.parse(text)
          root.rawStatus = parsed
        } catch (e) {
          root.rawStatus = { ok: false, error: "Invalid status response" }
        }
      }
    }
    onExited: function(exitCode) {
      if (exitCode !== 0 && !root.rawStatus) {
        root.rawStatus = { ok: false, error: "Status helper exited with code " + exitCode }
      }
    }
  }

  Process {
    id: remoteProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        try {
          var parsed = JSON.parse(text)
          if (!parsed.ok) {
            root.actionIsError = true
            root.actionMessage = strings.t("error.prefix").arg(Model.sanitizePlainText(parsed.error || "Catalog refresh failed"))
          }
        } catch (e) {
          root.actionIsError = true
          root.actionMessage = strings.t("error.prefix").arg("Catalog refresh failed")
        }
      }
    }
    onExited: root.refreshStatus()
  }

  Process {
    id: setupProc
    property string lastOutput: ""
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: setupProc.lastOutput = text
    }
    onExited: function(exitCode) {
      root.busy = false
      root.busyKind = ""
      var raw = setupProc.lastOutput
      setupProc.lastOutput = ""
      if (exitCode === 126) {
        root.actionIsError = false
        root.actionMessage = strings.t("helper.canceled")
        return
      }
      try {
        var parsed = JSON.parse(raw)
        if (parsed.ok) {
          root.actionIsError = false
          root.actionMessage = strings.t("helper.installedOk")
        } else {
          root.actionIsError = true
          root.actionMessage = strings.t("error.prefix").arg(Model.sanitizePlainText(parsed.error || "Setup failed"))
        }
      } catch (e) {
        if (exitCode === 0) {
          root.actionIsError = false
          root.actionMessage = strings.t("helper.installedOk")
        } else {
          root.actionIsError = true
          root.actionMessage = strings.t("error.prefix").arg("Setup failed (code " + exitCode + ")")
        }
      }
      root.refreshStatus()
    }
  }

  Process {
    id: stageProc
    property string lastOutput: ""
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: stageProc.lastOutput = text
    }
    onExited: function(exitCode) {
      root.busy = false
      root.busyKind = ""
      var raw = stageProc.lastOutput
      stageProc.lastOutput = ""
      if (exitCode === 126) {
        root.actionIsError = false
        root.actionMessage = strings.t("helper.canceled")
        return
      }
      try {
        var parsed = JSON.parse(raw)
        if (parsed.ok) {
          root.actionIsError = false
          if (parsed.staged) {
            root.actionMessage = strings.t("staged.banner")
              .arg(Model.sanitizePlainText(parsed.receipt ? parsed.receipt.targetVersion : root.vm.latestVersion))
          } else {
            root.actionMessage = ""
          }
        } else {
          root.actionIsError = true
          root.actionMessage = strings.t("error.prefix").arg(Model.sanitizePlainText(parsed.error || "Operation failed"))
        }
      } catch (e) {
        if (exitCode !== 0) {
          root.actionIsError = true
          root.actionMessage = strings.t("error.prefix").arg("Operation failed (code " + exitCode + ")")
        }
      }
      root.refreshStatus()
    }
  }

  visible: widgetVisible
  implicitWidth: widgetVisible ? button.implicitWidth : 0
  implicitHeight: widgetVisible ? button.implicitHeight : 0

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.vm.barIcon
    active: root.vm.barActive || root.vm.barUrgent || root.opened
    useActiveColor: root.vm.barActive || root.vm.barUrgent
    activeColor: root.vm.barUrgent ? root.urgent : root.accent
    foreground: root.vm.statusKind === "up_to_date" || root.vm.statusKind === "unsupported"
      ? Qt.darker(root.barForeground, 1.35)
      : root.barForeground
    tooltipText: Model.buildTooltip(root.vm, strings.t)
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        root.refreshRemoteAndStatus()
      } else {
        root.toggle()
      }
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: root
    owner: root
    bar: root.bar
    open: root.opened
    yielding: root.busy
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    content: PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      implicitHeight: Math.max(column.implicitHeight, confirmDialog.opened ? Style.space(260) : 0)

      onMoveRequested: function(dx, dy) {
        if (confirmDialog.opened && (dx !== 0 || dy !== 0)) {
          confirmDialog.selectedIndex = confirmDialog.selectedIndex === 0 ? 1 : 0
        }
      }
      onActivateRequested: {
        if (confirmDialog.opened) {
          if (confirmDialog.selectedIndex === 0) root.pendingConfirmAction = ""
          else root.executeConfirmedAction()
          return
        }
        if (root.vm.needsHelperInstall) {
          root.runInstallHelper()
        } else if (root.vm.statusKind === "staged") {
          root.pendingConfirmAction = "rebootNow"
        } else if (root.vm.canExecuteUpdate) {
          root.pendingConfirmAction = "stageReboot"
        }
      }
      onCloseRequested: {
        if (confirmDialog.opened) root.pendingConfirmAction = ""
        else root.close()
      }
      onTabRequested: function(direction) {
        if (confirmDialog.opened) {
          confirmDialog.selectedIndex = confirmDialog.selectedIndex === 0 ? 1 : 0
        } else {
          root.switchPanel(direction)
        }
      }

      Flickable {
        id: scroller
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        boundsBehavior: Flickable.StopAtBounds

        WheelScroll { flickable: scroller }

        Column {
          id: column
          width: scroller.width
          spacing: Style.space(12)

          // ---------- 1. Hero ----------
          PanelHero {
            width: parent.width
            title: root.vm.deviceName
            meta: root.heroMetaText()
            foreground: root.foreground
            fontFamily: root.fontFamily

            iconComponent: Component {
              Text {
                textFormat: Text.PlainText
                text: root.vm.barIcon
                color: root.vm.statusKind === "blocked" || root.vm.statusKind === "error"
                  ? root.urgent
                  : (root.vm.barActive ? root.accent : root.foreground)
                font.family: root.fontFamily
                font.pixelSize: Style.font.display
              }
            }

            trailingControl: Component {
              PanelActionButton {
                iconText: Model.GLYPHS.refresh
                tooltipText: strings.t("action.refresh")
                foreground: root.foreground
                fontFamily: root.fontFamily
                bordered: true
                enabled: !root.busy
                onClicked: root.refreshRemoteAndStatus()
              }
            }
          }

          PanelSeparator { width: parent.width }

          // ---------- 1b. One-Click BIOS Flasher Setup (when missing or outdated) ----------
          Column {
            visible: root.vm.needsHelperInstall
            width: parent.width
            spacing: Style.space(8)

            BorderSurface {
              width: parent.width
              implicitHeight: setupMsg.implicitHeight + Style.space(14)
              radius: Style.cornerRadius
              color: Util.alpha(root.accent, 0.12)
              borderSpec: Border.flat(Util.alpha(root.accent, 0.55), Style.normalBorderWidth)

              Text {
                id: setupMsg
                textFormat: Text.PlainText
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(10)
                wrapMode: Text.WordWrap
                text: root.vm.helperStatus === "outdated"
                  ? strings.t("helper.outdated")
                  : strings.t("helper.missing")
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }

            Button {
              width: parent.width
              bordered: true
              selected: true
              enabled: !root.busy
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              verticalPadding: Style.space(8)
              iconText: Model.GLYPHS.shieldCheck
              text: root.vm.helperStatus === "outdated"
                ? strings.t("action.updateHelper")
                : strings.t("action.installHelper")
              onClicked: root.runInstallHelper()
            }
          }

          // ---------- 2. Update Available / Blocked Flow ----------
          Column {
            visible: root.vm.matched && root.vm.updateAvailable && root.vm.statusKind !== "staged"
            width: parent.width
            spacing: Style.space(12)

            // Compact version comparison strip: [ 1.5.2 ]  →  [ 1.6.0 ]
            Row {
              width: parent.width
              spacing: Style.space(8)

              BorderSurface {
                width: Math.floor((parent.width - Style.space(28)) / 2)
                implicitHeight: instBox.implicitHeight + Style.space(14)
                radius: Style.cornerRadius
                color: Util.alpha(root.foreground, 0.04)
                borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

                Column {
                  id: instBox
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  anchors.margins: Style.space(8)
                  spacing: Style.space(2)

                  Text {
                    textFormat: Text.PlainText
                    text: strings.t("label.installed").toUpperCase()
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: true
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: root.vm.currentVersion
                    color: root.foreground
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.title
                    font.bold: true
                  }
                }
              }

              Text {
                textFormat: Text.PlainText
                text: "→"
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.title
                anchors.verticalCenter: parent.verticalCenter
              }

              BorderSurface {
                width: parent.width - Math.floor((parent.width - Style.space(28)) / 2) - Style.space(28)
                implicitHeight: latBox.implicitHeight + Style.space(14)
                radius: Style.cornerRadius
                color: Util.alpha(root.accent, 0.12)
                borderSpec: Border.flat(Util.alpha(root.accent, 0.7), Style.normalBorderWidth)

                Column {
                  id: latBox
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  anchors.margins: Style.space(8)
                  spacing: Style.space(2)

                  Row {
                    width: parent.width
                    spacing: Style.space(4)
                    Text {
                      textFormat: Text.PlainText
                      text: strings.t("label.latest").toUpperCase()
                      color: root.accent
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                    Text {
                      textFormat: Text.PlainText
                      visible: root.vm.criticality === "urgent"
                      text: "· " + strings.t("badge.urgent").toUpperCase()
                      color: root.urgent
                      font.family: root.fontFamily
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: root.vm.latestVersion
                    color: root.accent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.title
                    font.bold: true
                  }
                }
              }
            }

            // Compact AC + 60% Battery status strip
            Column {
              width: parent.width
              spacing: Style.space(6)

              Row {
                width: parent.width
                spacing: Style.space(12)

                // AC power indicator
                Row {
                  spacing: Style.space(5)
                  Text {
                    textFormat: Text.PlainText
                    text: root.vm.acOnline ? Model.GLYPHS.plug : Model.GLYPHS.plugOff
                    color: root.vm.acOnline ? root.accent : root.urgent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.body
                    anchors.verticalCenter: parent.verticalCenter
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: root.vm.acOnline ? strings.t("label.acConnected") : strings.t("label.acUnplugged")
                    color: root.vm.acOnline ? root.foreground : root.urgent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: !root.vm.acOnline
                    anchors.verticalCenter: parent.verticalCenter
                  }
                }

                // Battery >= 60% indicator
                Row {
                  visible: root.vm.batteryPresent
                  spacing: Style.space(5)
                  Text {
                    textFormat: Text.PlainText
                    text: Model.GLYPHS.battery
                    color: root.vm.batteryPercent >= root.vm.minBatteryPercent ? root.accent : root.urgent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.body
                    anchors.verticalCenter: parent.verticalCenter
                  }
                  Text {
                    textFormat: Text.PlainText
                    text: (root.vm.batteryPercent >= root.vm.minBatteryPercent
                      ? strings.t("label.batteryOk")
                      : strings.t("label.batteryLow"))
                      .arg(Commons.I18n.formatNumber(root.vm.batteryPercent))
                      .arg(Commons.I18n.formatNumber(root.vm.minBatteryPercent))
                    color: root.vm.batteryPercent >= root.vm.minBatteryPercent ? root.foreground : root.urgent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: root.vm.batteryPercent < root.vm.minBatteryPercent
                    anchors.verticalCenter: parent.verticalCenter
                  }
                }
              }

              // Battery progress bar with 60% minimum threshold tick
              Item {
                visible: root.vm.batteryPresent
                width: parent.width
                implicitHeight: Style.space(10)

                Rectangle {
                  id: batTrack
                  anchors.left: parent.left
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  height: Style.space(6)
                  radius: height / 2
                  color: Util.alpha(root.foreground, 0.12)
                }

                Rectangle {
                  anchors.left: batTrack.left
                  anchors.verticalCenter: batTrack.verticalCenter
                  height: batTrack.height
                  radius: batTrack.radius
                  width: Math.max(batTrack.height, batTrack.width * (root.vm.batteryPercent / 100.0))
                  color: root.vm.batteryPercent >= root.vm.minBatteryPercent ? root.accent : root.urgent
                  Behavior on width { NumberAnimation { duration: Style.duration(220); easing.type: Easing.OutCubic } }
                }

                Rectangle {
                  width: Math.max(2, Style.space(2))
                  height: batTrack.height + Style.space(4)
                  radius: 1
                  x: Math.round(batTrack.width * (root.vm.minBatteryPercent / 100.0)) - width / 2
                  anchors.verticalCenter: batTrack.verticalCenter
                  color: root.foreground
                }
              }
            }

            // Single plain-English blocker callout ONLY when blocked by power/firmware constraints
            BorderSurface {
              visible: !root.vm.needsHelperInstall && !root.vm.canExecuteUpdate && root.blockerBannerText() !== ""
              width: parent.width
              implicitHeight: blockerText.implicitHeight + Style.space(14)
              radius: Style.cornerRadius
              color: Util.alpha(root.urgent, 0.12)
              borderSpec: Border.flat(Util.alpha(root.urgent, 0.55), Style.normalBorderWidth)

              Text {
                id: blockerText
                textFormat: Text.PlainText
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(10)
                wrapMode: Text.WordWrap
                text: root.blockerBannerText()
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }

            // Primary Update & Reboot button (enabled once helper is installed and constraints pass)
            Button {
              visible: !root.vm.needsHelperInstall
              width: parent.width
              bordered: true
              selected: root.vm.canExecuteUpdate
              enabled: root.vm.canExecuteUpdate && !root.busy
              opacity: enabled ? 1.0 : 0.45
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              verticalPadding: Style.space(8)
              iconText: Model.GLYPHS.restart
              text: strings.t("action.updateReboot").arg(root.vm.latestVersion)
              onClicked: root.pendingConfirmAction = "stageReboot"
            }

            // Compact secondary actions row
            Row {
              width: parent.width
              spacing: Style.space(8)

              Button {
                visible: root.vm.canExecuteUpdate
                width: root.vm.detailsUrl !== ""
                  ? Math.floor((parent.width - Style.space(8)) / 2)
                  : parent.width
                bordered: true
                enabled: !root.busy
                foreground: root.dim
                accent: root.accent
                fontFamily: root.fontFamily
                fontSize: Style.font.caption
                iconText: Model.GLYPHS.download
                text: strings.t("action.stageOnly")
                onClicked: root.pendingConfirmAction = "stageOnly"
              }

              Button {
                visible: root.vm.detailsUrl !== ""
                width: root.vm.canExecuteUpdate
                  ? parent.width - Math.floor((parent.width - Style.space(8)) / 2) - Style.space(8)
                  : parent.width
                bordered: true
                enabled: !root.busy
                foreground: root.dim
                accent: root.accent
                fontFamily: root.fontFamily
                fontSize: Style.font.caption
                iconText: Model.GLYPHS.openExternal
                text: strings.t("action.releaseNotes")
                onClicked: root.openReleaseNotes()
              }
            }
          }

          // ---------- 3. Staged & Ready to Reboot ----------
          Column {
            visible: root.vm.statusKind === "staged" && root.vm.staged !== null
            width: parent.width
            spacing: Style.space(10)

            BorderSurface {
              width: parent.width
              implicitHeight: stagedMsg.implicitHeight + Style.space(14)
              radius: Style.cornerRadius
              color: Util.alpha(root.accent, 0.14)
              borderSpec: Border.flat(Util.alpha(root.accent, 0.65), Style.normalBorderWidth)

              Text {
                id: stagedMsg
                textFormat: Text.PlainText
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(10)
                wrapMode: Text.WordWrap
                text: root.vm.staged
                  ? strings.t("staged.banner").arg(root.vm.staged.targetVersion)
                  : ""
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }
            }

            Button {
              width: parent.width
              bordered: true
              selected: true
              enabled: !root.busy
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              verticalPadding: Style.space(8)
              iconText: Model.GLYPHS.restart
              text: strings.t("action.rebootNow").arg(root.vm.staged ? root.vm.staged.targetVersion : root.vm.latestVersion)
              onClicked: root.pendingConfirmAction = "rebootNow"
            }

            Button {
              width: parent.width
              bordered: true
              enabled: !root.busy
              foreground: root.urgent
              accent: root.urgent
              fontFamily: root.fontFamily
              fontSize: Style.font.caption
              iconText: Model.GLYPHS.closeOutline
              text: strings.t("action.clearStaged")
              onClicked: root.pendingConfirmAction = "clearStaged"
            }
          }

          // ---------- 4. Up To Date ----------
          Column {
            visible: root.vm.statusKind === "up_to_date"
            width: parent.width
            spacing: Style.space(6)

            Row {
              width: parent.width
              spacing: Style.space(8)
              Text {
                textFormat: Text.PlainText
                text: Model.GLYPHS.check
                color: root.accent
                font.family: root.fontFamily
                font.pixelSize: Style.font.heading
                anchors.verticalCenter: parent.verticalCenter
              }
              Text {
                textFormat: Text.PlainText
                width: parent.width - Style.space(26)
                wrapMode: Text.WordWrap
                text: strings.t("upToDate.body").arg(root.vm.currentVersion)
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                anchors.verticalCenter: parent.verticalCenter
              }
            }
          }

          // ---------- 5. Unsupported Device ----------
          Column {
            visible: root.vm.statusKind === "unsupported"
            width: parent.width
            spacing: Style.space(6)

            Text {
              textFormat: Text.PlainText
              width: parent.width
              wrapMode: Text.WordWrap
              text: strings.t("unsupported.body")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: root.vm.productName + " · SKU " + (root.vm.systemId || "—") + " · BIOS " + root.vm.currentVersion
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }

          // ---------- Feedback / Error line ----------
          Text {
            visible: root.actionMessage !== "" || root.vm.errorText !== ""
            textFormat: Text.PlainText
            width: parent.width
            wrapMode: Text.WordWrap
            text: root.actionMessage !== "" ? root.actionMessage : root.vm.errorText
            color: (root.actionIsError || root.vm.errorText !== "") ? root.urgent : root.accent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }

          // ---------- Compact Footer + Collapsible Technical Details ----------
          Item {
            width: parent.width
            implicitHeight: Math.max(footerLeft.implicitHeight, detailsToggle.implicitHeight)

            Text {
              id: footerLeft
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              text: root.vm.releaseDate !== ""
                ? strings.t("label.released").arg(root.vm.releaseDate).arg(root.vm.sizeLabel)
                : (root.vm.catalogVersion !== "" ? strings.t("label.catalog").arg(root.vm.catalogVersion) : "")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Text {
              id: detailsToggle
              textFormat: Text.PlainText
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              text: root.detailsExpanded
                ? (strings.t("label.hideDetails") + " ▾")
                : (strings.t("label.details") + " ▸")
              color: detailsMouse.containsMouse ? root.accent : root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true

              MouseArea {
                id: detailsMouse
                anchors.fill: parent
                anchors.margins: -Style.space(4)
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.detailsExpanded = !root.detailsExpanded
              }
            }
          }

          // Collapsible Technical Details Drawer (hidden by default so panel stays clean & compact)
          Column {
            visible: root.detailsExpanded
            width: parent.width
            spacing: Style.space(5)

            PanelSeparator { width: parent.width }

            Text {
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: strings.t("label.systemId") + ": " + (root.vm.systemId || "—") + "  ·  " + strings.t("label.catalog").arg(root.vm.catalogVersion || "—")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              visible: root.vm.fileName !== ""
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: strings.t("label.package") + ": " + root.vm.fileName
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              visible: root.vm.sha256Short !== "—"
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: strings.t("label.sha256") + ": " + root.vm.sha256Short
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              visible: root.vm.handoffStrategy !== ""
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideMiddle
              text: strings.t("label.method") + ": " + root.vm.handoffStrategy + (root.vm.handoffTarget !== "" ? " (" + root.vm.handoffTarget + ")" : "")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            Repeater {
              model: root.vm.checks

              Row {
                required property var modelData
                width: parent.width
                spacing: Style.space(6)

                Text {
                  textFormat: Text.PlainText
                  text: modelData.ok ? Model.GLYPHS.checkOutline : Model.GLYPHS.closeOutline
                  color: modelData.ok ? root.accent : root.urgent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
                Text {
                  textFormat: Text.PlainText
                  width: parent.width - Style.space(20)
                  elide: Text.ElideRight
                  text: modelData.label + " — " + modelData.detail
                  color: modelData.ok ? root.dim : root.urgent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
              }
            }
          }
        }
      }

      ConfirmDialog {
        id: confirmDialog
        anchors.fill: parent
        opened: root.pendingConfirmAction !== ""
        message: root.confirmMessageFor(root.pendingConfirmAction)
        cancelText: strings.t("confirm.cancel")
        confirmText: {
          if (root.pendingConfirmAction === "stageReboot") return strings.t("confirm.update")
          if (root.pendingConfirmAction === "stageOnly") return strings.t("confirm.stage")
          if (root.pendingConfirmAction === "rebootNow") return strings.t("confirm.reboot")
          return strings.t("confirm.remove")
        }
        background: Commons.Color.popups.background
        foreground: root.foreground
        selectedText: root.accent
        fontFamily: root.fontFamily
        onCanceled: root.pendingConfirmAction = ""
        onConfirmed: root.executeConfirmedAction()
      }
    }
  }
}
