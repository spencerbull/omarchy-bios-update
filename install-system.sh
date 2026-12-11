#!/usr/bin/env bash
# Install or remove the privileged EFI stager and Polkit policy for spencerbull.dell-bios.
#
# Usage:
#   ./install-system.sh              Install helper, core library, and polkit policy
#   ./install-system.sh --uninstall  Remove installed system files
#
# Always verifies SHA256SUMS before installing root-owned files.

set -euo pipefail
PATH=/usr/bin:/bin

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

BIN_DEST=/usr/local/bin/dell-bios-stage
LIB_DIR=/usr/local/lib/omarchy-dell-bios
LIB_DEST="$LIB_DIR/dell_bios_core.py"
POLICY_DEST=/usr/share/polkit-1/actions/spencerbull.dell-bios.policy

if [[ ${1:-} == "--uninstall" ]]; then
  echo "Removing spencerbull.dell-bios system files..."
  sudo rm -f "$BIN_DEST" "$LIB_DEST" "$POLICY_DEST"
  sudo rmdir "$LIB_DIR" 2>/dev/null || true
  echo "Done."
  exit 0
fi

if [[ ! -f "$HERE/SHA256SUMS" ]]; then
  echo "install-system.sh: SHA256SUMS missing — refusing to install unverified files" >&2
  exit 1
fi

echo "Verifying SHA-256 digests..."
(cd "$HERE" && sha256sum -c SHA256SUMS)

echo "Installing root-owned BIOS staging helper and polkit policy..."
sudo install -d -m 0755 -o root -g root "$LIB_DIR"
sudo install -m 0644 -o root -g root "$HERE/scripts/dell_bios_core.py" "$LIB_DEST"
sudo install -m 0755 -o root -g root "$HERE/system/dell-bios-stage" "$BIN_DEST"
sudo install -m 0644 -o root -g root "$HERE/system/spencerbull.dell-bios.policy" "$POLICY_DEST"

echo "Installed:"
echo "  $BIN_DEST"
echo "  $LIB_DEST"
echo "  $POLICY_DEST"
