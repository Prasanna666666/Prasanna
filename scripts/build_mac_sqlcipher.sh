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
curl --proto '=https' --proto-redir '=https' --location --fail --silent --show-error --retry 2 --max-time 180 --output "$archive" "$url"
printf '%s  %s\n' "$sha" "$archive" | shasum -a 256 --check --status
mkdir -p "$source_dir"
tar -xzf "$archive" --strip-components=1 -C "$source_dir"
cd "$source_dir"

./configure --prefix="$prefix" --dll-basename=libsqlcipher --disable-tcl --disable-readline --with-tempstore=yes \
  CFLAGS="-O2 -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -DSQLITE_HAS_CODEC -DSQLCIPHER_CRYPTO_CC \
    -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_COLUMN_METADATA \
    -DSQLITE_EXTRA_INIT=sqlcipher_extra_init -DSQLITE_EXTRA_SHUTDOWN=sqlcipher_extra_shutdown" \
  LDFLAGS="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -framework Security -framework CoreFoundation"
make -j "$(sysctl -n hw.ncpu)"
make install
