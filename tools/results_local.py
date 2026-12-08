"""Reproducible local results runner for Season Ledger stage 3.

Runs a fresh gnodev on loopback, deploys the pinned codec and results packages
from this checkout, then exercises authorization, a 32-record seal, independent
root recomputation, export confirmation, and prune. The proxy fixture proves
that a code realm cannot reach the direct-user mutators.

Only synthetic loopback keys are used. Their disposable password and any
mnemonic in the node log are never printed. No Onyx transaction is signed.

Environment:
  GNO_CACHE_ROOT  pin cache for v1.8.1-rc.1
                  (default: ${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1)
"""

from pathlib import Path
import re
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import seasoncodec as codec  # noqa: E402
from localnode import (  # noqa: E402
    COMMIT,
    VERSION,
    LocalNode,
    redact,
    resolve_toolchain,
    source_namespace,
)

LOCAL_GRACE = 6
CHAIN_ID = "season-results"
PLAYER_A = "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
PLAYER_B = "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj"
DIGEST = "89" * 32


def run(work):
    node = LocalNode(work, CHAIN_ID, ("operator", "outside"))
    operator = node.accounts["operator"]
    codec_path = f"gno.land/p/{operator}/seasoncodec/v1"
    producer = f"gno.land/r/{operator}/seasonresults/v1"
    proxy = f"gno.land/r/{operator}/seasonproxy/v1"

    codec_pkg = node.stage_module("codec", operator)
    results_pkg = node.stage_module("results", operator, grace=LOCAL_GRACE)
    proxy_pkg = node.stage_tree(
        ROOT / "fixtures/local/proxy",
        "proxy",
        {
            node.namespace: operator,
            "gno.land/r/dev/": f"gno.land/r/{operator}/",
        },
    )

    with node:
        print(f"ready: committed height={node.latest_height()}; auth accounts available", flush=True)

        node.addpkg(codec_path, codec_pkg)
        node.addpkg(producer, results_pkg)
        node.addpkg(proxy, proxy_pkg)

        def read(expression):
            return node.read_json(f"{producer}.{expression}")

        def call(name, *args, role="operator", success=True, send=None, simulate="test", path=None):
            return node.call(
                path or producer, name, *args, role=role, success=success,
                send=send, simulate=simulate,
            )

        assert read("EpochJSON(99)") is None
        call("Open", role="outside", success=False)
        attached = call("Open", success=False, send="10ugnot", simulate="skip")
        assert "coin attachment is not accepted" in attached, attached[-1200:]
        crossed = call("AttemptOpen", path=proxy, success=False, simulate="skip")
        assert "operator must be called directly" in crossed, crossed[-1200:]
        assert read("EpochJSON(1)") is None
        print("auth: outside, cross-realm proxy, and attached coin rejected; state unchanged", flush=True)

        call("Open")
        call("Seal", 1, success=False)
        for i in range(32):
            args = (1, f"audit-{i:02d}-" + "x" * 23, PLAYER_A, PLAYER_B, i % 3 + 1)
            call("Append", *args)
            if i == 0:
                call("Append", *args, success=False)
        call("Append", 1, "audit-33", PLAYER_A, PLAYER_B, 1, success=False)
        call("Seal", 1)

        before = read("EpochJSON(1)")
        first = read("RecordsJSON(1,0,16)")
        second = read("RecordsJSON(1,16,16)")
        for page, offset in ((first, 0), (second, 16)):
            assert set(page) == {"status", "offset", "records"}, page
            assert page["status"] == "sealed" and page["offset"] == offset, page
        rows = first["records"] + second["records"]
        assert before["count"] == len(rows) == 32
        assert before["root"] == codec.compute_root([bytes.fromhex(row) for row in rows]).hex()
        print(f"seal: 32-record root independently recomputed ({before['root']})", flush=True)

        call("Prune", 1, success=False)
        call("ConfirmExport", 1, before["root"], DIGEST)
        call("ConfirmExport", 1, before["root"], DIGEST)
        call("ConfirmExport", 1, before["root"], "98" * 32, success=False)
        target = int(before["prune_after"])
        assert target - int(before["sealed_height"]) == LOCAL_GRACE
        deadline = time.time() + 90
        while node.latest_height() < target:
            assert time.time() < deadline, "prune height not reached"
            time.sleep(0.5)
        prune_output = call("Prune", 1)
        unlock = next(
            (line for line in prune_output.splitlines() if line.startswith("EVENTS:")), "",
        )
        assert unlock, prune_output[-1200:]
        assert re.search(r'"bytes_delta":\s*-\d+', unlock), unlock
        assert re.search(r'"fee_refund":\s*\{', unlock), unlock
        assert re.search(r'"refund_withheld":\s*(?:true|false)', unlock), unlock
        print(f"prune storage unlock: {unlock}", flush=True)

        after = read("EpochJSON(1)")
        assert after["status"] == "pruned" and after["root"] == before["root"]
        assert after["count"] == before["count"] and after["manifest_digest"] == DIGEST
        assert read("RecordsJSON(1,0,16)") == {
            "status": "pruned", "offset": 0, "records": [],
        }
        call("Prune", 1, success=False)
        print("prune: root, count, and digest preserved; payload released", flush=True)
        print("results runner: PASS", flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix="seasonledger-results-") as directory:
        work = Path(directory)
        try:
            run(work)
        except Exception:
            log = work / "node.log"
            if log.exists():
                print("---- gnodev log tail ----", file=sys.stderr)
                print(redact("\n".join(log.read_text(errors="replace").splitlines()[-40:])),
                      file=sys.stderr)
            raise


if __name__ == "__main__":
    main()
