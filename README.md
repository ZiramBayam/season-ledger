# Season Ledger

Season Ledger is a Gno-based match-result ledger. This repository contains the
Gno codec, results, and qualification packages plus the local tooling that
installs the pinned toolchain, archives round results, and runs the fixtures.

## Verified target

| Item | Value |
| --- | --- |
| Onyx upgrade ledger | Gno `v1.8.1-rc.1` |
| Pinned commit | `296f29ac3a70e2110bdc84c0975aa43625b31132` |
| Onyx network | `onyx-1` |
| Onyx `node_info.version` | `v1.0.0-rc.0` (protocol version reported by `/status`) |
| Production namespace | `g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve` (alias `realmpin`) |
| Production grace | `120` blocks (build option, default v1) |

The module paths in `gno/*/gnomod.toml` use the address-based public namespace
above. The local probe under `fixtures/local/probe/` is local-only and is not a
production package path.

No transaction was signed for Onyx in this stage. A read-only status check on
2026-12-07 returned network `onyx-1`, protocol version `v1.0.0-rc.0`, and block
height `1685278`. A read-only balance query for the public namespace address
returned `100000000ugnot` with account number `6039`, sequence `0`, and no public
key, so no transaction has been sent from it. The faucet requires hCaptcha; the
funds were supplied by the project owner.

## Workspace

```text
gnowork.toml                 intentionally empty (valid for this release)
gno/
  codec/                     gno.land/p/<public-namespace>/seasoncodec/v1
  results/                   gno.land/r/<public-namespace>/seasonresults/v1
  qualification/             gno.land/r/<public-namespace>/seasonqualification/v1
tools/
  install_gno.sh             pinned release installer with checksum checks
  smoke_local.sh             fresh gnodev + two-signer deployment smoke test
  localnode.py               shared synthetic gnodev harness
  results_local.py           results lifecycle runner
  archive_local.py           archive CLI runner
  qualification_local.py     qualification runner with optional GnoWeb
  seasonarchive.py           export, receipt, verify, and claim-args CLI
fixtures/local/probe/        local MsgAddPackage deployer probe
```

Each package has a `gnomod.toml` with `gno = "0.9"` and a `doc.gno` package
declaration.

## Toolchain install

Requirements: Linux x86_64, `bash`, `curl`, `sha256sum`, `tar`, and Python 3 for
the smoke test. Go is not required.

```bash
./tools/install_gno.sh
```

The installer downloads the pinned release binaries and source tarball outside
the repository, verifies these SHA-256 values, and creates
`${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1/bin`:

| Artifact | SHA-256 |
| --- | --- |
| `gno_linux_amd64` | `88d7064a54eb1e177b6c369f3a09e1f02c8cae331a147d596092917f5c0b5b60` |
| `gnokey_linux_amd64` | `249586f30681e39d9703a3b735b27e10dc3167e25d8dc5cd4663ae55736e6142` |
| `gnodev_linux_amd64` | `8298463fe4cdea821d0377239c280eef352867d4522d4a147523006460a6a5b1` |
| source commit tarball | `78568ef3e0da7fd19aa72eac9307d2c0466ad75a7fbdebdd4f5c086dadb32767` |

The source tree is the pinned `GNOROOT`:

```bash
export GNOROOT="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1/gno-296f29ac3a70e2110bdc84c0975aa43625b31132"
export PATH="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1/bin:$PATH"
gno version       # gno version: v1.8.1-rc.1
gnokey version    # gnokey version: v1.8.1-rc.1
```

`gnodev` has no version subcommand in this release; it is installed from the same
verified release.

## Local smoke test

```bash
./tools/smoke_local.sh
```

The script:

1. creates two temporary synthetic keys (`operator-a`, `operator-b`) without
   printing their mnemonics;
2. runs `gno test ./gno/...`;
3. starts a fresh `gnodev` state with RPC on loopback `127.0.0.1:26657`, chain ID
   `dev`, and no web listener;
4. deploys `fixtures/local/probe` once for each signer under that signer's own
   address namespace;
5. reads `Render("")` from both deployments and fails if the recorded deployer
   differs from the signer;
6. stops `gnodev` and deletes the temporary keyring on exit.

Use another loopback port if `26657` is busy:

```bash
GNO_RPC=127.0.0.1:26658 ./tools/smoke_local.sh
```

Only public addresses, package paths, and transaction hashes are printed. The
keyring lives in a temporary directory and is removed by the exit trap.

## Recorded local evidence

Run date: 2026-12-07. This is local `gnodev` state, not Onyx state. The keyring
and in-memory chain were deleted after the run.

| Item | Value |
| --- | --- |
| Toolchain | `gno`, `gnokey`, `gnodev` from `v1.8.1-rc.1` at commit `296f29ac3a70e2110bdc84c0975aa43625b31132` |
| RPC | `127.0.0.1:26657` |
| Chain ID | `dev` |
| `node_info.version` | `v1.0.0-rc.0` |
| `gno test` | `./gno/codec`, `./gno/results`, `./gno/qualification`: no test files, pass |

| Signer | Public address | Package path | Tx hash (base64) | Tx hash (hex) | Gas used |
| --- | --- | --- | --- | --- | ---: |
| `operator-a` | `g1w8n9kaemw5ek72pa85zt46y8ujdy9fegvuhyez` | `gno.land/r/g1w8n9kaemw5ek72pa85zt46y8ujdy9fegvuhyez/seasonprobe/v1` | `dtrWyQD2a3g+BIzMQNOFdiqtHhD3Pje7rlJgCMPrbc4=` | `76dad6c900f66b783e048ccc40d385762aad1e10f73e37bbae526008c3eb6dce` | 3307221 |
| `operator-b` | `g12tzykwvm0kl2uqqmwwzhzc7kgy9ehgr4wxqwjh` | `gno.land/r/g12tzykwvm0kl2uqqmwwzhzc7kgy9ehgr4wxqwjh/seasonprobe/v1` | `W5ccccGiGbxyrrEQcuWokae8TAt2vegO+q5eSb5l6G0=` | `5b971c71c1a219bc72aeb11072e5a891a7bc4c0b76bde80efaae5e49be65e86d` | 3307176 |

Both queries returned `deployer=<signer address>` for the matching signer. Each
deployment reported a `3792`-byte storage delta and `1379200ugnot` total local
transaction cost. These values are local fixture measurements.

## Read-only checks

```bash
# Onyx protocol status; no keys or transactions
curl -fsS https://rpc.onyx.testnets.gno.land/status

# Public namespace balance; no keys or transactions
gnokey query bank/balances/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve \
  --remote https://rpc.onyx.testnets.gno.land:443

# Workspace tests
export GNOROOT="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1/gno-296f29ac3a70e2110bdc84c0975aa43625b31132"
export PATH="${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1/bin:$PATH"
gno test ./gno/...
gno list ./...
```

## Deploy on Onyx

This is a manual procedure for the project owner, who holds the `realmpin`
signer key. No transaction has been signed in this stage: the packages are still
waiting for the signing and activation process.

| Item | Value |
| --- | --- |
| RPC | `https://rpc.onyx.testnets.gno.land:443` |
| Chain ID | `onyx-1` |
| Signer | `realmpin` |
| Namespace | `g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve` |

Deploy in dependency order: `gno/codec` -> `gno/results` -> `gno/qualification`.

From the Git root, copy each module's production files (`gnomod.toml` and its
non-test `*.gno` files) into a temporary package directory, and read the module
path from `gnomod.toml`. Do not change the production path.

```bash
RPC="https://rpc.onyx.testnets.gno.land:443"
PKG="gno/codec" # then gno/results, then gno/qualification
PKG_DIR="$(mktemp -d)"
cp "$PKG/gnomod.toml" "$PKG_DIR/"
find "$PKG" -maxdepth 1 -name '*.gno' ! -name '*_test.gno' -exec cp {} "$PKG_DIR/" \;
PKG_PATH="$(sed -n 's/^module *= *"\(.*\)"/\1/p' "$PKG_DIR/gnomod.toml")"
```

Start with a dry run using these caps as the initial limit, and verify the
`INFO` gas and fee lines plus the `EVENTS` `fee_delta` and `deposit` entries:

```bash
gnokey maketx addpkg -remote "$RPC" -chainid onyx-1 -broadcast -simulate only \
  -pkgpath "$PKG_PATH" -pkgdir "$PKG_DIR" \
  -gas-wanted 100000000 -gas-fee 100000ugnot -max-deposit 5000000ugnot \
  realmpin
```

After choosing sufficient caps, the owner repeats the command with
`-simulate test` in place of `-simulate only`. Do not retry an ambiguous result
before checking the transaction hash or status.

Before moving to the next module, wait for the exact path on
<https://gpas.onyx.testnets.gno.land/> and check the deployed file:

```bash
gnokey query vm/qfile --remote "$RPC" --data "$PKG_PATH"
```

Package pages, still waiting for signing and activation:

- <https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1>
- <https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonqualification/v1>

No password was entered and no real deployment was executed while preparing
this section.

## Saving a receipt and claiming

A sealed round keeps its match list only until it is pruned. Save the manifest
and a receipt before that happens. These commands are exercised by
`tools/qualification_local.py` and `tools/tests/test_archive.py` against a local
`gnodev`.

For the manual commands, set these values for the target deployment first:

```bash
RPC="http://127.0.0.1:26657"
CHAIN_ID="dev"
PRODUCER="gno.land/r/<namespace>/seasonresults/v1"
QUALIFICATION="gno.land/r/<namespace>/seasonqualification/v1"
PLAYER_KEY="<player-key>"
RECORD="<record-hex>"
PROOF="<proof-hex>" # empty for a single-leaf proof; always pass it quoted
```

1. Export the sealed round and keep the manifest offline:

   ```bash
   python3 tools/seasonarchive.py export \
     --rpc "$RPC" --chain-id "$CHAIN_ID" \
     --producer "$PRODUCER" \
     --epoch 1 --out manifest.json
   ```

2. Build a receipt from the saved manifest copy (no RPC):

   ```bash
   python3 tools/seasonarchive.py receipt \
     --manifest manifest.json --ordinal 0 --out receipt-0.json
   ```

3. Check the receipt against producer metadata while the RPC is available:

   ```bash
   python3 tools/seasonarchive.py verify \
     --receipt receipt-0.json --rpc "$RPC" \
     --chain-id "$CHAIN_ID" --producer "$PRODUCER"
   ```

4. Print the `Claim` arguments. This runs offline and checks the receipt domain:

   ```bash
   python3 tools/seasonarchive.py claim-args \
     --receipt receipt-0.json --chain-id "$CHAIN_ID" \
     --producer "$PRODUCER"
   ```

   The output includes `destination: 2`, `winner: g1...`, and
   `args_json: ["1","0","<record>","<proof>"]`.

5. Send `Claim` with gnokey, passing the four `args_json` values in order:

   ```bash
   gnokey maketx call \
     -pkgpath "$QUALIFICATION" \
     -func Claim \
     -args 1 -args 0 -args "$RECORD" -args "$PROOF" \
     -gas-wanted 100000000 -gas-fee 1000000ugnot -max-deposit 100000000ugnot \
     -chainid "$CHAIN_ID" -remote "$RPC" -broadcast \
     "$PLAYER_KEY"
   ```

To inspect the pages on a phone-sized viewport, run the qualification fixture
with a loopback web port:

```bash
python3 tools/qualification_local.py --web-port 8080
```

After its checks it prints the tested URLs for an open round, a pruned epoch,
and a qualified player, then keeps `gnodev` and GnoWeb running until Ctrl+C.
This preview populates and claims its own fixture, so it does not need the
manual variables above. The qualified page has the form
`http://127.0.0.1:8080/r/<namespace>/seasonqualification/v1:round/2/<player-address>`.

## Independent audit

1. Check `tools/install_gno.sh` pins against the release `CHECKSUMS.txt` and the
   Onyx upgrade ledger, then run it in a clean cache.
2. Run `./tools/smoke_local.sh` and confirm the two printed `queried_deployer`
   values equal their signer addresses and that the final line is `smoke: PASS`.
3. Confirm no listener remains on the selected RPC port and no key material
   appears in `git status`, tracked files, or the smoke output.
4. Re-run `gno test ./gno/...` and `gno list ./...` with the pinned `GNOROOT`.
5. Verify the only Onyx interaction is read-only status/balance queries; no
   Onyx transaction is signed in this stage.
