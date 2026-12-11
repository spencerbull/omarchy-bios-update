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
  moduleName: "spencerbull.dell-bios"
  ipcTarget: "spencerbull.dell-bios"

  // Optional deterministic preview state for `omarchy agent look plugin --set previewState=...`
  // Values: "", "update_available", "blocked", "up_to_date", "staged", "unsupported", "spark"
  property string previewState: ""
  property bool previewOpen: false

  property var rawStatus: null
  property bool busy: false
  property string busyKind: ""
  property string actionMessage: ""
  property bool actionIsError: false
  property int actionCursor: 0
  property bool cursorActive: false
  property string pendingConfirmAction: ""

  readonly property string pluginDir: {
    var url = Qt.resolvedUrl(".").toString()
    if (url.indexOf("file://") === 0) url = url.slice(7)
    if (url.length > 1 && url.charAt(url.length - 1) === "/") url = url.slice(0, -1)
    return url
  }
  readonly property string checkScript: pluginDir + "/scripts/dell-bios-check"
  readonly property string installScript: pluginDir + "/install-system.sh"
  readonly property bool showWhenUpToDate: setting("showWhenUpToDate", true) !== false
  readonly property string remoteCatalogUrl: String(setting("catalogUrl", "") || "").trim()

  readonly property var vm: Model.deriveViewModel(rawStatus, previewState)
  readonly property var actionsList: Model.availableActions(vm)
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
    return strings.t("meta.updateAvailable").arg(vm.currentVersion).arg(vm.latestVersion)
  }

  function confirmMessageFor(actionId) {
    if (actionId === "stageReboot") {
      return strings.t("confirm.stageReboot").arg(vm.latestVersion).arg(vm.deviceName)
    }
    if (actionId === "stageOnly") {
      return strings.t("confirm.stageOnly").arg(vm.latestVersion).arg(vm.deviceName)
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
    if (remoteCatalogUrl !== "" && !remoteProc.running) {
      remoteProc.command = ["python3", checkScript, "refresh-catalog", "--url", remoteCatalogUrl]
      remoteProc.running = true
      return
    }
    refreshStatus()
  }

  function runDryRun() {
    if (previewState !== "" || stageProc.running || setupProc.running) return
    busy = true
    busyKind = "stage"
    actionMessage = ""
    actionIsError = false
    stageProc.command = ["python3", checkScript, "dry-run"]
    stageProc.running = true
  }

  function runSetupHelper() {
    if (previewState !== "" || setupProc.running || stageProc.running) return
    if (!vm.canSelfInstall) return
    busy = true
    busyKind = "setup"
    actionMessage = ""
    actionIsError = false
    setupProc.command = ["pkexec", "/usr/bin/bash", installScript, "--json"]
    setupProc.running = true
  }

  function runPrivilegedAction(flag) {
    if (previewState !== "" || stageProc.running || setupProc.running) return
    if (!vm.helperInstalled || !vm.matched || !vm.catalogPath) return
    busy = true
    busyKind = "stage"
    actionMessage = ""
    actionIsError = false
    stageProc.command = [
      "pkexec",
      "/usr/local/bin/dell-bios-stage",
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
    if (!Model.isSafeDellDetailsUrl(vm.detailsUrl)) return
    Quickshell.execDetached(["xdg-open", vm.detailsUrl])
  }

  function triggerAction(actionId) {
    if (actionId === "refresh") {
      refreshRemoteAndStatus()
    } else if (actionId === "setupHelper" || actionId === "updateHelper") {
      runSetupHelper()
    } else if (actionId === "dryRun") {
      runDryRun()
    } else if (actionId === "releaseNotes") {
      openReleaseNotes()
    } else if (actionId === "stageReboot" || actionId === "stageOnly" || actionId === "rebootNow" || actionId === "clearStaged") {
      pendingConfirmAction = actionId
    }
  }

  function executeConfirmedAction() {
    var actionId = pendingConfirmAction
    pendingConfirmAction = ""
    if (actionId === "stageReboot") {
      runPrivilegedAction("--stage-and-reboot")
    } else if (actionId === "stageOnly") {
      runPrivilegedAction("--stage")
    } else if (actionId === "clearStaged") {
      runPrivilegedAction("--clear-staged")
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
      actionCursor = 0
      cursorActive = false
      pendingConfirmAction = ""
      if (previewState === "") refreshStatus()
    } else {
      pendingConfirmAction = ""
    }
  }

  // Re-evaluate power constraints live while the panel is open (e.g. user plugs in AC or reaches 60%)
  Connections {
    target: UPower
    function onOnBatteryChanged() {
      if (root.opened && root.previewState === "") root.refreshStatus()
    }
  }

  Timer {
    interval: 10000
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
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.busy = false
        root.busyKind = ""
        try {
          var parsed = JSON.parse(text)
          if (parsed.ok) {
            root.actionIsError = false
            if (parsed.plan && parsed.plan.dryRun) {
              root.actionMessage = strings.t("dryRun.ok")
                .arg(Model.sanitizePlainText(parsed.plan.currentVersion))
                .arg(Model.sanitizePlainText(parsed.plan.targetVersion))
                .arg(Model.sanitizePlainText(parsed.plan.handoff ? parsed.plan.handoff.strategy : ""))
                .arg(Model.sanitizePlainText(parsed.plan.handoff ? parsed.plan.handoff.targetPath : ""))
            } else if (parsed.staged) {
              root.actionMessage = strings.t("staged.banner")
                .arg(Model.sanitizePlainText(parsed.receipt ? parsed.receipt.targetVersion : root.vm.latestVersion))
                .arg(Model.sanitizePlainText(parsed.receipt ? parsed.receipt.strategy : ""))
            } else {
              root.actionMessage = ""
            }
          } else {
            root.actionIsError = true
            root.actionMessage = strings.t("error.prefix").arg(Model.sanitizePlainText(parsed.error || "Operation failed"))
          }
        } catch (e) {
          // Handled in onExited (e.g. pkexec 126 dismiss produces empty stdout)
        }
      }
    }
    onExited: function(exitCode) {
      root.busy = false
      root.busyKind = ""
      if (exitCode === 126) {
        root.actionIsError = false
        root.actionMessage = strings.t("helper.canceled")
        return
      }
      if (exitCode !== 0 && root.actionMessage === "") {
        root.actionIsError = true
        root.actionMessage = strings.t("error.prefix").arg("Operation failed (code " + exitCode + ")")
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
    contentWidth: panel.fittedContentWidth(Style.space(390))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    content: PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      implicitHeight: Math.max(column.implicitHeight, confirmDialog.opened ? Style.space(220) : 0)

      Keys.onPressed: function(event) {
        if (confirmDialog.opened && confirmDialog.handleKey(event)) {
          event.accepted = true
        }
      }

      onMoveRequested: function(dx, dy) {
        if (confirmDialog.opened) return
        if (!root.cursorActive) { root.cursorActive = true; return }
        var delta = dy !== 0 ? dy : dx
        root.actionCursor = Model.moveActionCursor(root.actionCursor, delta, root.actionsList.length)
      }
      onActivateRequested: {
        if (confirmDialog.opened) return
        if (root.cursorActive && root.actionCursor >= 0 && root.actionCursor < root.actionsList.length) {
          root.triggerAction(root.actionsList[root.actionCursor])
        }
      }
      onCloseRequested: {
        if (confirmDialog.opened) root.pendingConfirmAction = ""
        else root.close()
      }
      onTabRequested: function(direction) {
        if (!confirmDialog.opened) root.switchPanel(direction)
      }

      Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(12)

        // ---------- Hero ----------
        PanelHero {
          width: parent.width
          title: root.vm.deviceName
          meta: root.heroMetaText()
          detail: root.vm.systemId !== "" ? root.vm.systemId : ""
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

        // ---------- Staged banner ----------
        BorderSurface {
          visible: root.vm.statusKind === "staged" && root.vm.staged !== null
          width: parent.width
          implicitHeight: stagedText.implicitHeight + Style.space(16)
          radius: Style.cornerRadius
          color: Util.alpha(root.accent, 0.14)
          borderSpec: Border.flat(Util.alpha(root.accent, 0.65), Style.normalBorderWidth)
          padding: Style.space(8)

          Text {
            id: stagedText
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.leftMargin: Style.space(10)
            anchors.rightMargin: Style.space(10)
            wrapMode: Text.WordWrap
            text: root.vm.staged
              ? strings.t("staged.banner").arg(root.vm.staged.targetVersion).arg(root.vm.staged.strategy)
              : ""
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        // ---------- Firmware Version Diff (when matched) ----------
        Column {
          visible: root.vm.matched
          width: parent.width
          spacing: Style.space(8)

          PanelSeparator { width: parent.width }

          PanelSectionHeader {
            text: strings.t("section.firmware")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          Row {
            width: parent.width
            spacing: Style.space(10)

            // Installed card
            BorderSurface {
              width: Math.floor((parent.width - Style.space(10)) / 2)
              implicitHeight: instCol.implicitHeight + Style.space(16)
              radius: Style.cornerRadius
              color: Util.alpha(root.foreground, 0.04)
              borderSpec: Border.controlSpec("normal", root.foreground, root.accent)

              Column {
                id: instCol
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

            // Latest card
            BorderSurface {
              width: parent.width - Math.floor((parent.width - Style.space(10)) / 2) - Style.space(10)
              implicitHeight: latCol.implicitHeight + Style.space(16)
              radius: Style.cornerRadius
              color: root.vm.updateAvailable ? Util.alpha(root.accent, 0.12) : Util.alpha(root.foreground, 0.04)
              borderSpec: root.vm.updateAvailable
                ? Border.flat(Util.alpha(root.accent, 0.7), Style.normalBorderWidth)
                : Border.controlSpec("normal", root.foreground, root.accent)

              Column {
                id: latCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: Style.space(8)
                spacing: Style.space(2)

                Row {
                  width: parent.width
                  spacing: Style.space(6)
                  Text {
                    textFormat: Text.PlainText
                    text: strings.t("label.latest").toUpperCase()
                    color: root.vm.updateAvailable ? root.accent : root.dim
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
                  color: root.vm.updateAvailable ? root.accent : root.foreground
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.title
                  font.bold: true
                }
              }
            }
          }

          // Compact package metadata row
          Column {
            width: parent.width
            spacing: Style.space(3)

            Text {
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: strings.t("label.package") + ": " + root.vm.fileName + " (" + root.vm.sizeLabel + ")"
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
            Text {
              textFormat: Text.PlainText
              width: parent.width
              elide: Text.ElideRight
              text: strings.t("label.released") + ": " + root.vm.releaseDate + "  ·  " + strings.t("label.sha256") + ": " + root.vm.sha256Short
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        // ---------- Unsupported device explanation ----------
        Column {
          visible: root.vm.statusKind === "unsupported"
          width: parent.width
          spacing: Style.space(8)

          PanelSeparator { width: parent.width }

          PanelSectionHeader {
            text: strings.t("section.device")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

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
            text: strings.t("label.model") + ": " + root.vm.productName + "  ·  " + strings.t("label.installed") + ": " + root.vm.currentVersion
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        // ---------- Power & Safety Requirements Checklist ----------
        Column {
          visible: root.vm.checks.length > 0 && root.vm.statusKind !== "up_to_date"
          width: parent.width
          spacing: Style.space(8)

          PanelSeparator { width: parent.width }

          PanelSectionHeader {
            text: strings.t("section.requirements")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          // Battery 60% threshold bar (matching omarchy.power visual language)
          Column {
            visible: root.vm.batteryPresent
            width: parent.width
            spacing: Style.space(4)

            Row {
              width: parent.width
              Text {
                textFormat: Text.PlainText
                text: strings.t("label.batteryBar")
                  .arg(Commons.I18n.formatNumber(root.vm.batteryPercent))
                  .arg(Commons.I18n.formatNumber(root.vm.minBatteryPercent))
                color: root.vm.batteryPercent >= root.vm.minBatteryPercent ? root.dim : root.urgent
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.bold: root.vm.batteryPercent < root.vm.minBatteryPercent
              }
            }

            Item {
              width: parent.width
              implicitHeight: Style.space(12)

              Rectangle {
                id: batTrack
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                height: Style.space(7)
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

              // 60% minimum threshold marker tick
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

          // Preflight check rows
          Column {
            width: parent.width
            spacing: Style.space(5)

            Repeater {
              model: root.vm.checks

              Row {
                required property var modelData
                width: parent.width
                spacing: Style.space(8)

                Text {
                  textFormat: Text.PlainText
                  text: modelData.ok ? Model.GLYPHS.checkOutline : Model.GLYPHS.closeOutline
                  color: modelData.ok ? root.accent : root.urgent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.body
                  anchors.verticalCenter: parent.verticalCenter
                }

                Column {
                  width: parent.width - Style.space(24)
                  spacing: Style.space(1)

                  Text {
                    textFormat: Text.PlainText
                    width: parent.width
                    elide: Text.ElideRight
                    text: modelData.label
                    color: modelData.ok ? root.foreground : root.urgent
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                    font.bold: !modelData.ok
                  }
                  Text {
                    textFormat: Text.PlainText
                    width: parent.width
                    elide: Text.ElideRight
                    text: modelData.detail
                    color: root.dim
                    font.family: root.fontFamily
                    font.pixelSize: Style.font.caption
                  }
                }
              }
            }
          }

          // Constraint warning callout when AC unplugged or battery < 60%
          BorderSurface {
            visible: root.vm.matched && (!root.vm.acOnline || (root.vm.batteryPresent && root.vm.batteryPercent < root.vm.minBatteryPercent))
            width: parent.width
            implicitHeight: warnText.implicitHeight + Style.space(14)
            radius: Style.cornerRadius
            color: Util.alpha(root.urgent, 0.12)
            borderSpec: Border.flat(Util.alpha(root.urgent, 0.55), Style.normalBorderWidth)

            Text {
              id: warnText
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: Style.space(10)
              anchors.rightMargin: Style.space(10)
              wrapMode: Text.WordWrap
              text: strings.t("constraint.banner").arg(Commons.I18n.formatNumber(root.vm.minBatteryPercent))
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        // ---------- EFI Handoff Info (when matched & update available) ----------
        Column {
          visible: root.vm.matched && root.vm.updateAvailable && root.vm.handoffStrategy !== ""
          width: parent.width
          spacing: Style.space(4)

          PanelSeparator { width: parent.width }

          PanelSectionHeader {
            text: strings.t("section.staging")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          Text {
            textFormat: Text.PlainText
            width: parent.width
            elide: Text.ElideRight
            text: strings.t("label.method") + ": " + root.vm.handoffStrategy
            color: root.vm.handoffReady ? root.foreground : root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
          Text {
            textFormat: Text.PlainText
            visible: root.vm.handoffTarget !== ""
            width: parent.width
            elide: Text.ElideMiddle
            text: strings.t("label.target") + ": " + root.vm.handoffTarget
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
          Text {
            textFormat: Text.PlainText
            visible: !root.vm.handoffReady && root.vm.handoffReason !== ""
            width: parent.width
            wrapMode: Text.WordWrap
            text: root.vm.handoffReason
            color: root.urgent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }

        // ---------- One-Click System Setup Callout ----------
        Column {
          visible: root.vm.matched && root.vm.helperStatus !== "ready"
          width: parent.width
          spacing: Style.space(6)

          PanelSeparator { width: parent.width }

          PanelSectionHeader {
            text: strings.t("section.setup")
            foreground: root.foreground
            fontFamily: root.fontFamily
          }

          BorderSurface {
            width: parent.width
            implicitHeight: setupCalloutText.implicitHeight + Style.space(14)
            radius: Style.cornerRadius
            color: root.vm.helperStatus === "missing_deps"
              ? Util.alpha(root.urgent, 0.12)
              : Util.alpha(root.accent, 0.10)
            borderSpec: Border.flat(
              root.vm.helperStatus === "missing_deps"
                ? Util.alpha(root.urgent, 0.55)
                : Util.alpha(root.accent, 0.50),
              Style.normalBorderWidth
            )

            Text {
              id: setupCalloutText
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: Style.space(10)
              anchors.rightMargin: Style.space(10)
              wrapMode: Text.WordWrap
              text: {
                if (root.vm.helperStatus === "missing_deps") {
                  return strings.t("helper.missingDeps").arg(root.vm.missingTools)
                }
                if (root.vm.helperStatus === "outdated") {
                  return strings.t("helper.outdated")
                }
                return strings.t("helper.missing")
              }
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        // ---------- Action feedback message ----------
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

        // ---------- Action Buttons ----------
        Column {
          width: parent.width
          spacing: Style.space(6)

          PanelSeparator { width: parent.width }

          Repeater {
            model: root.actionsList

            Button {
              required property int index
              required property string modelData

              readonly property bool isPrimary: modelData === "stageReboot" || modelData === "rebootNow" || modelData === "setupHelper" || modelData === "updateHelper"
              readonly property bool isDestructive: modelData === "clearStaged"

              width: parent.width
              leftAlign: true
              bordered: true
              selected: isPrimary
              hasCursor: root.cursorActive && root.actionCursor === index
              enabled: !root.busy
              foreground: isDestructive ? root.urgent : root.foreground
              accent: isDestructive ? root.urgent : root.accent
              fontFamily: root.fontFamily
              iconText: {
                if (modelData === "setupHelper" || modelData === "updateHelper") return Model.GLYPHS.shieldCheck
                if (modelData === "stageReboot" || modelData === "rebootNow") return Model.GLYPHS.restart
                if (modelData === "stageOnly") return Model.GLYPHS.download
                if (modelData === "dryRun") return Model.GLYPHS.shieldCheck
                if (modelData === "clearStaged") return Model.GLYPHS.closeOutline
                if (modelData === "releaseNotes") return Model.GLYPHS.openExternal
                return Model.GLYPHS.refresh
              }
              text: strings.t("action." + modelData)
              onHovered: function(h) {
                if (h) {
                  root.cursorActive = true
                  root.actionCursor = index
                }
              }
              onClicked: root.triggerAction(modelData)
            }
          }

          // Subtle catalog footer
          Text {
            visible: root.vm.catalogVersion !== ""
            textFormat: Text.PlainText
            width: parent.width
            text: strings.t("label.catalog") + " " + root.vm.catalogVersion + " · " + Commons.I18n.formatNumber(root.vm.catalogDeviceCount) + " Dell models"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
        }
      }

      ConfirmDialog {
        id: confirmDialog
        anchors.fill: parent
        opened: root.pendingConfirmAction !== ""
        message: root.confirmMessageFor(root.pendingConfirmAction)
        cancelText: strings.t("confirm.cancel")
        confirmText: strings.t("confirm.proceed")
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
