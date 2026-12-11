#!/usr/bin/env bash
# Install or remove the privileged EFI stager and Polkit policy for spencerbull.bios-update.
#
# Usage:
#   ./install-system.sh              Install (uses sudo if unprivileged, direct under pkexec)
#   ./install-system.sh --json       Install and print JSON status
#   ./install-system.sh --uninstall  Remove installed system files
#
# Security model:
# - Copies payloads without dereferencing symlinks into a root-owned 0700 staging
#   directory BEFORE verifying SHA256SUMS and installing, preventing TOCTOU swaps.
# - Invokes all system utilities by absolute path with a fixed PATH.

set -euo pipefail
PATH=/usr/bin:/bin

HERE=$(cd -- "$(/usr/bin/dirname -- "${BASH_SOURCE[0]}")" && pwd)

BIN_DEST=/usr/local/bin/omarchy-bios-stage
LIB_DIR=/usr/local/lib/omarchy-bios-update
LIB_DEST="$LIB_DIR/bios_update_core.py"
POLICY_DEST=/usr/share/polkit-1/actions/spencerbull.bios-update.policy

# Legacy paths from earlier spencerbull.dell-bios name (cleaned up automatically)
LEGACY_BIN=/usr/local/bin/dell-bios-stage
LEGACY_LIB_DIR=/usr/local/lib/omarchy-dell-bios
LEGACY_POLICY=/usr/share/polkit-1/actions/spencerbull.dell-bios.policy

JSON_MODE=0
UNINSTALL=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --json)
      JSON_MODE=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    *)
      if [[ $JSON_MODE -eq 1 ]]; then
        printf '{"ok":false,"error":"Unknown argument"}\n'
      else
        echo "install-system.sh: unknown argument: $1" >&2
      fi
      exit 1
      ;;
  esac
done

run_root() {
  if [[ $EUID -eq 0 ]]; then
    "$@"
  else
    /usr/bin/sudo "$@"
  fi
}

fail() {
  local msg="$1"
  if [[ $JSON_MODE -eq 1 ]]; then
    local esc="${msg//\\/\\\\}"
    esc="${esc//\"/\\\"}"
    printf '{"ok":false,"error":"%s"}\n' "$esc"
  else
    echo "install-system.sh: $msg" >&2
  fi
  exit 1
}

if [[ $UNINSTALL -eq 1 ]]; then
  run_root /usr/bin/rm -f "$BIN_DEST" "$LIB_DEST" "$POLICY_DEST" "$LEGACY_BIN" "$LEGACY_POLICY" "$LEGACY_LIB_DIR/dell_bios_core.py" || fail "Failed to remove installed files"
  run_root /usr/bin/rmdir "$LIB_DIR" "$LEGACY_LIB_DIR" 2>/dev/null || true
  if [[ $JSON_MODE -eq 1 ]]; then
    printf '{"ok":true,"action":"uninstall"}\n'
  else
    echo "Removed spencerbull.bios-update system files."
  fi
  exit 0
fi

[[ -f "$HERE/SHA256SUMS" && ! -L "$HERE/SHA256SUMS" ]] \
  || fail "SHA256SUMS missing or symlink — refusing to install unverified files"

# Stage into a private temp dir (no-dereference copy) before digest verification to prevent TOCTOU swaps
STAGE_DIR=$(/usr/bin/mktemp -d /tmp/omarchy-bios-install.XXXXXX)
cleanup() { /usr/bin/rm -rf "$STAGE_DIR"; }
trap cleanup EXIT
/usr/bin/chmod 0700 "$STAGE_DIR"

/usr/bin/mkdir -p "$STAGE_DIR/scripts" "$STAGE_DIR/system"
/usr/bin/cp --no-dereference "$HERE/SHA256SUMS" "$STAGE_DIR/SHA256SUMS" || fail "Failed to stage SHA256SUMS"
/usr/bin/cp --no-dereference "$HERE/scripts/bios_update_core.py" "$STAGE_DIR/scripts/bios_update_core.py" || fail "Failed to stage bios_update_core.py"
/usr/bin/cp --no-dereference "$HERE/system/omarchy-bios-stage" "$STAGE_DIR/system/omarchy-bios-stage" || fail "Failed to stage omarchy-bios-stage"
/usr/bin/cp --no-dereference "$HERE/system/spencerbull.bios-update.policy" "$STAGE_DIR/system/spencerbull.bios-update.policy" || fail "Failed to stage polkit policy"

for f in \
  "$STAGE_DIR/SHA256SUMS" \
  "$STAGE_DIR/scripts/bios_update_core.py" \
  "$STAGE_DIR/system/omarchy-bios-stage" \
  "$STAGE_DIR/system/spencerbull.bios-update.policy"; do
  [[ -f "$f" && ! -L "$f" ]] || fail "Refusing symlink or non-regular file in staged payload"
done

if [[ $JSON_MODE -eq 1 ]]; then
  (cd "$STAGE_DIR" && /usr/bin/sha256sum -c SHA256SUMS >/dev/null 2>&1) \
    || fail "SHA-256 verification failed for plugin system files"
else
  echo "Verifying SHA-256 digests..."
  (cd "$STAGE_DIR" && /usr/bin/sha256sum -c SHA256SUMS) \
    || fail "SHA-256 verification failed for plugin system files"
fi

run_root /usr/bin/install -d -m 0755 -o root -g root "$LIB_DIR" || fail "Failed to create $LIB_DIR"
run_root /usr/bin/install -m 0644 -o root -g root "$STAGE_DIR/scripts/bios_update_core.py" "$LIB_DEST" || fail "Failed to install $LIB_DEST"
run_root /usr/bin/install -m 0755 -o root -g root "$STAGE_DIR/system/omarchy-bios-stage" "$BIN_DEST" || fail "Failed to install $BIN_DEST"
run_root /usr/bin/install -m 0644 -o root -g root "$STAGE_DIR/system/spencerbull.bios-update.policy" "$POLICY_DEST" || fail "Failed to install $POLICY_DEST"

# Clean up legacy dell-bios paths if migrating from earlier install
run_root /usr/bin/rm -f "$LEGACY_BIN" "$LEGACY_POLICY" "$LEGACY_LIB_DIR/dell_bios_core.py" 2>/dev/null || true
run_root /usr/bin/rmdir "$LEGACY_LIB_DIR" 2>/dev/null || true

if [[ $JSON_MODE -eq 1 ]]; then
  printf '{"ok":true,"action":"install","installed":["%s","%s","%s"]}\n' "$BIN_DEST" "$LIB_DEST" "$POLICY_DEST"
else
  echo "Installed:"
  echo "  $BIN_DEST"
  echo "  $LIB_DEST"
  echo "  $POLICY_DEST"
fi
