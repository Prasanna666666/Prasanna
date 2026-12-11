#!/usr/bin/env bash
# Build a private SQLCipher library with Apple's CommonCrypto and the app's macOS target.
set -euo pipefail

build="${1:?pass the build directory}"
: "${MACOSX_DEPLOYMENT_TARGET:?set the app deployment target}"
source_dir="$build/source"
prefix="$build/install"
archive="$build/sqlcipher.tar.gz"
version=4.21.0
sha=d5dbdde14020dcfaf30467b76481d3ea69abfd587197ada3faa56da85749895e
url="https://codeload.github.com/sqlcipher/sqlcipher/tar.gz/refs/tags/v$version"

download() {
  local url="$1" sha="$2" target="$3"
  curl --proto '=https' --proto-redir '=https' --location --fail --silent --show-error --retry 2 --max-time 180 --output "$target" "$url"
  printf '%s  %s\n' "$sha" "$target" | shasum -a 256 --check --status
}
download "$url" "$sha" "$archive"
# 0.5.4 links to the supplied SQLCipher library. Later releases build a private SQLCipher and OpenSSL instead.
download 'https://files.pythonhosted.org/packages/8e/6a/2d0a0f761c0b5cd182e4ef3b5459b27cd0ce7a6dcc6f34b6b1c79f73e752/sqlcipher3-0.5.4.tar.gz' \
  'e30ff58d64dd43e19eceddd10116a1a27ad1d9888cc4245c75f2bda9b0384e77' "$build/sqlcipher3.tar.gz"
mkdir -p "$source_dir"
tar -xzf "$archive" --strip-components=1 -C "$source_dir"
cd "$source_dir"

./configure --prefix="$prefix" --includedir="$prefix/include/sqlcipher" \
  --dll-basename=libsqlcipher --disable-tcl --disable-readline --with-tempstore=yes \
  CFLAGS="-O2 -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -DSQLITE_HAS_CODEC -DSQLCIPHER_CRYPTO_CC \
    -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_COLUMN_METADATA \
    -DSQLITE_EXTRA_INIT=sqlcipher_extra_init -DSQLITE_EXTRA_SHUTDOWN=sqlcipher_extra_shutdown" \
  LDFLAGS="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -framework Security -framework CoreFoundation"
make -j "$(sysctl -n hw.ncpu)"
make install
