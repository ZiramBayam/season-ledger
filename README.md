# Season Ledger

Season Ledger is a Gno-based match-result ledger. This repository contains the
Gno codec, results, and qualification packages plus the local tooling that
installs the pinned toolchain, archives round results, and runs the fixtures.

[Onyx demo video](https://github.com/ZiramBayam/season-ledger/releases/download/v1.0.0/season-ledger-onyx-demo.webm)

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

All three packages are deployed and active on Onyx, and smoke round 1 is
verified. The [Onyx measurements](#onyx-measurements) section records the
transaction heights, gas, fees, and storage deltas; raw evidence is archived
under `fixtures/onyx/epoch-1/`.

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
signer key. All three packages are deployed and active on Onyx; smoke round 1 is
verified.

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

Package pages:

- <https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1>
- <https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonqualification/v1>

| Package | Height | Gas used | Fee | Transaction |
| --- | ---: | ---: | ---: | --- |
| Codec | 1711483 | 16905222 | 18000ugnot | [`a2dc323b`](https://rpc.onyx.testnets.gno.land/tx?hash=0xa2dc323baaf1c8734a4fb8b925c2525454b4b7e0e1ab452c4663cdd0eba00306) |
| Results | 1711521 | 25201870 | 27000ugnot | [`933f436a`](https://rpc.onyx.testnets.gno.land/tx?hash=0x933f436ac6f81062a2c88521ed4005214e9877bb9e534076621ae500a35f93b5) |
| Qualification | 1711682 | 13127913 | 14000ugnot | [`3f184f91`](https://rpc.onyx.testnets.gno.land/tx?hash=0x3f184f919c2c59f174f22ac050caa1412518775bb50ba336d93f4cde3cc2a5b9) |

## Onyx smoke test

Manual smoke test after the three packages are deployed: open one round, append
one match, seal it, export and confirm the manifest, prune the epoch, and claim
the winner's receipt. Only the owner's local `gnokey` signs, and the password is
typed at the prompt; never put a password, mnemonic, or key in a script, log, or
this repository.

`EPOCH=1` assumes a fresh producer with no earlier epochs. Keep the `$OPERATOR`,
`$PLAYER_A`, and `$PLAYER_B` addresses distinct: `realmpin` operates, and
`PLAYER_A` wins the appended match (`outcome=1`). `PLAYER_KEY` is the local
`gnokey` alias for `PLAYER_A`. Run every transaction twice: first with
`MODE=only`, review the `INFO` gas/fee lines and `EVENTS`, raise the caps if
needed, then set `MODE=test` to broadcast manually. Set `MODE=only` again before
each new transaction, and keep every `TX HASH` and raw `EVENTS` output.

1. Configure the shell and the call wrapper. The caps are starting limits:

   ```bash
   RPC="https://rpc.onyx.testnets.gno.land:443"
   NAMESPACE="g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve"
   WEB_BASE="https://onyx.testnets.gno.land/r/$NAMESPACE"
   PRODUCER="gno.land/r/$NAMESPACE/seasonresults/v1"
   QUALIFICATION="gno.land/r/$NAMESPACE/seasonqualification/v1"
   OPERATOR="realmpin"
   EPOCH=1
   PLAYER_A="<player-a address>"
   PLAYER_B="<player-b address>"
   PLAYER_KEY="<gnokey key name for PLAYER_A>"

   MODE=only
   GAS_WANTED=100000000
   GAS_FEE=1000000ugnot
   MAX_DEPOSIT=100000000ugnot

   onyx_call() {
     local realm="$1" method="$2" signer="$3"
     shift 3
     gnokey maketx call -remote "$RPC" -chainid onyx-1 -broadcast -simulate "$MODE" \
       -gas-wanted "$GAS_WANTED" -gas-fee "$GAS_FEE" -max-deposit "$MAX_DEPOSIT" \
       -pkgpath "$realm" -func "$method" "$@" "$signer"
   }
   ```

2. Open, append, and seal:

   ```bash
   onyx_call "$PRODUCER" Open "$OPERATOR"
   onyx_call "$PRODUCER" Append "$OPERATOR" \
     -args "$EPOCH" -args smoke-01 \
     -args "$PLAYER_A" -args "$PLAYER_B" -args 1
   ```

   Before sealing, check that `RecordsJSON` and the producer page on GnoWeb
   show exactly one record with `smoke-01`, both player addresses, and outcome
   `1`. Do not retry an ambiguous `Append`; wait until its transaction is
   indexed or it matches a known result.

   ```bash
   gnokey query vm/qeval_json --remote "$RPC" --data "$PRODUCER.RecordsJSON($EPOCH,0,16)"
   printf '%s\n' "$WEB_BASE/seasonresults/v1:epoch/$EPOCH"
   onyx_call "$PRODUCER" Seal "$OPERATOR" -args "$EPOCH"
   gnokey query vm/qeval_json --remote "$RPC" --data "$PRODUCER.EpochJSON($EPOCH)"
   ```

3. Export, confirm, and prune:

   ```bash
   python3 tools/seasonarchive.py export \
     --rpc "$RPC" --chain-id onyx-1 --producer "$PRODUCER" \
     --epoch "$EPOCH" --out manifest.json
   cp manifest.json mirror.json
   cmp manifest.json mirror.json
   sha256sum manifest.json mirror.json
   ROOT="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["root"])' mirror.json)"
   DIGEST="$(sha256sum mirror.json | cut -d' ' -f1)"
   ```

   `ROOT` comes from the manifest and `DIGEST` is the SHA-256 of its exact
   bytes; both must match the root and digest printed by `export`. Build the
   receipt offline from the mirror copy, then confirm the export:

   ```bash
   python3 tools/seasonarchive.py receipt \
     --manifest mirror.json --ordinal 0 --out receipt-0.json
   onyx_call "$PRODUCER" ConfirmExport "$OPERATOR" \
     -args "$EPOCH" -args "$ROOT" -args "$DIGEST"
   ```

   Wait until the height is at least `prune_after` (the sealed height plus the
   `120`-block grace). Read the height from `/status` and `prune_after` from
   `EpochJSON`:

   ```bash
   curl -fsS "$RPC/status" | python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["sync_info"]["latest_block_height"])'
   gnokey query vm/qeval_json --remote "$RPC" --data "$PRODUCER.EpochJSON($EPOCH)"
   ```

   Then prune and confirm that root, count, and digest are preserved while the
   records are empty:

   ```bash
   onyx_call "$PRODUCER" Prune "$OPERATOR" -args "$EPOCH"
   gnokey query vm/qeval_json --remote "$RPC" --data "$PRODUCER.EpochJSON($EPOCH)"
   gnokey query vm/qeval_json --remote "$RPC" --data "$PRODUCER.RecordsJSON($EPOCH,0,16)"
   ```

4. Verify and claim:

   ```bash
   python3 tools/seasonarchive.py verify \
     --rpc "$RPC" --chain-id onyx-1 --producer "$PRODUCER" \
     --receipt receipt-0.json
   python3 tools/seasonarchive.py claim-args \
     --chain-id onyx-1 --producer "$PRODUCER" --receipt receipt-0.json
   ```

   The output includes `destination: 2`, `winner: <PLAYER_A>`, and
   `args_json: ["1","0","<record>","<proof>"]`. Pass `RECORD` and `PROOF`
   quoted, including the empty proof of this single-leaf epoch, so `Claim`
   receives four explicit arguments:

   ```bash
   RECORD="<record from args_json>"
   PROOF=""
   onyx_call "$QUALIFICATION" Claim "$PLAYER_KEY" \
     -args "$EPOCH" -args 0 -args "$RECORD" -args "$PROOF"
   printf '%s\n' "$WEB_BASE/seasonqualification/v1:round/$((EPOCH + 1))/$PLAYER_A"
   ```

   Check the qualified player page printed above, where round `2` is
   `EPOCH + 1`, then repeat the same call with `MODE=only`; the replay must be
   rejected as already claimed.

   To read the raw transaction evidence, convert the base64 `TX HASH` to hex
   and query it:

   ```bash
   TX_HASH="<TX HASH from gnokey>"
   TX_HEX="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$TX_HASH")"
   curl -G --data-urlencode "hash=0x$TX_HEX" "$RPC/tx"
   ```

Smoke round 1 ran on Onyx with these steps. The measured heights, gas, fees, and
byte deltas are recorded under [Onyx measurements](#onyx-measurements).

## Onyx measurements

Round 1 contains one canonical record of 182 bytes. Each snapshot follows the
same round and record from append through prune. Producer totals sum storage
events from the first Open, excluding package deployment and the Qualification
realm. The event delta includes realm objects and metadata as well as payload.

| Results operation | Height | Gas used | Fee (ugnot) | Byte delta | Cumulative bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Open | 1711730 | 2505239 | 5000 | +1016 | 1016 |
| Append (before seal) | 1711787 | 6606356 | 9000 | +1061 | 2077 |
| Seal (after seal) | 1711822 | 4267472 | 7000 | +90 | 2167 |
| ConfirmExport | 1711854 | 4664478 | 7000 | +88 | 2255 |
| Prune (after prune) | 1711957 | 3184059 | 5000 | -1056 | 1199 |

Prune returned 105600 ugnot with `refund_withheld=false`. The caller gained
100600 ugnot after the transaction fee. Round 1 retained its root, record count
and manifest digest while `RecordsJSON` returned an empty list.

The separate Qualification claim at height 1713362 used 18565610 gas and paid a
25000 ugnot transaction fee plus a 15100 ugnot storage deposit for 151 added
bytes. The winner's pass is visible on [GnoWeb](https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonqualification/v1:round/2/g1dps4d2glg48g98dk34llkzp8y84yjfz5eqgmly).

[On-chain transaction evidence](fixtures/onyx/epoch-1/transactions.json) includes
the package paths, confirmed heights and hashes, gas, fees and raw events. Use
the hash with the `/tx` RPC query shown above. The archived [manifest](fixtures/onyx/epoch-1/manifest.json)
has SHA-256 `e2444943964b6396b76b66f568a752f7e0cab916ad2ebe77179201fa3d2ee69e`.

To reproduce the producer byte totals from the raw events and check both
receipts against Onyx, run from the project root.

```bash
python3 - <<'PY'
import json
from pathlib import Path

evidence = json.loads(Path("fixtures/onyx/epoch-1/transactions.json").read_bytes())
total = 0
for tx in evidence["transactions"]:
    if tx["package"] != evidence["producer"]:
        continue
    total += sum(int(event["bytes_delta"]) for event in tx["events"]
                 if event.get("pkg_path") == evidence["producer"] and "bytes_delta" in event)
    print(tx["message"], total)
PY
sha256sum fixtures/onyx/epoch-1/manifest.json

rpc=https://rpc.onyx.testnets.gno.land:443
producer=gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1
python3 tools/seasonarchive.py verify --rpc "$rpc" --chain-id onyx-1 \
  --producer "$producer" --receipt fixtures/onyx/epoch-1/receipt-0.json
python3 tools/seasonarchive.py verify --rpc "$rpc" --chain-id onyx-1 \
  --producer "$producer" --receipt fixtures/onyx/epoch-1/receipt-mutated.json
```

The original receipt returns `status: valid`. The altered receipt returns
`status: invalid` and exits with code 1.

### Backup round

Backup round 2 contains one canonical record, `backup-01`, from the same
producer. The live epoch page is
<https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1:epoch/2>.
Offline copies: [manifest](fixtures/onyx/epoch-2/manifest.json) and
[receipt 0](fixtures/onyx/epoch-2/receipt-0.json). The manifest SHA-256 is
`74c33e6fc48722c0d65a0575e1b74944395f851665a4b06a31999dfddab8f8c5`.

Prune was confirmed at height 1723933:
[`4c871664`](https://rpc.onyx.testnets.gno.land/tx?hash=0x4c87166418f0f7d7b62c77e7f7747cb25a921ecf3258c774634c377213ee778c)
(`4c87166418f0f7d7b62c77e7f7747cb25a921ecf3258c774634c377213ee778c`).

The receipt is for source epoch 2 and destination round 3. Its winner is
`sl-winner` at `g1dps4d2glg48g98dk34llkzp8y84yjfz5eqgmly`; it was unclaimed
when verified, and the owner must sign for that player. No claim is sent for
this backup round.

To verify the pruned receipt against `onyx-1`, run from the project root:

```bash
rpc=https://rpc.onyx.testnets.gno.land:443
producer=gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1
python3 tools/seasonarchive.py verify --rpc "$rpc" --chain-id onyx-1 \
  --producer "$producer" --receipt fixtures/onyx/epoch-2/receipt-0.json
```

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

## Receipt portal (web)

Run the read-only portal locally from the repository root:

```bash
python3 web/app.py
```

Then open:

- <http://127.0.0.1:8787/round/1> (pruned round 1, smoke-01)
- <http://127.0.0.1:8787/round/2> (pruned round 2, backup-01)

The portal pins `chain_id=onyx-1`, the production Results producer, and the Onyx RPC in `web/app.py`. It only reads on-chain state; it does not sign or broadcast transactions. Receipt files selected for verification are sent to the local portal for proof checking and are not stored or logged.

Reproduction checks:

```bash
# existing Python tests
python3 -m unittest discover -s tools/tests -p 'test_*.py'

# portal unit/HTTP tests (mocked RPC)
python3 -m unittest web.test_app -v

# live Onyx receipt verification (separate from mock checks; needs network access)
python3 tools/seasonarchive.py verify --rpc https://rpc.onyx.testnets.gno.land:443 \
  --chain-id onyx-1 \
  --producer gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1 \
  --receipt fixtures/onyx/epoch-1/receipt-0.json
python3 tools/seasonarchive.py verify --rpc https://rpc.onyx.testnets.gno.land:443 \
  --chain-id onyx-1 \
  --producer gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1 \
  --receipt fixtures/onyx/epoch-2/receipt-0.json
```

Manual browser flow (after starting the portal): open round 1, search `smoke-01`, download the receipt, then verify the downloaded file and the built-in valid/mutated examples. Repeat for `backup-01` on round 2. The mutated example should fail; valid examples/files should verify only when the pinned RPC is reachable.

## Independent audit

1. Check `tools/install_gno.sh` pins against the release `CHECKSUMS.txt` and the
   Onyx upgrade ledger, then run it in a clean cache.
2. Run `./tools/smoke_local.sh` and confirm the two printed `queried_deployer`
   values equal their signer addresses and that the final line is `smoke: PASS`.
3. Confirm no listener remains on the selected RPC port and no key material
   appears in `git status`, tracked files, or the smoke output.
4. Re-run `gno test ./gno/...` and `gno list ./...` with the pinned `GNOROOT`.
5. Verify the Onyx transactions and receipts against the recorded evidence in
   `fixtures/onyx/epoch-1/`; the measured results are under
   [Onyx measurements](#onyx-measurements).
