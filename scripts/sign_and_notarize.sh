#!/usr/bin/env bash
# Developer ID signing and notarisation of Atlas.app (Stage 7). Needs an Apple Developer ID account: it cannot run without one.
#
#   DEVELOPER_ID="Developer ID Application: Name (TEAMID)" NOTARY_PROFILE=atlas-notary ATLAS_MODEL_PACK=/path/to/approved-pack ATLAS_MODEL_KEY_SHA256=<approved-public-key-hash> scripts/sign_and_notarize.sh Atlas.app [--dry-run]
#
# NOTARY_PROFILE is a keychain profile made once with `xcrun notarytool store-credentials`; no password or key is ever passed on the command line, in the environment, or printed.
# --dry-run prints the exact commands in order without running them (used by the test, and to review them before a real run).
# --check-prerequisites reports local configuration gaps only; it performs no signing and does not contact Apple.
set -euo pipefail

check_prerequisites() {
  local missing=0 tool
  if [ "$(uname -s)" != "Darwin" ]; then
    printf '%s\n' 'missing: macOS release host'
    missing=1
  elif [ "$(uname -m)" != "arm64" ]; then
    printf '%s\n' 'missing: Apple silicon for production offline inference verification'
    missing=1
  fi
  for tool in codesign xcrun spctl ditto; do
    if ! command -v "$tool" >/dev/null 2>&1; then
      printf 'missing: %s\n' "$tool"
      missing=1
    fi
  done
  case "${DEVELOPER_ID:-}" in
    "Developer ID Application:"*) ;;
    *) printf '%s\n' 'missing: Developer ID Application identity configuration'; missing=1 ;;
  esac
  if [ -z "${NOTARY_PROFILE:-}" ]; then printf '%s\n' 'missing: notarization profile configuration'; missing=1; fi
  if [ ! -d "${ATLAS_MODEL_PACK:-}" ]; then printf '%s\n' 'missing: approved offline model pack directory'; missing=1; fi
  if ! [[ "${ATLAS_MODEL_KEY_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
    printf '%s\n' 'missing: approved model signing fingerprint configuration'
    missing=1
  fi
  if [ "$missing" != 0 ]; then return 2; fi
  printf '%s\n' 'Local settings are present. Credentials, model contents and release readiness are not verified.'
}

if [ "$#" = 1 ] && [ "$1" = "--check-prerequisites" ]; then
  check_prerequisites
  exit $?
fi

app="${1:-}"
dry=0
[ "${2:-}" = "--dry-run" ] && dry=1
if [ "$#" -gt 2 ] || { [ "$#" -eq 2 ] && [ "$dry" -ne 1 ]; }; then
  echo "usage: sign_and_notarize.sh Atlas.app [--dry-run]" >&2
  exit 64
fi

[ -n "$app" ] || { echo "usage: sign_and_notarize.sh Atlas.app [--dry-run]" >&2; exit 64; }
[ -n "${DEVELOPER_ID:-}" ] || { echo "DEVELOPER_ID is not set: an Apple Developer ID certificate is needed to sign" >&2; exit 2; }
[ -n "${NOTARY_PROFILE:-}" ] || { echo "NOTARY_PROFILE is not set: store notarytool credentials in the keychain first" >&2; exit 2; }
case "$DEVELOPER_ID" in "Developer ID Application:"*) ;; *) echo "DEVELOPER_ID must be a 'Developer ID Application' identity" >&2; exit 2;; esac

# The current nested-code signing rule is for existing helpers only. An XPC
# service must first gain its own reviewed entitlement and signature checks.
check_no_unreviewed_xpc() {
  local matches
  if ! matches="$(find "$1/Contents" -iname '*.xpc' -print -quit 2>/dev/null)"; then
    echo "Could not verify the bundle has no unreviewed XPC service" >&2
    return 2
  fi
  if [ -n "$matches" ]; then
    echo "XPC services require a separate reviewed signing profile" >&2
    return 2
  fi
}

if [ -d "$app/Contents" ]; then check_no_unreviewed_xpc "$app"; fi

# The development bundle deliberately has no model trust key. Never turn it into a
# seemingly ready distribution that cannot load the approved first-run model.
check_model_key() {
  local resource="$1/Contents/Resources/AtlasModel"
  local key="$resource/manifest.pub"
  local actual
  if [ -L "$1" ] || [ -L "$1/Contents" ] || [ -L "$1/Contents/Resources" ] || [ -L "$resource" ] ||
     [ ! -f "$key" ] || [ -L "$key" ] || [ "$(wc -c < "$key" | tr -d '[:space:]')" != 32 ]; then
    echo "Missing pinned Atlas model key: rebuild with the approved 32-byte public key" >&2
    return 2
  fi
  actual="$(shasum -a 256 "$key")"
  if [ "${actual%% *}" != "$ATLAS_MODEL_KEY_SHA256" ]; then
    echo "Pinned Atlas model key does not match the approved release fingerprint" >&2
    return 2
  fi
}
if [ "$dry" = 0 ]; then
  if ! [[ "${ATLAS_MODEL_KEY_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Set ATLAS_MODEL_KEY_SHA256 to the independently approved public key fingerprint" >&2
    exit 2
  fi
  check_model_key "$app"
  if [ ! -d "${ATLAS_MODEL_PACK:-}" ]; then
    echo "Set ATLAS_MODEL_PACK to the approved, unpacked model pack folder before signing" >&2
    exit 2
  fi
fi

run() {
  if [ "$dry" = 1 ]; then printf '%s\n' "$*"; else "$@"; fi
}

verify_release_pack() {
  local resources="$1/Contents/Resources"
  run "$resources/python/bin/python3" -I -B -m atlas_core.maintenance verify-release-model-pack \
    "$resources/AtlasModel/OfflinePack" "$resources/AtlasModel/manifest.pub" </dev/null
}

release_check="$(cd "$(dirname "$0")" && pwd)/check_packaged_mac.py"
run python3 "$release_check" --require-mail-clients "$app"
run python3 "$release_check" --require-clean-profile >&2
# Keep the unsigned input pristine. A failed stage, signing, or notarization attempt
# must not poison that bundle or require a rebuild before a safe retry.
original_resources="$app/Contents/Resources"
if [ "$dry" = 0 ] && { [ -e "$original_resources/AtlasModel/OfflinePack" ] || [ -L "$original_resources/AtlasModel/OfflinePack" ]; }; then
  echo "OfflinePack already exists in the source bundle: rebuild the unsigned input first." >&2
  exit 2
fi
zip="${app%.app}-notarize.zip"
if [ "$dry" = 1 ]; then
  staging="$(dirname "$zip")/.atlas-notary-preview"
else
  staging="$(mktemp -d "$(dirname "$zip")/.atlas-notary.XXXXXX")"
  trap 'rm -rf -- "$staging"' EXIT
fi
candidate="$staging/$(basename "$app")"
run python3 "$release_check" --bundle-links "$app"
run python3 "$release_check" --release-ocr "$app"
run ditto "$app" "$candidate"
run python3 "$release_check" --bundle-links "$candidate"
if [ "$dry" = 0 ]; then check_model_key "$candidate"; fi
resources="$candidate/Contents/Resources"
run "$resources/python/bin/python3" -I -B -m atlas_core.maintenance stage-release-model-pack \
  "${ATLAS_MODEL_PACK:-/path/to/approved-pack}" "$resources/AtlasModel/manifest.pub" "$resources/AtlasModel/OfflinePack" </dev/null
# Reject missing, signed-but-incomplete, or damaged bundled inputs before notarisation.
verify_release_pack "$candidate"
run python3 "$release_check" --stage-strict-local-model "$candidate"
run "$resources/python/bin/python3" -I -B -m atlas_core.maintenance check-release-strict-inference \
  "$resources/AtlasModel/OfflinePack" "$resources/AtlasModel/manifest.pub" </dev/null
submission="$staging/submission.zip"
distribution="$staging/distribution.zip"
entitlements="$(cd "$(dirname "$0")" && pwd)/Atlas.entitlements"  # Calendar, Contacts, Photos and Notes (Apple Events) access under the hardened runtime
# 1. sign every nested executable first (inside out), then the app, with the hardened runtime and a secure timestamp
if [ "$dry" = 0 ]; then check_no_unreviewed_xpc "$candidate"; fi
run find "$candidate/Contents" -type f \( -perm -u+x -o -name '*.dylib' -o -name '*.so' \) -exec codesign --force --options runtime --timestamp --sign "$DEVELOPER_ID" --entitlements "$entitlements" {} +
run codesign --force --options runtime --timestamp --sign "$DEVELOPER_ID" --entitlements "$entitlements" "$candidate"
run codesign --verify --deep --strict --verbose=2 "$candidate"
# 2. notarise and wait for the verdict
run ditto -c -k --keepParent "$candidate" "$submission"
notary_receipt="$staging/notary-result.json"
if [ "$dry" = 1 ]; then
  run xcrun notarytool submit "$submission" --keychain-profile "$NOTARY_PROFILE" --wait --output-format json
else
  run xcrun notarytool submit "$submission" --keychain-profile "$NOTARY_PROFILE" --wait --output-format json > "$notary_receipt"
fi
run python3 "$release_check" --accepted-notary-receipt "$notary_receipt"
# 3. staple the ticket so the app opens offline, then let Gatekeeper judge it
run xcrun stapler staple "$candidate"
run xcrun stapler validate "$candidate"
run spctl --assess --type execute --verbose=2 "$candidate"
# Verify the delivered archive, not just the build directory. Never replace an earlier archive with one that does not round-trip.
round_trip="$staging/round-trip"
delivered="$round_trip/$(basename "$app")"
run ditto -c -k --keepParent "$candidate" "$distribution"
# Bind the archive that will be verified by extraction, not any later replacement.
if [ "$dry" = 1 ]; then
  run shasum -a 256 "$distribution"
  run wc -c "$distribution"
  archive_hash='CHECKED_ARCHIVE_SHA256'
  archive_bytes='CHECKED_ARCHIVE_BYTE_COUNT'
else
  archive_hash="$(shasum -a 256 "$distribution")"
  archive_bytes="$(wc -c < "$distribution" | tr -d '[:space:]')"
  [[ "${archive_hash%% *}" =~ ^[0-9a-f]{64}$ && "$archive_bytes" =~ ^[1-9][0-9]*$ ]] || exit 2
fi
run mkdir "$round_trip"
run ditto -x -k "$distribution" "$round_trip"
run python3 "$release_check" --bundle-links "$delivered"
if [ "$dry" = 0 ]; then check_model_key "$delivered"; fi
run codesign --verify --deep --strict --verbose=2 "$delivered"
run xcrun stapler validate "$delivered"
run spctl --assess --type execute --verbose=2 "$delivered"
run python3 "$release_check" --release-ocr "$delivered"
verify_release_pack "$delivered"
delivered_resources="$delivered/Contents/Resources"
run python3 "$release_check" --require-strict-local-model "$delivered"
run python3 "$release_check" --require-mail-clients "$delivered"
run "$delivered_resources/python/bin/python3" -I -B -m atlas_core.maintenance check-release-strict-inference \
  "$delivered_resources/AtlasModel/OfflinePack" "$delivered_resources/AtlasModel/manifest.pub" </dev/null
# The bundled gateway must perform exactly one approved public HTTPS lookup under a disposable profile.
run "$delivered_resources/python/bin/python3" -I -B -m atlas_core.release_egress </dev/null
# Verify a normal LaunchServices open/reopen of the exact delivery on a disposable macOS user.
run python3 "$release_check" --launchservices "$delivered" "$staging/release-launch.log" >&2
# Neither inference nor first launch may have changed a signed bundle resource.
run codesign --verify --deep --strict --verbose=2 "$delivered"
run python3 "$release_check" --publish-verified-archive "$distribution" "$zip" "${archive_hash%% *}" "$archive_bytes"
if [ "$dry" = 0 ]; then
  # Only emit a receipt after the pre-checked bytes have replaced the distribution archive.
  printf 'atlas-release: sha256=%s bytes=%s\n' "${archive_hash%% *}" "$archive_bytes"
fi
