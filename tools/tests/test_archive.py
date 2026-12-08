import base64
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import re
import sys
import tempfile
from threading import Thread
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import seasonarchive as archive  # noqa: E402
import seasoncodec as codec  # noqa: E402

VECTORS = json.loads((ROOT / "fixtures/golden/vectors.json").read_text())
BATCH3 = VECTORS["batches"]["3"]
BATCH32 = VECTORS["batches"]["32"]
CHAIN = "dev"
PRODUCER = "gno.land/r/dev/seasonresults/v1"
PLAYER_A = "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
PLAYER_B = "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj"


def meta_dict(
    *,
    epoch=1,
    status="sealed",
    count=3,
    root=BATCH3["root_hex"],
    sealed_height=10,
    prune_after=16,
    digest="",
    pruned_height=0,
):
    return {
        "epoch": str(epoch),
        "status": status,
        "count": count,
        "root": root,
        "sealed_height": str(sealed_height),
        "prune_after": str(prune_after),
        "manifest_digest": digest,
        "pruned_height": str(pruned_height),
    }


def parsed_meta(**kwargs):
    return archive.parse_epoch_meta(kwargs.get("epoch", 1), meta_dict(**kwargs))


class ScriptedRpc:
    """Returns realm JSON strings without touching the network."""

    def __init__(self, metas, pages=None, network=CHAIN):
        self.metas = list(metas)
        self.pages = pages or {}
        self.epoch_calls = 0
        self.queries = []
        self.network_value = network
        self.network_calls = 0

    def network(self):
        self.network_calls += 1
        return self.network_value

    def query_string(self, expression):
        self.queries.append(expression)
        if ".EpochJSON(" in expression:
            index = min(self.epoch_calls, len(self.metas) - 1)
            self.epoch_calls += 1
            return json.dumps(self.metas[index])
        match = re.search(r"RecordsJSON\((\d+),(\d+),(\d+)\)", expression)
        if not match:
            raise AssertionError(expression)
        offset, limit = int(match.group(2)), int(match.group(3))
        page = self.pages[(offset, limit)]
        if isinstance(page, list):
            page = {"status": "sealed", "offset": offset, "records": page}
        return json.dumps(page)


def make_archive(metas, pages=None, chain=CHAIN, producer=PRODUCER, network=CHAIN):
    client = archive.Archive(archive.RpcClient("http://127.0.0.1:1"), chain, producer)
    client.client = ScriptedRpc(metas, pages, network=network)
    return client


def qeval_body(value):
    payload = {
        "results": [
            {
                "T": {"@type": "/gno.PrimitiveType", "value": "16"},
                "V": {"@type": "/gno.StringValue", "value": value},
            }
        ]
    }
    data = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return {"result": {"response": {"ResponseBase": {"Data": data}}}}


class ExportTests(unittest.TestCase):
    def test_export_matches_golden_manifest_and_digest(self):
        client = make_archive([meta_dict()], {(0, 3): BATCH3["records_hex"]})
        result = client.export(1)
        self.assertEqual(result.manifest_bytes, VECTORS["manifest"]["json"].encode("utf-8"))
        self.assertEqual(result.digest, VECTORS["manifest"]["digest_hex"])
        self.assertEqual(result.meta.count, 3)

    def test_export_paginates_all_32_records(self):
        client = make_archive(
            [meta_dict(count=32, root=BATCH32["root_hex"])],
            {
                (0, 16): BATCH32["records_hex"][:16],
                (16, 16): BATCH32["records_hex"][16:],
            },
        )
        result = client.export(1)
        parsed = codec.parse_manifest_json(result.manifest_bytes.decode("utf-8"))
        self.assertEqual(parsed["count"], 32)
        self.assertEqual(parsed["root"], BATCH32["root_hex"])
        self.assertEqual(result.digest, codec.manifest_digest_hex(result.manifest_bytes))

    def test_export_only_sealed(self):
        for status, error in (("open", archive.EpochNotSealed), ("pruned", archive.PayloadPruned)):
            kwargs = {"status": status}
            if status == "pruned":
                kwargs.update(digest="ab" * 32, pruned_height=16)
            else:
                kwargs.update(count=0, root="", sealed_height=0, prune_after=0)
            with self.subTest(status=status), self.assertRaises(error):
                make_archive([meta_dict(**kwargs)], {}).export(1)

    def test_export_missing_epoch(self):
        with self.assertRaises(archive.EpochMissing) as ctx:
            make_archive([None], {}).export(1)
        self.assertEqual(ctx.exception.code, "epoch_missing")

    def test_export_rejects_empty_page(self):
        with self.assertRaises(archive.EmptyPage) as ctx:
            make_archive([meta_dict()], {(0, 3): []}).export(1)
        self.assertEqual(ctx.exception.code, "empty_page")

    def test_export_rejects_mutated_record(self):
        records = list(BATCH3["records_hex"])
        raw = bytearray(codec.decode_hex(records[1]))
        raw[-1] = 1 if raw[-1] != 1 else 2
        records[1] = codec.encode_hex(bytes(raw))
        with self.assertRaises(archive.InvalidData):
            make_archive([meta_dict()], {(0, 3): records}).export(1)

    def test_export_rejects_reordered_records(self):
        records = list(BATCH3["records_hex"])
        records[0], records[1] = records[1], records[0]
        with self.assertRaises(archive.InvalidData) as ctx:
            make_archive([meta_dict()], {(0, 3): records}).export(1)
        self.assertIn("ordinal", str(ctx.exception))

    def test_export_aborts_when_pruned_mid_export(self):
        pruned = meta_dict(status="pruned", digest="ab" * 32, pruned_height=16)
        with self.assertRaises(archive.PayloadPruned) as ctx:
            make_archive([meta_dict(), pruned], {(0, 3): BATCH3["records_hex"]}).export(1)
        self.assertEqual(ctx.exception.code, "payload_pruned")

    def test_export_aborts_when_metadata_changes_mid_export(self):
        with self.assertRaises(archive.InvalidData):
            make_archive(
                [meta_dict(), meta_dict(root="cd" * 32)],
                {(0, 3): BATCH3["records_hex"]},
            ).export(1)

    def test_export_rejects_conflicting_confirmed_digest(self):
        with self.assertRaises(archive.InvalidData):
            make_archive(
                [meta_dict(digest="00" * 32)],
                {(0, 3): BATCH3["records_hex"]},
            ).export(1)

    def test_export_checks_network_once_before_metadata(self):
        client = make_archive([meta_dict()], {(0, 3): BATCH3["records_hex"]})
        client.export(1)
        self.assertEqual(client.client.network_calls, 1)
        self.assertEqual(client.client.epoch_calls, 2)

    def test_export_rejects_other_network_before_trusting_metadata(self):
        client = make_archive(
            [meta_dict()], {(0, 3): BATCH3["records_hex"]}, network="unexpected-chain"
        )
        with self.assertRaises(archive.InvalidData) as ctx:
            client.export(1)
        self.assertIn("does not match trusted chain id", str(ctx.exception))
        self.assertEqual(client.client.epoch_calls, 0)
        self.assertEqual(client.client.queries, [])

    def test_wrong_network_does_not_create_or_overwrite_output(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "manifest.json"
            out.write_bytes(b"keep")
            stderr = io.StringIO()
            with mock.patch.object(
                archive.RpcClient, "network", return_value="unexpected-chain"
            ), contextlib.redirect_stderr(stderr):
                code = archive.main(
                    [
                        "export",
                        "--rpc",
                        "http://127.0.0.1:1",
                        "--chain-id",
                        CHAIN,
                        "--producer",
                        PRODUCER,
                        "--epoch",
                        "1",
                        "--out",
                        str(out),
                    ]
                )
            self.assertEqual(code, archive.InvalidData.exit_code)
            self.assertIn("does not match trusted chain id", stderr.getvalue())
            self.assertEqual(out.read_bytes(), b"keep")
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["manifest.json"])

            fresh = Path(directory) / "fresh.json"
            with mock.patch.object(
                archive.RpcClient, "network", return_value="unexpected-chain"
            ), contextlib.redirect_stderr(io.StringIO()):
                code = archive.main(
                    [
                        "export",
                        "--rpc",
                        "http://127.0.0.1:1",
                        "--chain-id",
                        CHAIN,
                        "--producer",
                        PRODUCER,
                        "--epoch",
                        "1",
                        "--out",
                        str(fresh),
                    ]
                )
            self.assertEqual(code, archive.InvalidData.exit_code)
            self.assertFalse(fresh.exists())

    def test_failed_export_keeps_existing_output(self):
        class FailingArchive:
            def __init__(self, *_args, **_kwargs):
                pass

            def export(self, _epoch):
                raise archive.EpochNotSealed("not sealed")

        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "manifest.json"
            out.write_bytes(b"keep")
            stderr = io.StringIO()
            with mock.patch.object(archive, "Archive", FailingArchive), contextlib.redirect_stderr(stderr):
                code = archive.main(
                    [
                        "export",
                        "--rpc",
                        "http://127.0.0.1:1",
                        "--chain-id",
                        CHAIN,
                        "--producer",
                        PRODUCER,
                        "--epoch",
                        "1",
                        "--out",
                        str(out),
                    ]
                )
            self.assertEqual(code, archive.EpochNotSealed.exit_code)
            self.assertIn("epoch_not_sealed", stderr.getvalue())
            self.assertEqual(out.read_bytes(), b"keep")
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["manifest.json"])


class MetadataAndPageValidationTests(unittest.TestCase):
    def test_metadata_mutations_are_rejected(self):
        cases = [
            meta_dict(count=33),
            meta_dict(root=""),
            meta_dict(status="open", count=3, root=BATCH3["root_hex"], sealed_height=0, prune_after=0),
            meta_dict(sealed_height="01"),
            meta_dict(status="pruned", digest="", pruned_height=16),
            meta_dict(status="odd"),
            meta_dict(epoch=2),
            meta_dict(sealed_height=16, prune_after=16),
            meta_dict(
                status="pruned",
                digest="ab" * 32,
                sealed_height=16,
                prune_after=16,
                pruned_height=16,
            ),
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(archive.InvalidData):
                archive.parse_epoch_meta(1, value)

    def test_record_page_offset_and_domain_are_validated(self):
        meta = parsed_meta()
        bad_offset = make_archive(
            [meta_dict()],
            {(0, 3): {"status": "sealed", "offset": 1, "records": BATCH3["records_hex"]}},
        )
        with self.assertRaises(archive.InvalidData):
            bad_offset.records_page(meta, 0, 3)

        other = codec.Record("other", PRODUCER, 1, 0, "m1", PLAYER_A, PLAYER_B, 1)
        bad_domain = make_archive(
            [meta_dict()],
            {
                (0, 3): {
                    "status": "sealed",
                    "offset": 0,
                    "records": [codec.encode_hex(codec.encode_record(other))],
                }
            },
        )
        with self.assertRaises(archive.InvalidData) as ctx:
            bad_domain.records_page(meta, 0, 3)
        self.assertIn("domain", str(ctx.exception))

    def test_record_page_status_race_is_reported(self):
        meta = parsed_meta()
        client = make_archive(
            [meta_dict()],
            {(0, 3): {"status": "pruned", "offset": 0, "records": []}},
        )
        with self.assertRaises(archive.PayloadPruned):
            client.records_page(meta, 0, 3)

    def test_empty_page_beyond_count_is_valid_from_producer(self):
        meta = parsed_meta(count=3)
        client = make_archive(
            [meta_dict(count=3)],
            {(4, 16): {"status": "sealed", "offset": 4, "records": []}},
        )
        self.assertEqual(client.records_page(meta, 4, 16), [])

    def test_nonempty_page_past_count_is_rejected(self):
        meta = parsed_meta(count=3)
        records = [
            codec.encode_hex(
                codec.encode_record(
                    codec.Record(
                        CHAIN, PRODUCER, 1, ordinal, f"m{ordinal}", PLAYER_A, PLAYER_B, 1
                    )
                )
            )
            for ordinal in (2, 3)
        ]
        client = make_archive(
            [meta_dict(count=3)],
            {(2, 16): {"status": "sealed", "offset": 2, "records": records}},
        )
        with self.assertRaises(archive.InvalidData) as ctx:
            client.records_page(meta, 2, 16)
        self.assertIn("exceeds epoch count", str(ctx.exception))

    def test_producer_path_is_pinned_before_interpolation(self):
        for value in (
            "gno.land/r/dev/seasonresults/v1)",
            "gno.land/r/dev/seasonresults/v1 EpochJSON(1)",
            "gno.land/r/dev/../seasonresults/v1",
            "other/r/dev/seasonresults/v1",
        ):
            with self.subTest(value=value), self.assertRaises(archive.InvalidData):
                archive.validate_producer_path(value)


class RetryTests(unittest.TestCase):
    def test_transport_errors_are_retried(self):
        calls = []

        def transport(url):
            calls.append(url)
            if len(calls) < 3:
                raise urllib.error.URLError("down")
            return qeval_body("null")

        client = archive.RpcClient(
            "http://127.0.0.1:26657", retries=2, sleep=lambda _: None, transport=transport
        )
        self.assertEqual(client.query_string("gno.land/r/dev/x/v1.EpochJSON(1)"), "null")
        self.assertEqual(len(calls), 3)
        self.assertIn("/abci_query?", calls[0])
        self.assertIn("vm%2Fqeval_json", calls[0])

    def test_exhausted_reads_report_rpc_unavailable(self):
        calls = []

        def transport(url):
            calls.append(url)
            raise urllib.error.URLError("down")

        client = archive.RpcClient(
            "http://127.0.0.1:26657", retries=1, sleep=lambda _: None, transport=transport
        )
        with self.assertRaises(archive.RpcUnavailable) as ctx:
            client.query_string("gno.land/r/dev/x/v1.EpochJSON(1)")
        self.assertEqual(ctx.exception.code, "rpc_unavailable")
        self.assertEqual(len(calls), 2)

    def test_bad_http_status_is_a_read_failure(self):
        calls = []

        def transport(url):
            calls.append(url)
            raise urllib.error.HTTPError(url, 400, "bad request", {}, None)

        client = archive.RpcClient(
            "http://127.0.0.1:26657", retries=3, sleep=lambda _: None, transport=transport
        )
        with self.assertRaises(archive.RpcUnavailable):
            client.query_string("gno.land/r/dev/x/v1.EpochJSON(1)")
        self.assertEqual(len(calls), 1)

    def test_array_response_is_classified_invalid(self):
        client = archive.RpcClient(
            "http://127.0.0.1:26657", retries=0, transport=lambda _url: []
        )
        with self.assertRaises(archive.InvalidData) as ctx:
            client.query_string("gno.land/r/dev/x/v1.EpochJSON(1)")
        self.assertEqual(ctx.exception.code, "invalid")

    def test_non_json_http_body_is_classified_invalid(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                body = b"not json"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = archive.RpcClient(
                f"http://127.0.0.1:{server.server_port}", retries=0
            )
            with self.assertRaises(archive.InvalidData) as ctx:
                client.network()
            self.assertEqual(ctx.exception.code, "invalid")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_verify_distinguishes_rpc_unavailable(self):
        client = make_archive([meta_dict()], {})
        client.client = mock.Mock()
        client.client.network.return_value = CHAIN
        client.client.query_string.side_effect = archive.RpcUnavailable("down")
        receipt = archive.parse_receipt_text(
            archive.build_receipt_bytes(VECTORS["manifest"]["json"], 2).decode()
        )
        with self.assertRaises(archive.RpcUnavailable):
            client.verify(
                receipt["epoch"],
                receipt["ordinal"],
                receipt["_record_bytes"],
                receipt["_proof_bytes"],
            )


class ReceiptTests(unittest.TestCase):
    def test_offline_receipt_matches_golden_proof(self):
        data = archive.build_receipt_bytes(VECTORS["manifest"]["json"], 2)
        receipt = json.loads(data)
        expected = VECTORS["receipt"]
        for key in ("format", "chain_id", "producer", "epoch", "ordinal", "record", "proof"):
            self.assertEqual(receipt[key], expected[key], key)
        self.assertLessEqual(len(data), codec.RECEIPT_MAX_BYTES)

    def test_offline_receipt_makes_no_rpc_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            manifest.write_bytes(VECTORS["manifest"]["json"].encode("utf-8"))
            out = Path(directory) / "receipt.json"
            stdout = io.StringIO()
            with mock.patch.object(
                archive, "RpcClient", side_effect=AssertionError("rpc used")
            ), contextlib.redirect_stdout(stdout):
                code = archive.main(
                    [
                        "receipt",
                        "--manifest",
                        str(manifest),
                        "--ordinal",
                        "2",
                        "--out",
                        str(out),
                    ]
                )
            self.assertEqual(code, 0)
            self.assertTrue(out.exists())

    def test_receipt_ordinal_bounds(self):
        for ordinal in (-1, 3):
            with self.subTest(ordinal=ordinal), self.assertRaises(archive.InvalidData):
                archive.build_receipt_bytes(VECTORS["manifest"]["json"], ordinal)

    def test_file_size_limits_are_checked_before_parse(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "manifest.json"
            manifest.write_bytes(b"{" + b" " * codec.MANIFEST_MAX_BYTES + b"}")
            with self.assertRaises(archive.InvalidData):
                archive.read_limited(manifest, codec.MANIFEST_MAX_BYTES, "manifest")
            receipt = Path(directory) / "receipt.json"
            receipt.write_bytes(b"{" + b" " * codec.RECEIPT_MAX_BYTES + b"}")
            with self.assertRaises(archive.InvalidData):
                archive.read_limited(receipt, codec.RECEIPT_MAX_BYTES, "receipt")

    def test_atomic_write_replaces_without_leftovers(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "out.json"
            target.write_bytes(b"old")
            archive.write_atomic(str(target), b"new")
            self.assertEqual(target.read_bytes(), b"new")
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["out.json"])


class ClaimArgsTests(unittest.TestCase):
    def run_cli(self, receipt_text, chain=CHAIN, producer=PRODUCER):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_text(receipt_text)
            stdout, stderr = io.StringIO(), io.StringIO()
            with mock.patch.object(
                archive, "RpcClient", side_effect=AssertionError("rpc used")
            ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = archive.main(
                    [
                        "claim-args",
                        "--receipt",
                        str(path),
                        "--chain-id",
                        chain,
                        "--producer",
                        producer,
                    ]
                )
        return code, stdout.getvalue(), stderr.getvalue()

    def test_emits_claim_args_for_golden_winner(self):
        receipt = archive.build_receipt_bytes(VECTORS["manifest"]["json"], 0).decode()
        code, stdout, stderr = self.run_cli(receipt)
        self.assertEqual(code, 0, stderr)
        parsed = json.loads(stdout.split("args_json: ", 1)[1])
        expected = json.loads(receipt)
        self.assertEqual(
            parsed,
            [
                expected["epoch"],
                str(expected["ordinal"]),
                expected["record"],
                expected["proof"],
            ],
        )
        self.assertIn("func: Claim", stdout)
        self.assertIn("destination: 2", stdout)
        self.assertIn(f"winner: {PLAYER_A}", stdout)

    def test_rejects_trusted_domain_mismatch(self):
        receipt = archive.build_receipt_bytes(VECTORS["manifest"]["json"], 0).decode()
        for chain, producer in (
            ("other-chain", PRODUCER),
            (CHAIN, "gno.land/r/dev/other/v1"),
        ):
            with self.subTest(chain=chain, producer=producer):
                code, _stdout, stderr = self.run_cli(receipt, chain, producer)
                self.assertEqual(code, archive.InvalidData.exit_code)
                self.assertIn("trusted configuration", stderr)

    def test_rejects_draw_receipt(self):
        receipt = archive.build_receipt_bytes(VECTORS["manifest"]["json"], 2).decode()
        code, _stdout, stderr = self.run_cli(receipt)
        self.assertEqual(code, archive.InvalidData.exit_code)
        self.assertIn("draw", stderr)

    def test_rejects_source_epoch_overflow(self):
        record = codec.Record(
            CHAIN, PRODUCER, codec.MAX_EPOCH, 0, "m1", PLAYER_A, PLAYER_B, 1
        )
        receipt = (
            json.dumps(
                {
                    "format": codec.RECEIPT_FORMAT,
                    "chain_id": CHAIN,
                    "producer": PRODUCER,
                    "epoch": str(codec.MAX_EPOCH),
                    "ordinal": 0,
                    "record": codec.encode_record(record).hex(),
                    "proof": "",
                },
                separators=(",", ":"),
                sort_keys=True,
            )
            + "\n"
        )
        code, _stdout, stderr = self.run_cli(receipt)
        self.assertEqual(code, archive.InvalidData.exit_code)
        self.assertIn("cannot advance", stderr)

    def test_rejects_malformed_receipt(self):
        code, stdout, stderr = self.run_cli("{not json")
        self.assertEqual(code, archive.InvalidData.exit_code)
        self.assertEqual(stdout, "")
        self.assertIn("receipt", stderr.lower())

    def test_rejects_oversized_receipt_before_parse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_bytes(b"{" + b" " * codec.RECEIPT_MAX_BYTES + b"}")
            with mock.patch.object(
                archive, "RpcClient", side_effect=AssertionError("rpc used")
            ), contextlib.redirect_stderr(io.StringIO()) as stderr:
                code = archive.main(
                    [
                        "claim-args",
                        "--receipt",
                        str(path),
                        "--chain-id",
                        CHAIN,
                        "--producer",
                        PRODUCER,
                    ]
                )
            self.assertEqual(code, archive.InvalidData.exit_code)
            self.assertIn("exceeds", stderr.getvalue())


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.receipt = archive.parse_receipt_text(
            archive.build_receipt_bytes(VECTORS["manifest"]["json"], 2).decode()
        )

    def verify(self, client):
        return client.verify(
            self.receipt["epoch"],
            self.receipt["ordinal"],
            self.receipt["_record_bytes"],
            self.receipt["_proof_bytes"],
        )

    def test_verify_sealed_receipt(self):
        result = self.verify(make_archive([meta_dict()], {}))
        self.assertEqual(result.epoch_status, "sealed")
        self.assertEqual(result.root, BATCH3["root_hex"])
        self.assertEqual(result.count, 3)

    def test_verify_pruned_receipt_uses_metadata_only(self):
        result = self.verify(
            make_archive([meta_dict(status="pruned", digest="ab" * 32, pruned_height=16)], {})
        )
        self.assertEqual(result.epoch_status, "pruned")
        self.assertEqual(result.root, BATCH3["root_hex"])

    def test_verify_checks_network_once_before_metadata(self):
        client = make_archive([meta_dict()], {})
        self.verify(client)
        self.assertEqual(client.client.network_calls, 1)
        self.assertEqual(client.client.epoch_calls, 1)

    def test_verify_rejects_other_network_before_metadata(self):
        client = make_archive([meta_dict()], {}, network="unexpected-chain")
        with self.assertRaises(archive.InvalidData) as ctx:
            self.verify(client)
        self.assertIn("does not match trusted chain id", str(ctx.exception))
        self.assertEqual(client.client.epoch_calls, 0)
        self.assertEqual(client.client.queries, [])

    def test_verify_rejects_other_trusted_domain(self):
        with self.assertRaises(archive.InvalidData):
            self.verify(make_archive([meta_dict()], {}, producer="gno.land/r/dev/other/v1"))

    def test_verify_rejects_open_epoch(self):
        with self.assertRaises(archive.EpochNotSealed):
            self.verify(
                make_archive(
                    [
                        meta_dict(
                            status="open",
                            count=0,
                            root="",
                            sealed_height=0,
                            prune_after=0,
                        )
                    ],
                    {},
                )
            )

    def test_verify_rejects_mutated_proof(self):
        proof = bytearray(self.receipt["_proof_bytes"])
        proof[0] ^= 0xFF
        with self.assertRaises(archive.InvalidData):
            make_archive([meta_dict()], {}).verify(
                self.receipt["epoch"],
                self.receipt["ordinal"],
                self.receipt["_record_bytes"],
                bytes(proof),
            )

    def test_verify_rejects_mutated_record(self):
        record = codec.decode_record(self.receipt["_record_bytes"])
        mutated = codec.Record(
            record.chain_id,
            record.producer,
            record.epoch,
            record.ordinal,
            record.match_id,
            record.player_a,
            record.player_b,
            1 if record.outcome != 1 else 2,
        )
        with self.assertRaises(archive.InvalidData):
            make_archive([meta_dict()], {}).verify(
                self.receipt["epoch"],
                self.receipt["ordinal"],
                codec.encode_record(mutated),
                self.receipt["_proof_bytes"],
            )

    def test_verify_rejects_ordinal_outside_count(self):
        with self.assertRaises(archive.InvalidData):
            make_archive([meta_dict(count=1, root=BATCH3["root_hex"])], {}).verify(
                1, 2, self.receipt["_record_bytes"], self.receipt["_proof_bytes"]
            )


if __name__ == "__main__":
    unittest.main()
