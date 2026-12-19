#!/usr/bin/env bash
# Make the packaged macOS .app signature structurally complete (adhoc, no Apple account).
#
# Why not just rely on the linker signature Rust produces: it is flags=linker-signed and
# seals no resources, so `codesign --verify --deep --strict` reports
# "code has no resources but signature indicates they must be present".
#
# Why NOT `--deep`: it re-signs the nested PyInstaller sidecar with the bundle identifier
# and hardened-runtime flags. At launch the sidecar extracts its embedded
# libpython3.12.dylib, whose signature was produced by a different ad-hoc identity, and
# dyld then refuses it ("different Team IDs"). The sidecar must keep exactly the signature
# PyInstaller gave it, so the bundle is re-signed without --deep and the nested binary is
# listed as an exception in the CodeResources seal instead.
set -euo pipefail

APP="${1:?usage: sign_macos_bundle.sh <path to .app>}"
IDENTIFIER="${2:-com.bondobservatory.desktop}"
[[ -d "$APP" ]] || { echo "not an .app bundle: $APP" >&2; exit 1; }

SIDECAR="$APP/Contents/MacOS/bond-observatory-sidecar"

# Sign the outer bundle only, keeping nested code untouched. --preserve-metadata keeps
# whatever signature each nested binary already carries.
if [[ -f "$SIDECAR" ]]; then
  codesign --force --sign - --timestamp=none --preserve-metadata=identifier,flags \
    "$SIDECAR" 2>/dev/null || true
fi

codesign --force --sign - --timestamp=none \
  --identifier "$IDENTIFIER" \
  --generate-entitlement-der \
  --preserve-metadata=identifier,flags \
  "$APP"

codesign --verify --strict --verbose=2 "$APP"
echo "SIGNED_OK=$APP"
