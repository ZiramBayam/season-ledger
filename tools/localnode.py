"""Shared synthetic gnodev harness for Season Ledger local runners.

Owns the disposable keyring, funded accounts, loopback listener, package
staging, transaction helpers, and read-only queries used by the results,
archive, and qualification integration runners. Only synthetic loopback keys
are created; mnemonics and passwords are never printed. No Onyx transaction is
signed.

Environment:
  GNO_CACHE_ROOT  pin cache for v1.8.1-rc.1
                  (default: ${XDG_CACHE_HOME:-$HOME/.cache}/seasonledger/gno-v1.8.1-rc.1)
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import time
import types
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
VERSION = "v1.8.1-rc.1"
COMMIT = "296f29ac3a70e2110bdc84c0975aa43625b31132"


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


class LocalNode:
    """One fresh loopback gnodev with disposable funded synthetic accounts."""

    def __init__(self, work, chain_id, roles, *, grace=None, web_port=None):
        self.work = Path(work)
        self.chain_id = chain_id
        self.roles = tuple(roles)
        self.grace = grace
        self.web_port = web_port
        self.cache, self.gnoroot = resolve_toolchain()
        self.env = dict(os.environ, GNOROOT=str(self.gnoroot))
        self.gnokey = str(self.cache / "bin" / "gnokey")
        self.namespace = source_namespace()
        self.password = secrets.token_urlsafe(24)

        self.workspace = self.work / "workspace"
        self.workspace.mkdir()
        (self.workspace / "gnowork.toml").touch()
        self.keys = self.work / "keys"
        self.keys.mkdir()
        self.accounts = {}
        self._add_keys()
        self.balances = self.work / "balances"
        self.balances.write_text(
            "".join(f"{account}=1000000000ugnot\n" for account in self.accounts.values())
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.remote = f"http://127.0.0.1:{self.port}"
        self._node = None
        self._log = None

    def _add_keys(self):
        for role in self.roles:
            subprocess.run(
                [self.gnokey, "add", "-home", str(self.keys), "-nobackup",
                 "-insecure-password-stdin", role],
                env=self.env, cwd=self.work, input=(self.password + "\n") * 2, text=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=20,
            )
        listing = self.keycmd(["list", "-home", str(self.keys)]).stdout
        for role in self.roles:
            line = next(
                line for line in listing.splitlines() if re.search(r"\b" + role + r"\b", line)
            )
            self.accounts[role] = re.search(r"g1[0-9a-z]{38}", line).group()
        if len(set(self.accounts.values())) != len(self.roles):
            raise RuntimeError("synthetic account addresses are not distinct")

    def keycmd(self, args, *, signed=False, check=True):
        return subprocess.run(
            [self.gnokey, *args], env=self.env, cwd=self.work, check=check, text=True,
            input=self.password + "\n" if signed else "", capture_output=True, timeout=60,
        )

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc):
        self.stop()
        return False

    def start(self):
        self._log = (self.work / "node.log").open("w")
        web = (
            ["-no-web"]
            if self.web_port is None
            else ["-web-home", "/", "-web-listener", f"127.0.0.1:{self.web_port}"]
        )
        try:
            self._node = subprocess.Popen(
                [
                    str(self.cache / "bin" / "gnodev"), "local", "-root", str(self.gnoroot),
                    "-C", str(self.workspace), "-home", str(self.keys), "-chain-id", self.chain_id,
                    "-node-rpc-listener", f"127.0.0.1:{self.port}",
                    "-balance-file", str(self.balances), "-no-watch", "-empty-blocks", *web,
                ],
                env=self.env, cwd=self.work, stdout=self._log, stderr=subprocess.STDOUT,
            )
        except Exception:
            self._log.close()
            self._log = None
            raise
        try:
            self.wait_ready()
        except Exception:
            self.stop()
            raise

    def stop(self):
        if self._node is not None:
            self._node.terminate()
            try:
                self._node.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self._node.kill()
                self._node.wait()
            self._node = None
        if self._log is not None:
            self._log.close()
            self._log = None

    def log_tail(self, lines=40):
        path = self.work / "node.log"
        if not path.exists():
            return ""
        return redact("\n".join(path.read_text(errors="replace").splitlines()[-lines:]))

    def request(self, method, fields=None):
        url = self.remote + "/" + method
        if fields:
            url += "?" + urllib.parse.urlencode(fields)
        with urllib.request.urlopen(url, timeout=5) as response:
            body = json.load(response)
        return body.get("result", body)

    def latest_height(self):
        return int(self.request("status")["sync_info"]["latest_block_height"])

    def account_ready(self, account):
        try:
            result = self.request(
                "abci_query", {"path": json.dumps("auth/accounts/" + account)}
            )["response"]
            base = result.get("ResponseBase", result)
            if base.get("Error") or not base.get("Data"):
                return False
            return base64.b64decode(base["Data"]) not in (b"", b"null")
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    def node_ready(self):
        try:
            if self.request("status")["node_info"]["network"] != self.chain_id:
                return False
            if self.latest_height() < 1:
                return False
            return all(self.account_ready(account) for account in self.accounts.values())
        except (OSError, TimeoutError, KeyError, ValueError):
            return False

    def wait_ready(self, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._node is None or self._node.poll() is not None:
                raise RuntimeError("gnodev stopped before ready")
            if self.node_ready():
                return self.latest_height()
            time.sleep(0.5)
        raise TimeoutError("local RPC did not reach a committed height with initialized accounts")

    def stage_module(self, module, operator, *, grace=None):
        """Copy one production module with the deployer namespace substituted."""
        package = self.work / module
        package.mkdir()
        for path in (ROOT / "gno" / module).iterdir():
            if path.name == "gnomod.toml" or (
                path.suffix == ".gno" and not path.name.endswith("_test.gno")
            ):
                text = path.read_text().replace(self.namespace, operator)
                if grace is not None and module == "results":
                    text = text.replace(
                        "DefaultGraceBlocks = int64(120)",
                        f"DefaultGraceBlocks = int64({grace})",
                    )
                (package / path.name).write_text(text)
        return package

    def stage_tree(self, source, name, replacements):
        """Copy a local fixture tree applying literal substitutions."""
        package = self.work / name
        package.mkdir()
        for path in Path(source).iterdir():
            text = path.read_text()
            for old, new in replacements.items():
                text = text.replace(old, new)
            (package / path.name).write_text(text)
        return package

    def eval_item(self, expression):
        data = "0x" + expression.encode().hex()
        result = self.request(
            "abci_query", {"path": json.dumps("vm/qeval_json"), "data": data}
        )["response"]
        base = result.get("ResponseBase", result)
        if base.get("Error"):
            raise RuntimeError(f"qeval error: {base['Error']}")
        payload = json.loads(base64.b64decode(base["Data"]))
        item, = payload["results"]
        return item

    def query_string(self, expression):
        item = self.eval_item(expression)
        value = item.get("V", {})
        if value.get("@type") != "/gno.StringValue" or not isinstance(value.get("value"), str):
            raise RuntimeError(f"qeval result is not a string value: {item}")
        return value["value"]

    def read_json(self, expression):
        return json.loads(self.query_string(expression))

    def read_bool(self, expression):
        item = self.eval_item(expression)
        value = item.get("V")
        if isinstance(value, bool):
            return value
        # Typed value: bool with T={@type:"/gno.PrimitiveType","value":"4"} and N carrying
        # base64-encoded bytes where non-zero = true, zero/empty = false.
        if value is None and item.get("T", {}).get("@type") == "/gno.PrimitiveType":
            raw = item.get("N")
            if isinstance(raw, str):
                decoded = base64.b64decode(raw)
                # false: N omitted or bytes are all-zero; true: non-zero bytes
                return len(decoded) > 0 and not all(b == 0 for b in decoded)
            return False
        # Amino may also tag a false bool with only its type.
        if isinstance(value, dict) and str(value.get("@type", "")).endswith("BoolValue"):
            raw = value.get("value", False)
            if isinstance(raw, bool):
                return raw
            if raw in ("true", "false"):
                return raw == "true"
        raise RuntimeError(f"qeval result is not a bool value: {item}")

    def tx_argv(self, subcommand, args, role, simulate, send=None, home=None):
        argv = [
            self.gnokey, "maketx", subcommand, "-home", str(home or self.keys),
            "-insecure-password-stdin", "-broadcast", "-remote", self.remote,
            "-chainid", self.chain_id, "-gas-wanted", "100000000",
            "-gas-fee", "1000000ugnot", "-max-deposit", "100000000ugnot",
            "-simulate", simulate,
        ]
        if send:
            argv += ["-send", send]
        return [*argv, *args, role]

    def start_tx(self, subcommand, args, *, role="operator", simulate="test", send=None, home=None):
        process = subprocess.Popen(
            self.tx_argv(subcommand, args, role, simulate, send, home), env=self.env,
            cwd=self.work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True,
        )
        process.stdin.write(self.password + "\n")
        process.stdin.close()
        return process

    @staticmethod
    def finish_tx(process, timeout=30):
        # start_tx already closed stdin; detach the closed handle so
        # communicate() does not try to flush it.
        if process.stdin is not None and process.stdin.closed:
            process.stdin = None
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        return types.SimpleNamespace(
            returncode=process.returncode, stdout=stdout, stderr=stderr
        )

    def tx(self, subcommand, args, *, role="operator", success=True, simulate="test", send=None):
        completed = self.finish_tx(
            self.start_tx(subcommand, args, role=role, simulate=simulate, send=send)
        )
        output = completed.stdout + completed.stderr
        if success:
            assert completed.returncode == 0 and "TX HASH:" in completed.stdout, (
                subcommand, args, output[-1200:],
            )
        else:
            assert completed.returncode != 0, (subcommand, args, output[-1200:])
        return output

    def call(self, pkgpath, name, *args, role="operator", success=True, simulate="test", send=None):
        fields = ["-pkgpath", pkgpath, "-func", name]
        for value in args:
            fields += ["-args", str(value)]
        return self.tx(
            "call", fields, role=role, success=success, simulate=simulate, send=send
        )

    def addpkg(self, pkgpath, pkgdir, *, role="operator"):
        return self.tx(
            "addpkg", ["-pkgpath", pkgpath, "-pkgdir", str(pkgdir)], role=role
        )

    def bank_balance(self, account):
        completed = self.keycmd(
            ["query", f"bank/balances/{account}", "-remote", self.remote]
        )
        match = re.search(r"coins:\s*(\d+)ugnot", completed.stdout)
        if not match:
            match = re.search(r"(\d+)ugnot", completed.stdout)
        if not match:
            raise RuntimeError(f"unexpected bank query output: {completed.stdout}")
        return int(match.group(1))
