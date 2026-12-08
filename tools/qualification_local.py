"""Local end-to-end runner for the Season Ledger qualification realm.

Starts a fresh gnodev, deploys codec -> results -> qualification, seals a small
fixture with two wins for the same player, one opponent win and a draw, exports
the sealed epoch through the archive CLI, builds receipts in a separate offline
process, confirms the export digest, prunes the payload, then claims through
the CLI ABI output and gnokey. Negative cases cover losers, spectators, draws,
mutated proofs/records, foreign domains and roots, attachment, cross-realm
calls, concurrent claims, and replay with a fresh nonce.

Only synthetic loopback keys are used. Passwords and mnemonics are never
printed. No Onyx transaction is signed.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import seasoncodec as codec  # noqa: E402
from localnode import LocalNode  # noqa: E402
import archive_local  # noqa: E402
import results_local  # noqa: E402

CHAIN_ID = "season-qualification"
LOCAL_GRACE = results_local.LOCAL_GRACE
PLAYER_A = results_local.PLAYER_A
PLAYER_B = results_local.PLAYER_B
SCRIPT = ROOT / "tools" / "seasonarchive.py"
FIXTURE = ROOT / "fixtures/local/qualification/fixture.json"
FEE_UGNOT = 1_000_000


def run_cli(args, *, env, cwd, expect_ok=True):
    completed = subprocess.run(
        [sys.executable, "-E", "-s", str(SCRIPT), *args],
        cwd=cwd, env=env, text=True, capture_output=True, timeout=120,
    )
    if expect_ok and completed.returncode != 0:
        raise RuntimeError(
            "archive CLI failed: " + " ".join(args) + "\n"
            + completed.stdout + completed.stderr
        )
    if not expect_ok and completed.returncode == 0:
        raise AssertionError("archive CLI unexpectedly succeeded: " + " ".join(args))
    return completed


def claim_args_from_output(stdout):
    line = next(line for line in stdout.splitlines() if line.startswith("args_json: "))
    return json.loads(line.split(": ", 1)[1])


def call_fields(pkgpath, name, args):
    fields = ["-pkgpath", pkgpath, "-func", name]
    for value in args:
        fields += ["-args", str(value)]
    return fields


def classify(cp):
    output = cp.stdout + cp.stderr
    if cp.returncode == 0 and "TX HASH:" in cp.stdout:
        return "committed", output
    low = output.lower()
    if "already claimed" in low:
        return "replay", output
    for marker in (
        "account sequence", "sequence mismatch", "invalid sequence", "nonce",
        "tx already exists", "signature verification failed", "unauthorized",
    ):
        if marker in low:
            return "nonce", output
    return "error", output


def run(work, *, web_port=None):
    node = LocalNode(
        work, CHAIN_ID, ("operator", "player_a", "player_b", "outsider"),
        web_port=web_port,
    )
    operator = node.accounts["operator"]
    player_a = node.accounts["player_a"]
    player_b = node.accounts["player_b"]
    outsider = node.accounts["outsider"]
    codec_path = f"gno.land/p/{operator}/seasoncodec/v1"
    producer = f"gno.land/r/{operator}/seasonresults/v1"
    qualification = f"gno.land/r/{operator}/seasonqualification/v1"
    claimproxy = f"gno.land/r/{operator}/seasonclaimproxy/v1"

    codec_pkg = node.stage_module("codec", operator)
    results_pkg = node.stage_module("results", operator, grace=LOCAL_GRACE)
    qualification_pkg = node.stage_module("qualification", operator)
    claimproxy_pkg = node.stage_tree(
        ROOT / "fixtures/local/claimproxy",
        "claimproxy",
        {
            node.namespace: operator,
            "gno.land/r/dev/": f"gno.land/r/{operator}/",
        },
    )
    fixture = json.loads(FIXTURE.read_text())
    epoch = int(fixture["epoch"])
    epoch_s = str(epoch)

    with node:
        print(f"ready: height={node.latest_height()} chain={CHAIN_ID}", flush=True)
        node.addpkg(codec_path, codec_pkg)
        node.addpkg(producer, results_pkg)
        node.addpkg(qualification, qualification_pkg)
        node.addpkg(claimproxy, claimproxy_pkg)

        node.call(producer, "Open", role="operator")
        for match in fixture["matches"]:
            node.call(
                producer, "Append", epoch, match["match_id"], player_a, player_b,
                match["outcome"], role="operator",
            )
        node.call(producer, "Seal", epoch, role="operator")

        meta = node.read_json(f"{producer}.EpochJSON({epoch})")
        page = node.read_json(f"{producer}.RecordsJSON({epoch},0,16)")
        assert page["status"] == "sealed" and len(page["records"]) == 4, page
        root = codec.compute_root([bytes.fromhex(row) for row in page["records"]]).hex()
        assert meta["root"] == root and meta["count"] == 4, meta
        print(f"seal: root={root} count=4", flush=True)

        manifest_path = work / "manifest.json"
        export = run_cli(
            [
                "export", "--rpc", node.remote, "--chain-id", CHAIN_ID,
                "--producer", producer, "--epoch", epoch_s, "--out", str(manifest_path),
            ],
            env=node.env, cwd=work,
        )
        manifest_data = manifest_path.read_bytes()
        manifest = codec.parse_manifest_json(manifest_data.decode("utf-8"))
        digest = hashlib.sha256(manifest_data).hexdigest()
        assert manifest["root"] == meta["root"]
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
        print(f"export: root={root} digest={digest}", flush=True)

        copy_path = work / "manifest-copy.json"
        shutil.copyfile(manifest_path, copy_path)
        assert hashlib.sha256(copy_path.read_bytes()).hexdigest() == digest
        offline_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(work),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        }
        receipts = {}
        for ordinal in (0, 1, 2, 3):
            receipt_path = work / f"receipt-{ordinal}.json"
            run_cli(
                [
                    "receipt", "--manifest", str(copy_path),
                    "--ordinal", str(ordinal), "--out", str(receipt_path),
                ],
                env=offline_env, cwd=work,
            )
            receipt = codec.parse_receipt_json(receipt_path.read_text())
            assert receipt["ordinal"] == ordinal
            assert receipt["record"] == manifest["records"][ordinal]
            assert codec.verify_record_proof(
                bytes.fromhex(root), receipt["_record_bytes"], ordinal, 4,
                receipt["_proof_bytes"],
            )
            receipts[ordinal] = receipt
        print("receipt: four receipts built offline in separate processes", flush=True)

        def claim_args(ordinal):
            completed = run_cli(
                [
                    "claim-args", "--receipt", str(work / f"receipt-{ordinal}.json"),
                    "--chain-id", CHAIN_ID, "--producer", producer,
                ],
                env=offline_env, cwd=work,
            )
            assert f"destination: {epoch + 1}" in completed.stdout
            return claim_args_from_output(completed.stdout), completed.stdout

        args0, out0 = claim_args(0)
        args3, _ = claim_args(3)
        assert args0 == [epoch_s, "0", receipts[0]["record"], receipts[0]["proof"]]
        assert args3 == [epoch_s, "3", receipts[3]["record"], receipts[3]["proof"]]
        assert f"winner: {player_a}" in out0
        print(f"claim-args: {args0[:2]} (record/proof omitted)", flush=True)

        wrong_domain = run_cli(
            [
                "claim-args", "--receipt", str(work / "receipt-0.json"),
                "--chain-id", CHAIN_ID, "--producer", "gno.land/r/dev/other/v1",
            ],
            env=offline_env, cwd=work, expect_ok=False,
        )
        assert "trusted configuration" in wrong_domain.stderr
        draw_cli = run_cli(
            [
                "claim-args", "--receipt", str(work / "receipt-2.json"),
                "--chain-id", CHAIN_ID, "--producer", producer,
            ],
            env=offline_env, cwd=work, expect_ok=False,
        )
        assert "draw" in draw_cli.stderr
        print("claim-args: foreign domain and draw receipt rejected", flush=True)

        node.call(producer, "ConfirmExport", epoch, meta["root"], digest, role="operator")
        target = int(meta["prune_after"])
        deadline = time.time() + 90
        while node.latest_height() < target:
            assert time.time() < deadline, "prune height not reached"
            time.sleep(0.5)
        node.call(producer, "Prune", epoch, role="operator")
        pruned = node.read_json(f"{producer}.EpochJSON({epoch})")
        assert pruned["status"] == "pruned"
        assert pruned["root"] == root and pruned["count"] == 4
        assert pruned["manifest_digest"] == digest
        assert node.read_json(f"{producer}.RecordsJSON({epoch},0,16)") == {
            "status": "pruned", "offset": 0, "records": [],
        }
        assert node.read_json(f"{producer}.EpochJSON({epoch + 1})") is None
        print(
            f"prune: status=pruned root/count/digest preserved "
            f"pruned_height={pruned['pruned_height']}",
            flush=True,
        )

        def qualified(player, destination=epoch + 1):
            return node.read_bool(
                f'{qualification}.Qualified({destination}, address("{player}"))'
            )

        assert qualified(player_a) is False
        assert qualified(player_b) is False

        def fail_claim(args, role, want, *, send=None):
            output = node.call(
                qualification, "Claim", *args, role=role, success=False,
                simulate="skip", send=send,
            )
            assert want in output, output[-1200:]
            assert qualified(player_a) is False
            return output

        fail_claim(args0, "outsider", "not the winning player")
        fail_claim(args0, "player_b", "not the winning player")
        fail_claim(
            [epoch_s, "2", receipts[2]["record"], receipts[2]["proof"]],
            "player_a", "draw does not qualify",
        )
        fail_claim(
            [epoch_s, "1", receipts[1]["record"], receipts[1]["proof"]],
            "player_a", "not the winning player",
        )
        fail_claim(
            [epoch_s, "1", receipts[0]["record"], receipts[0]["proof"]],
            "player_a", "proof does not verify",
        )
        fail_claim(
            [epoch_s, "0", "zz", receipts[0]["proof"]],
            "player_a", "proof does not verify",
        )

        record0 = receipts[0]["_record"]
        mutated = codec.Record(
            record0.chain_id, record0.producer, record0.epoch, record0.ordinal,
            "m9", record0.player_a, record0.player_b, record0.outcome,
        )
        fail_claim(
            [epoch_s, "0", codec.encode_hex(codec.encode_record(mutated)),
             receipts[0]["proof"]],
            "player_a", "proof does not verify",
        )

        proof = bytearray(receipts[0]["_proof_bytes"])
        proof[0] ^= 0xFF
        fail_claim(
            [epoch_s, "0", receipts[0]["record"], bytes(proof).hex()],
            "player_a", "proof does not verify",
        )

        foreign_chain = codec.Record(
            "other", producer, epoch, 0, "m1", player_a, player_b, 1,
        )
        fail_claim(
            [epoch_s, "0", codec.encode_hex(codec.encode_record(foreign_chain)),
             receipts[0]["proof"]],
            "player_a", "proof does not verify",
        )
        foreign_producer = codec.Record(
            CHAIN_ID, "gno.land/r/dev/seasonresults/v1", epoch, 0, "m1",
            player_a, player_b, 1,
        )
        fail_claim(
            [epoch_s, "0", codec.encode_hex(codec.encode_record(foreign_producer)),
             receipts[0]["proof"]],
            "player_a", "proof does not verify",
        )

        raw_records = [codec.decode_hex(row) for row in manifest["records"]]
        alternate = list(raw_records)
        alternate[1] = codec.encode_record(
            codec.Record(CHAIN_ID, producer, epoch, 1, "m2", player_a, player_b, 1)
        )
        alt_proof = b"".join(codec.get_proof(alternate, 0))
        assert alt_proof != receipts[0]["_proof_bytes"]
        fail_claim(
            [epoch_s, "0", manifest["records"][0], alt_proof.hex()],
            "player_a", "proof does not verify",
        )

        crossed = node.call(
            claimproxy, "AttemptClaim", *args0, role="player_a",
            success=False, simulate="skip",
        )
        assert "directly by a user account" in crossed, crossed[-1200:]

        balance_before = node.bank_balance(player_a)
        attached = fail_claim(
            args0, "player_a", "coin attachment", send="10ugnot"
        )
        balance_after = node.bank_balance(player_a)
        assert balance_before - balance_after == FEE_UGNOT, (
            balance_before, balance_after, attached[-1200:],
        )
        print(
            f"negative: domain/proof/record/attachment/cross-realm rejected; "
            f"attachment balance delta={balance_before - balance_after}ugnot "
            f"(fee only)",
            flush=True,
        )

        keys_a = work / "keys-a"
        keys_b = work / "keys-b"
        shutil.copytree(node.keys, keys_a)
        shutil.copytree(node.keys, keys_b)
        sequence = [
            node.start_tx(
                "call", call_fields(qualification, "Claim", args0),
                role="player_a", simulate="skip", home=keys_a,
            ),
            node.start_tx(
                "call", call_fields(qualification, "Claim", args3),
                role="player_a", simulate="skip", home=keys_b,
            ),
        ]
        outcomes = [classify(node.finish_tx(process)) for process in sequence]
        committed = [outcome for outcome in outcomes if outcome[0] == "committed"]
        assert len(committed) == 1, outcomes
        other = next(outcome for outcome in outcomes if outcome[0] != "committed")
        assert other[0] in ("nonce", "replay"), outcomes
        events = sum(
            output.count('"type":"QualificationClaimed"') for _kind, output in outcomes
        )
        assert events == 1, outcomes
        event_line = next(
            line for line in committed[0][1].splitlines()
            if "QualificationClaimed" in line
        )
        assert f'"key":"account","value":"{player_a}"' in event_line, event_line
        assert f'"key":"source","value":"{epoch_s}"' in event_line, event_line
        assert f'"key":"destination","value":"{epoch + 1}"' in event_line, event_line
        print(
            f"concurrent claim: one committed, other={other[0]}, events={events}",
            flush=True,
        )
        print(f"event: {event_line}", flush=True)

        assert qualified(player_a) is True
        assert qualified(player_b) is False
        assert node.read_bool(
            f'{qualification}.Qualified({epoch + 2}, address("{player_a}"))'
        ) is False

        for label, args in (("ordinal 0", args0), ("ordinal 3", args3)):
            replay = node.call(
                qualification, "Claim", *args, role="player_a", success=False,
                simulate="skip",
            )
            assert "already claimed" in replay, replay[-1200:]
            assert '"type":"QualificationClaimed"' not in replay
            print(f"replay: fresh nonce for {label} rejected by app", flush=True)

        assert qualified(player_a) is True
        assert node.read_json(f"{producer}.RecordsJSON({epoch},0,16)") == {
            "status": "pruned", "offset": 0, "records": [],
        }
        print(
            f"qualified: destination={epoch + 1} winner={player_a} state=1 event=1",
            flush=True,
        )

        if web_port is not None:
            node.call(producer, "Open", role="operator")
            node.call(
                producer, "Append", epoch + 1, "web-demo", player_b, player_a, 2,
                role="operator",
            )
        print("qualification runner: PASS", flush=True)

        if web_port is not None:
            host = f"http://127.0.0.1:{web_port}"
            results_web = host + producer.removeprefix("gno.land")
            qualification_web = host + qualification.removeprefix("gno.land")
            print(f"web: open round {epoch + 1}: {results_web}", flush=True)
            print(f"web: pruned round {epoch}: {results_web}:epoch/{epoch}", flush=True)
            print(
                f"web: qualified player: {qualification_web}"
                f":round/{epoch + 1}/{player_a}",
                flush=True,
            )
            print("web: GnoWeb is running; press Ctrl+C to stop.", flush=True)

            def stop_hold(_signum, _frame):
                raise KeyboardInterrupt

            signal.signal(signal.SIGTERM, stop_hold)
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass


def main():
    parser = argparse.ArgumentParser(
        description="Run the local qualification fixture on loopback."
    )
    parser.add_argument(
        "--web-port", type=int, default=None,
        help=(
            "serve GnoWeb on this loopback port and keep the node running after "
            "the fixture until Ctrl+C"
        ),
    )
    args = parser.parse_args()
    if args.web_port is not None and not 1 <= args.web_port <= 65535:
        parser.error("--web-port must be between 1 and 65535")
    with tempfile.TemporaryDirectory(prefix="seasonledger-qualification-") as directory:
        work = Path(directory)
        try:
            run(work, web_port=args.web_port)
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
