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

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import seasonarchive as archive  # noqa: E402
import seasoncodec as codec  # noqa: E402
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
    cache, gnoroot = results_local.resolve_toolchain()
    env = dict(os.environ, GNOROOT=str(gnoroot))
    gnokey = str(cache / "bin/gnokey")
    namespace = results_local.source_namespace()

    workspace = work / "workspace"
    workspace.mkdir()
    (workspace / "gnowork.toml").touch()
    keys = work / "keys"
    keys.mkdir()
    password = secrets.token_urlsafe(24)

    def keycmd(args, *, signed=False, check=True):
        return subprocess.run(
            [gnokey, *args],
            env=env,
            cwd=work,
            check=check,
            text=True,
            input=password + "\n" if signed else "",
            capture_output=True,
            timeout=60,
        )

    subprocess.run(
        [
            gnokey,
            "add",
            "-home",
            str(keys),
            "-nobackup",
            "-insecure-password-stdin",
            "operator",
        ],
        env=env,
        cwd=work,
        input=(password + "\n") * 2,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=20,
    )
    listing = keycmd(["list", "-home", str(keys)]).stdout
    operator = re.search(
        r"g1[0-9a-z]{38}",
        next(line for line in listing.splitlines() if re.search(r"\boperator\b", line)),
    ).group()

    balances = work / "balances"
    balances.write_text(f"{operator}=1000000000ugnot\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    remote = f"http://127.0.0.1:{port}"

    codec_path = f"gno.land/p/{operator}/seasoncodec/v1"
    producer = f"gno.land/r/{operator}/seasonresults/v1"

    for module in ("codec", "results"):
        package = work / module
        package.mkdir()
        for path in (ROOT / "gno" / module).iterdir():
            if path.name == "gnomod.toml" or (
                path.suffix == ".gno" and not path.name.endswith("_test.gno")
            ):
                text = path.read_text().replace(namespace, operator)
                if module == "results":
                    text = text.replace(
                        "DefaultGraceBlocks = int64(120)",
                        f"DefaultGraceBlocks = int64({LOCAL_GRACE})",
                    )
                (package / path.name).write_text(text)

    node_log = (work / "node.log").open("w")
    node = subprocess.Popen(
        [
            str(cache / "bin/gnodev"),
            "local",
            "-root",
            str(gnoroot),
            "-C",
            str(workspace),
            "-home",
            str(keys),
            "-chain-id",
            CHAIN_ID,
            "-node-rpc-listener",
            f"127.0.0.1:{port}",
            "-balance-file",
            str(balances),
            "-no-web",
            "-no-watch",
            "-empty-blocks",
        ],
        env=env,
        cwd=work,
        stdout=node_log,
        stderr=subprocess.STDOUT,
    )

    def request(method, fields=None):
        url = remote + "/" + method
        if fields:
            url += "?" + urllib.parse.urlencode(fields)
        with urllib.request.urlopen(url, timeout=5) as response:
            body = json.load(response)
        return body.get("result", body)

    def latest_height():
        return int(request("status")["sync_info"]["latest_block_height"])

    def account_ready(address):
        try:
            result = request(
                "abci_query", {"path": json.dumps("auth/accounts/" + address)}
            )["response"]
            base = result.get("ResponseBase", result)
            if base.get("Error") or not base.get("Data"):
                return False
            return base64.b64decode(base["Data"]) not in (b"", b"null")
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    def node_ready():
        try:
            if request("status")["node_info"]["network"] != CHAIN_ID:
                return False
            return latest_height() >= 1 and account_ready(operator)
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    def tx(subcommand, args, *, success=True, simulate="test"):
        completed = keycmd(
            [
                "maketx",
                subcommand,
                "-home",
                str(keys),
                "-insecure-password-stdin",
                "-broadcast",
                "-remote",
                remote,
                "-chainid",
                CHAIN_ID,
                "-gas-wanted",
                "100000000",
                "-gas-fee",
                "1000000ugnot",
                "-max-deposit",
                "100000000ugnot",
                "-simulate",
                simulate,
                *args,
                "operator",
            ],
            signed=True,
            check=False,
        )
        output = completed.stdout + completed.stderr
        if success:
            assert completed.returncode == 0 and "TX HASH:" in completed.stdout, (
                subcommand,
                args,
                output[-1200:],
            )
        else:
            assert completed.returncode != 0, (subcommand, args, output[-1200:])
        return output

    def call(name, *args, success=True, simulate="test"):
        fields = ["-pkgpath", producer, "-func", name]
        for value in args:
            fields += ["-args", str(value)]
        return tx("call", fields, success=success, simulate=simulate)

    client = archive.Archive(
        archive.RpcClient(remote, retries=4, timeout=5), CHAIN_ID, producer
    )

    try:
        for _ in range(120):
            assert node.poll() is None, "gnodev stopped before ready"
            if node_ready():
                break
            time.sleep(0.5)
        else:
            raise TimeoutError("local RPC did not become ready")
        print(f"ready: height={latest_height()} chain={CHAIN_ID}", flush=True)

        tx("addpkg", ["-pkgpath", codec_path, "-pkgdir", str(work / "codec")])
        tx("addpkg", ["-pkgpath", producer, "-pkgdir", str(work / "results")])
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

        sealed = client.epoch_meta(1)
        assert sealed.status == "sealed" and sealed.count == 32, sealed

        manifest_path = work / "manifest.json"
        export = cli(
            [
                "export",
                "--rpc",
                remote,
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
                remote,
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
        while latest_height() < before.prune_after:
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
                remote,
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
    finally:
        node.terminate()
        try:
            node.wait(timeout=8)
        except subprocess.TimeoutExpired:
            node.kill()
            node.wait()
        node_log.close()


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
