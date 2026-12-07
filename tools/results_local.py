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

import base64
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import seasoncodec as codec  # noqa: E402

VERSION = "v1.8.1-rc.1"
COMMIT = "296f29ac3a70e2110bdc84c0975aa43625b31132"
LOCAL_GRACE = 6
CHAIN_ID = "season-results"
PLAYER_A = "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
PLAYER_B = "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj"
DIGEST = "89" * 32


def resolve_toolchain():
    default = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "seasonledger"
    cache = Path(os.environ.get("GNO_CACHE_ROOT", default / f"gno-{VERSION}"))
    gnoroot = cache / f"gno-{COMMIT}"
    for name in ("gno", "gnokey", "gnodev"):
        binary = cache / "bin" / name
        if not os.access(binary, os.X_OK):
            raise SystemExit(f"missing pinned {name} at {binary}; run tools/install_gno.sh")
    if not (gnoroot / "gnovm/stdlibs/errors/errors.gno").is_file():
        raise SystemExit(f"missing pinned GNOROOT at {gnoroot}; run tools/install_gno.sh")
    return cache, gnoroot


def source_namespace():
    text = (ROOT / "gno/results/gnomod.toml").read_text()
    module = re.search(r'^module = "([^"]+)"', text, re.MULTILINE).group(1)
    return module.split("/")[2]


def redact(text):
    text = re.sub(r'("mnemonic"\s*:\s*")[^"]*"', r'\1<redacted>"', text)
    return re.sub(r'(mnemonic=")[^"]*"', r'\1<redacted>"', text)


def run(work):
    cache, gnoroot = resolve_toolchain()
    env = dict(os.environ, GNOROOT=str(gnoroot))
    cli = str(cache / "bin/gnokey")
    namespace = source_namespace()

    workspace = work / "workspace"
    workspace.mkdir()
    (workspace / "gnowork.toml").touch()
    keys = work / "keys"
    keys.mkdir()
    password = secrets.token_urlsafe(24)  # disposable loopback keyring only

    def keycmd(args, *, signed=False, check=True):
        return subprocess.run(
            [cli, *args], env=env, cwd=work, check=check, text=True,
            input=password + "\n" if signed else "", capture_output=True, timeout=60,
        )

    for role in ("operator", "outside"):
        subprocess.run(
            [cli, "add", "-home", str(keys), "-nobackup", "-insecure-password-stdin", role],
            env=env, cwd=work, input=(password + "\n") * 2, text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=20,
        )
    listing = keycmd(["list", "-home", str(keys)]).stdout
    accounts = {
        role: re.search(
            r"g1[0-9a-z]{38}",
            next(line for line in listing.splitlines() if re.search(r"\b" + role + r"\b", line)),
        ).group()
        for role in ("operator", "outside")
    }
    assert accounts["operator"] != accounts["outside"]

    balances = work / "balances"
    balances.write_text("".join(f"{a}=1000000000ugnot\n" for a in accounts.values()))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    remote = f"http://127.0.0.1:{port}"

    codec_path = f"gno.land/p/{accounts['operator']}/seasoncodec/v1"
    producer = f"gno.land/r/{accounts['operator']}/seasonresults/v1"
    proxy = f"gno.land/r/{accounts['operator']}/seasonproxy/v1"

    for module in ("codec", "results"):
        pkg = work / module
        pkg.mkdir()
        for path in (ROOT / "gno" / module).iterdir():
            if path.name == "gnomod.toml" or (
                path.suffix == ".gno" and not path.name.endswith("_test.gno")
            ):
                text = path.read_text().replace(namespace, accounts["operator"])
                if module == "results":
                    text = text.replace(
                        "DefaultGraceBlocks = int64(120)",
                        f"DefaultGraceBlocks = int64({LOCAL_GRACE})",
                    )
                (pkg / path.name).write_text(text)

    proxy_dir = work / "proxy"
    proxy_dir.mkdir()
    for path in (ROOT / "fixtures/local/proxy").iterdir():
        text = path.read_text().replace(namespace, accounts["operator"])
        text = text.replace("gno.land/r/dev/", f"gno.land/r/{accounts['operator']}/")
        (proxy_dir / path.name).write_text(text)

    node_log = (work / "node.log").open("w")
    node = subprocess.Popen(
        [
            str(cache / "bin/gnodev"), "local", "-root", str(gnoroot),
            "-C", str(workspace), "-home", str(keys), "-chain-id", CHAIN_ID,
            "-node-rpc-listener", f"127.0.0.1:{port}", "-balance-file", str(balances),
            "-no-web", "-no-watch", "-empty-blocks",
        ],
        env=env, cwd=work, stdout=node_log, stderr=subprocess.STDOUT,
    )

    def request(method, fields=None):
        url = remote + "/" + method
        if fields:
            url += "?" + urllib.parse.urlencode(fields)
        with urllib.request.urlopen(url, timeout=5) as response:
            body = json.load(response)
        return body.get("result", body)

    def read(expression):
        result = request(
            "abci_query",
            {"path": json.dumps("vm/qeval_json"),
             "data": "0x" + f"{producer}.{expression}".encode().hex()},
        )["response"]
        base = result.get("ResponseBase", result)
        assert not base.get("Error"), base.get("Error")
        value, = json.loads(base64.b64decode(base["Data"]))["results"]
        assert value["V"]["@type"] == "/gno.StringValue", value
        return json.loads(value["V"]["value"])

    def tx(subcommand, args, role="operator", success=True, simulate="test"):
        out = keycmd(
            [
                "maketx", subcommand, "-home", str(keys), "-insecure-password-stdin",
                "-broadcast", "-remote", remote, "-chainid", CHAIN_ID,
                "-gas-wanted", "100000000", "-gas-fee", "1000000ugnot",
                "-max-deposit", "100000000ugnot", "-simulate", simulate, *args, role,
            ],
            signed=True, check=False,
        )
        output = out.stdout + out.stderr
        if success:
            assert out.returncode == 0 and "TX HASH:" in out.stdout, (
                subcommand, args, output[-1200:],
            )
        else:
            assert out.returncode != 0, (subcommand, args, output[-1200:])
        return output

    def call(name, *args, role="operator", success=True, send=None, simulate="test", path=None):
        fields = ["-pkgpath", path or producer, "-func", name]
        if send:
            fields += ["-send", send]
        for value in args:
            fields += ["-args", str(value)]
        return tx("call", fields, role=role, success=success, simulate=simulate)

    def account_ready(address):
        try:
            result = request(
                "abci_query",
                {"path": json.dumps("auth/accounts/" + address)},
            )["response"]
            base = result.get("ResponseBase", result)
            if base.get("Error") or not base.get("Data"):
                return False
            return base64.b64decode(base["Data"]) not in (b"", b"null")
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    def node_ready():
        try:
            status = request("status")
            if status["node_info"]["network"] != CHAIN_ID:
                return False
            height = int(status["sync_info"]["latest_block_height"])
            if height < 1:
                return False
            return all(account_ready(accounts[role]) for role in ("operator", "outside"))
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    try:
        height = 0
        for _ in range(120):
            assert node.poll() is None, "gnodev stopped before ready"
            if node_ready():
                height = int(request("status")["sync_info"]["latest_block_height"])
                break
            time.sleep(0.5)
        else:
            raise TimeoutError(
                "local RPC did not reach a committed height with initialized accounts"
            )
        print(f"ready: committed height={height}; auth accounts available", flush=True)

        tx("addpkg", ["-pkgpath", codec_path, "-pkgdir", str(work / "codec")])
        tx("addpkg", ["-pkgpath", producer, "-pkgdir", str(work / "results")])
        tx("addpkg", ["-pkgpath", proxy, "-pkgdir", str(proxy_dir)])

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
        while int(request("status")["sync_info"]["latest_block_height"]) < target:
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
    finally:
        node.terminate()
        try:
            node.wait(timeout=8)
        except subprocess.TimeoutExpired:
            node.kill()
            node.wait()
        node_log.close()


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
