#!/usr/bin/env bash
# Install the checksum-pinned CPython runtime for the app. This runs on the build Mac only.
set -euo pipefail

target="${1:?pass the runtime destination}"
release=20261201
version=3.13.18
case "$(uname -m)" in
  arm64) arch=aarch64; sha=2b0c3a141c5af9ea19383ecfc42fd52158e9ef74cfdaf5a18050534436bf27b1 ;;
  x86_64) arch=x86_64; sha=2ed9f2af4634f6bf424ef4b0f931a8df5fca11c5f2bf102f1663b7c10dc5b423 ;;
  *) echo "Atlas has no pinned macOS Python runtime for this architecture." >&2; exit 1 ;;
esac

archive="$(mktemp "${TMPDIR:-/tmp}/atlas-python.XXXXXX")"
trap 'rm -f -- "$archive"' EXIT
url="https://github.com/astral-sh/python-build-standalone/releases/download/$release/cpython-$version%2B$release-$arch-apple-darwin-install_only.tar.gz"
curl --proto '=https' --proto-redir '=https' --location --fail --silent --show-error --retry 2 --max-time 180 --output "$archive" "$url"
printf '%s  %s\n' "$sha" "$archive" | shasum -a 256 --check --status
mkdir -p "$target"
tar -xzf "$archive" --strip-components=1 -C "$target"
