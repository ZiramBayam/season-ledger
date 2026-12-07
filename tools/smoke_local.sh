#!/usr/bin/env bash
# Stage 1 local smoke test: fresh gnodev state, loopback RPC, and two
# independent signers deploying the probe realm.
#
# Keys are generated into a temporary keyring and deleted on exit. Only public
# addresses, package paths, and transaction hashes are printed. No mnemonic is
# printed by this script.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="v1.8.1-rc.1"
CACHE_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-${VERSION}"
BIN_DIR="$CACHE_ROOT/bin"
export GNOROOT="$CACHE_ROOT/gno-296f29ac3a70e2110bdc84c0975aa43625b31132"
RPC="${GNO_RPC:-127.0.0.1:26657}"
CHAIN_ID="dev"

[ -x "$BIN_DIR/gno" ] && [ -x "$BIN_DIR/gnokey" ] && [ -x "$BIN_DIR/gnodev" ] ||
	{ echo "toolchain missing; run tools/install_gno.sh first" >&2; exit 1; }
[ -d "$GNOROOT" ] || { echo "GNOROOT missing; run tools/install_gno.sh first" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/seasonledger-smoke.XXXXXX")"
GNOHOME="$WORK/gnohome"
LOG="$WORK/gnodev.log"
NODE_PID=""
mkdir -p "$GNOHOME"

cleanup() {
	if [ -n "$NODE_PID" ] && kill -0 "$NODE_PID" 2>/dev/null; then
		kill "$NODE_PID" 2>/dev/null || true
		wait "$NODE_PID" 2>/dev/null || true
	fi
	rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

PASS="$(head -c 24 /dev/urandom | base64 | tr -d '\n')"

add_key() {
	local name="$1"
	printf '%s\n%s\n' "$PASS" "$PASS" |
		"$BIN_DIR/gnokey" add --nobackup --insecure-password-stdin -home "$GNOHOME" "$name" \
			>/dev/null 2>&1
}

key_address() {
	local name="$1"
	printf '%s\n' "$PASS" |
		"$BIN_DIR/gnokey" list -home "$GNOHOME" --insecure-password-stdin 2>/dev/null |
		sed -n "s/.* ${name} (local) - addr: \(g1[0-9a-z]*\).*/\1/p"
}

add_key operator-a
add_key operator-b
ADDR_A="$(key_address operator-a)"
ADDR_B="$(key_address operator-b)"
[ -n "$ADDR_A" ] && [ -n "$ADDR_B" ] && [ "$ADDR_A" != "$ADDR_B" ] ||
	{ echo "failed to create two distinct synthetic keys" >&2; exit 1; }

echo "== gno test =="
(cd "$ROOT" && "$BIN_DIR/gno" test ./gno/...)

echo
echo "== gnodev =="
# The default dev account is created by gnodev when it is absent from the
# keyring. Redact its well-known dev mnemonic from the retained log anyway.
"$BIN_DIR/gnodev" local \
	-root "$GNOROOT" \
	-C "$ROOT" \
	-home "$GNOHOME" \
	-no-examples \
	-no-web \
	-no-watch \
	-node-rpc-listener "$RPC" \
	-chain-id "$CHAIN_ID" \
	-add-account "$ADDR_A=1000000000000ugnot" \
	-add-account "$ADDR_B=1000000000000ugnot" \
	-deploy-key "$ADDR_A" \
	-log-format json \
	> >(sed -u -E 's/("mnemonic":")[^"]*"/\1"<redacted>"/g; s/mnemonic="[^"]*"/mnemonic="<redacted>"/g' >"$LOG") 2>&1 &
NODE_PID=$!

ready=0
for _ in $(seq 1 60); do
	if curl --noproxy '*' -fsS --max-time 1 "http://$RPC/status" >"$WORK/status.json" 2>/dev/null; then
		ready=1
		break
	fi
	kill -0 "$NODE_PID" 2>/dev/null || break
	sleep 0.5
done
if [ "$ready" -ne 1 ]; then
	echo "gnodev did not become ready; log follows:" >&2
	tail -40 "$LOG" >&2 || true
	exit 1
fi

CHAIN_ID_QUERY="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["result"]["node_info"]["network"])' "$WORK/status.json")"
NODE_VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["result"]["node_info"]["version"])' "$WORK/status.json")"
HEIGHT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["result"]["sync_info"]["latest_block_height"])' "$WORK/status.json")"
echo "rpc=$RPC chain_id=$CHAIN_ID_QUERY node_version=$NODE_VERSION height=$HEIGHT"

deploy_probe() {
	local name="$1" addr="$2"
	local pkgpath="gno.land/r/${addr}/seasonprobe/v1"
	local dir="$WORK/$name" out="$WORK/$name.tx"
	cp -R "$ROOT/fixtures/local/probe" "$dir"
	sed -i "s|gno.land/r/dev/seasonprobe/v1|$pkgpath|" "$dir/gnomod.toml"

	if ! printf '%s\n' "$PASS" |
		"$BIN_DIR/gnokey" maketx addpkg \
			-home "$GNOHOME" \
			-insecure-password-stdin \
			-remote "$RPC" \
			-chainid "$CHAIN_ID" \
			-pkgdir "$dir" \
			-pkgpath "$pkgpath" \
			-gas-wanted 100000000 \
			-gas-fee 1000000ugnot \
			-max-deposit 1000000000ugnot \
			"$name" >"$out" 2>"$WORK/$name.err"; then
		cat "$out" "$WORK/$name.err" >&2
		echo "deploy failed for $name" >&2
		return 1
	fi
	cat "$out"
	local txhash
	txhash="$(sed -n 's/^TX HASH: *//p' "$out" | tail -1)"
	[ -n "$txhash" ] || { echo "deploy failed for $name (see output above)" >&2; return 1; }
	printf '%s\t%s\t%s\t%s\n' "$name" "$addr" "$pkgpath" "$txhash" >>"$WORK/deploys.tsv"
}

deploy_probe operator-a "$ADDR_A"
deploy_probe operator-b "$ADDR_B"

echo
echo "== probe reads =="
while IFS=$'\t' read -r name addr pkgpath txhash; do
	rendered="$("$BIN_DIR/gnokey" query vm/qrender -remote "$RPC" --data "${pkgpath}:" 2>/dev/null)"
	queried="$(printf '%s\n' "$rendered" | sed -n 's/^data: deployer=//p' | head -1)"
	txhex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$txhash")"
	echo "signer=$name address=$addr"
	echo "  pkgpath=$pkgpath"
	echo "  tx_hash_base64=$txhash"
	echo "  tx_hash_hex=$txhex"
	echo "  queried_deployer=$queried"
	[ "$queried" = "$addr" ] || { echo "  MISMATCH: probe did not record the signer" >&2; exit 1; }
done <"$WORK/deploys.tsv"

echo
echo "smoke: PASS"
