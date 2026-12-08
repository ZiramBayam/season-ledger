"""Local integration runner for the Season Ledger archive CLI.

Starts a fresh gnodev, deploys the pinned codec and results packages, appends a
32-record fixture, seals it, then exercises tools/seasonarchive.py end to end:

  - export through the live RPC and verify root/digest of the live file
  - verify the same root/digest from an independent manifest copy
  - build a receipt in a separate process with no RPC arguments or endpoints
  - confirm the exported digest, prune, and keep metadata after payload release
  - verify the receipt against trusted metadata after prune

Only synthetic loopback keys are used. Passwords and mnemonics are never
printed. No Onyx transaction is signed.
"""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import seasonarchive as archive  # noqa: E402
import seasoncodec as codec  # noqa: E402
from localnode import LocalNode  # noqa: E402
import results_local  # noqa: E402

CHAIN_ID = "season-archive"
LOCAL_GRACE = results_local.LOCAL_GRACE
PLAYER_A = results_local.PLAYER_A
PLAYER_B = results_local.PLAYER_B
ORDINAL = 17
SCRIPT = ROOT / "tools" / "seasonarchive.py"


def cli(args, *, env, cwd):
    command = [sys.executable, "-E", "-s", str(SCRIPT), *args]
    completed = subprocess.run(
        command, cwd=cwd, env=env, text=True, capture_output=True, timeout=120
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "archive CLI failed: "
            + " ".join(args)
            + "\n"
            + completed.stdout
            + completed.stderr
        )
    return completed


def run(work):
    node = LocalNode(work, CHAIN_ID, ("operator",))
    operator = node.accounts["operator"]
    env = node.env
    codec_path = f"gno.land/p/{operator}/seasoncodec/v1"
    producer = f"gno.land/r/{operator}/seasonresults/v1"

    codec_pkg = node.stage_module("codec", operator)
    results_pkg = node.stage_module("results", operator, grace=LOCAL_GRACE)

    with node:
        print(f"ready: height={node.latest_height()} chain={CHAIN_ID}", flush=True)

        node.addpkg(codec_path, codec_pkg)
        node.addpkg(producer, results_pkg)

        def call(name, *args, success=True, simulate="test"):
            return node.call(
                producer, name, *args, role="operator", success=success, simulate=simulate
            )

        call("Open")
        for index in range(32):
            call(
                "Append",
                1,
                f"audit-{index:02d}-" + "x" * 23,
                PLAYER_A,
                PLAYER_B,
                index % 3 + 1,
            )
        call("Seal", 1)

        client = archive.Archive(
            archive.RpcClient(node.remote, retries=4, timeout=5), CHAIN_ID, producer
        )

        sealed = client.epoch_meta(1)
        assert sealed.status == "sealed" and sealed.count == 32, sealed

        manifest_path = work / "manifest.json"
        export = cli(
            [
                "export",
                "--rpc",
                node.remote,
                "--chain-id",
                CHAIN_ID,
                "--producer",
                producer,
                "--epoch",
                "1",
                "--out",
                str(manifest_path),
            ],
            env=env,
            cwd=work,
        )
        manifest_data = manifest_path.read_bytes()
        manifest = codec.parse_manifest_json(manifest_data.decode("utf-8"))
        digest = hashlib.sha256(manifest_data).hexdigest()
        assert manifest["root"] == sealed.root
        assert manifest["count"] == 32
        assert codec.canonical_manifest_bytes(
            {
                "chain_id": manifest["chain_id"],
                "count": manifest["count"],
                "epoch": str(manifest["epoch"]),
                "format": manifest["format"],
                "producer": manifest["producer"],
                "records": manifest["records"],
                "root": manifest["root"],
            }
        ) == manifest_data
        assert f"digest: {digest}" in export.stdout
        print(
            f"export: root={manifest['root']} digest={digest} count={manifest['count']}",
            flush=True,
        )

        copy_path = work / "manifest-copy.json"
        shutil.copyfile(manifest_path, copy_path)
        copy_data = copy_path.read_bytes()
        copy_manifest = codec.parse_manifest_json(copy_data.decode("utf-8"))
        assert copy_manifest == manifest
        assert hashlib.sha256(copy_data).hexdigest() == digest
        print("manifest: live file and independent copy share root and digest", flush=True)

        receipt_path = work / "receipt.json"
        offline_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(work),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        }
        cli(
            [
                "receipt",
                "--manifest",
                str(copy_path),
                "--ordinal",
                str(ORDINAL),
                "--out",
                str(receipt_path),
            ],
            env=offline_env,
            cwd=work,
        )
        receipt = codec.parse_receipt_json(receipt_path.read_text())
        assert receipt["chain_id"] == CHAIN_ID
        assert receipt["producer"] == producer
        assert receipt["epoch"] == 1 and receipt["ordinal"] == ORDINAL
        assert receipt["record"] == manifest["records"][ORDINAL]
        assert codec.verify_record_proof(
            bytes.fromhex(manifest["root"]),
            receipt["_record_bytes"],
            ORDINAL,
            32,
            receipt["_proof_bytes"],
        )
        print(
            f"receipt: offline process generated ordinal={ORDINAL} "
            f"proof_bytes={len(receipt['_proof_bytes'])}",
            flush=True,
        )

        before = client.epoch_meta(1)
        verify_before = cli(
            [
                "verify",
                "--receipt",
                str(receipt_path),
                "--rpc",
                node.remote,
                "--chain-id",
                CHAIN_ID,
                "--producer",
                producer,
            ],
            env=env,
            cwd=work,
        )
        assert "status: valid" in verify_before.stdout
        assert "epoch_status: sealed" in verify_before.stdout

        call("ConfirmExport", 1, before.root, digest)
        confirmed = client.epoch_meta(1)
        assert confirmed.manifest_digest == digest
        print("confirm: exported digest accepted by producer", flush=True)

        deadline = time.time() + 90
        while node.latest_height() < before.prune_after:
            assert time.time() < deadline, "prune height not reached"
            time.sleep(0.5)
        prune_output = call("Prune", 1)
        assert "EVENTS:" in prune_output
        after = client.epoch_meta(1)
        assert after.status == "pruned"
        assert after.root == before.root
        assert after.count == before.count
        assert after.manifest_digest == digest
        assert after.pruned_height >= after.prune_after
        assert client.records_page(after, 0, 16) == []
        print(
            f"prune: status={after.status} root/count/digest preserved "
            f"pruned_height={after.pruned_height}",
            flush=True,
        )

        verify_after = cli(
            [
                "verify",
                "--receipt",
                str(receipt_path),
                "--rpc",
                node.remote,
                "--chain-id",
                CHAIN_ID,
                "--producer",
                producer,
            ],
            env=env,
            cwd=work,
        )
        assert "status: valid" in verify_after.stdout
        assert "epoch_status: pruned" in verify_after.stdout
        print("verify: receipt valid against pruned metadata", flush=True)
        print("archive runner: PASS", flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix="seasonledger-archive-") as directory:
        work = Path(directory)
        try:
            run(work)
        except Exception:
            log = work / "node.log"
            if log.exists():
                print("---- gnodev log tail ----", file=sys.stderr)
                print(
                    results_local.redact(
                        "\n".join(log.read_text(errors="replace").splitlines()[-40:])
                    ),
                    file=sys.stderr,
                )
            raise


if __name__ == "__main__":
    main()
