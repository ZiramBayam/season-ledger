#!/usr/bin/env bash
# Install the Gno toolchain pinned by the Onyx upgrade ledger for Season Ledger.
#
# Release: v1.8.1-rc.1
# Commit:  296f29ac3a70e2110bdc84c0975aa43625b31132
#
# Everything is downloaded outside the repository. Binaries and the pinned
# source tree are verified against the SHA-256 values below before use.
set -euo pipefail

VERSION="v1.8.1-rc.1"
COMMIT="296f29ac3a70e2110bdc84c0975aa43625b31132"
CACHE_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-${VERSION}"
BIN_DIR="$CACHE_ROOT/bin"
GNOROOT="$CACHE_ROOT/gno-${COMMIT}"

SHA_GNO="88d7064a54eb1e177b6c369f3a09e1f02c8cae331a147d596092917f5c0b5b60"
SHA_GNOKEY="249586f30681e39d9703a3b735b27e10dc3167e25d8dc5cd4663ae55736e6142"
SHA_GNODEV="8298463fe4cdea821d0377239c280eef352867d4522d4a147523006460a6a5b1"
SHA_SOURCE="78568ef3e0da7fd19aa72eac9307d2c0466ad75a7fbdebdd4f5c086dadb32767"

die() {
	echo "install_gno: $*" >&2
	exit 1
}

case "$(uname -s)-$(uname -m)" in
	Linux-x86_64) PLATFORM="linux_amd64" ;;
	*) die "unsupported platform $(uname -s)-$(uname -m); this pin is verified for Linux x86_64" ;;
esac

command -v curl >/dev/null || die "curl is required"
command -v sha256sum >/dev/null || die "sha256sum is required"
command -v tar >/dev/null || die "tar is required"

verify() {
	local expected="$1" file="$2"
	printf '%s  %s\n' "$expected" "$file" | sha256sum -c --status -
}

fetch() {
	local url="$1" dest="$2" expected="$3"
	if [ -f "$dest" ] && verify "$expected" "$dest"; then
		return
	fi
	rm -f "$dest"
	echo "downloading $(basename "$dest")"
	curl -fL --retry 3 --connect-timeout 20 -o "$dest" "$url"
	verify "$expected" "$dest" || {
		rm -f "$dest"
		die "checksum mismatch for $(basename "$dest")"
	}
}

mkdir -p "$BIN_DIR" "$CACHE_ROOT"

release_url="https://github.com/gnolang/gno/releases/download/${VERSION}"
for name in gno gnokey gnodev; do
	case "$name" in
		gno) hash="$SHA_GNO" ;;
		gnokey) hash="$SHA_GNOKEY" ;;
		gnodev) hash="$SHA_GNODEV" ;;
	esac
	file="${name}_${PLATFORM}"
	fetch "${release_url}/${file}" "$CACHE_ROOT/$file" "$hash"
	chmod +x "$CACHE_ROOT/$file"
	ln -sf "$CACHE_ROOT/$file" "$BIN_DIR/$name"
done

if [ ! -d "$GNOROOT" ]; then
	archive="$CACHE_ROOT/gno-source.tar.gz"
	fetch "https://github.com/gnolang/gno/archive/${COMMIT}.tar.gz" "$archive" "$SHA_SOURCE"
	tar -xzf "$archive" -C "$CACHE_ROOT"
fi
[ -f "$GNOROOT/gnovm/stdlibs/errors/errors.gno" ] || die "pinned GNOROOT is incomplete: $GNOROOT"

echo "Gno ${VERSION} (${COMMIT}) ready"
echo "  GNOROOT=$GNOROOT"
echo "  PATH=$BIN_DIR:\$PATH"
"$BIN_DIR/gno" version
"$BIN_DIR/gnokey" version
