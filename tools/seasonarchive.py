#!/usr/bin/env python3
"""Season Ledger v1 archive CLI (stdlib only).

Subcommands:

  export   read a sealed epoch through one pinned RPC, rebuild the Merkle root
           independently, and atomically write the canonical manifest file.
  receipt  build an offline receipt from a saved manifest copy (no RPC).
  verify   check a receipt against trusted producer metadata through RPC.
  claim-args  emit the Claim ABI arguments from a receipt without any RPC.

Only read-only RPC calls are made. The trusted chain ID and producer package
path are always supplied explicitly; they are never discovered from the node.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seasoncodec as codec  # noqa: E402

MANIFEST_MAX_BYTES = codec.MANIFEST_MAX_BYTES
RECEIPT_MAX_BYTES = codec.RECEIPT_MAX_BYTES
PAGE_LIMIT = 16
META_KEYS = {
    "epoch",
    "status",
    "count",
    "root",
    "sealed_height",
    "prune_after",
    "manifest_digest",
    "pruned_height",
}
PAGE_KEYS = {"status", "offset", "records"}
STATUS_OPEN = "open"
STATUS_SEALED = "sealed"
STATUS_PRUNED = "pruned"
SAFE_PATH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~-]*(?:/[A-Za-z0-9][A-Za-z0-9._~-]*)+")


class ArchiveError(Exception):
    """Base error carrying a stable machine-readable status."""

    code = "invalid"
    exit_code = 1


class InvalidData(ArchiveError):
    code = "invalid"


class RpcUnavailable(ArchiveError):
    code = "rpc_unavailable"
    exit_code = 2


class EpochMissing(ArchiveError):
    code = "epoch_missing"
    exit_code = 3


class PayloadPruned(ArchiveError):
    code = "payload_pruned"
    exit_code = 4


class EpochNotSealed(ArchiveError):
    code = "epoch_not_sealed"
    exit_code = 5


class EmptyPage(ArchiveError):
    code = "empty_page"
    exit_code = 6


@dataclass(frozen=True)
class EpochMeta:
    epoch: int
    status: str
    count: int
    root: str
    sealed_height: int
    prune_after: int
    manifest_digest: str
    pruned_height: int


@dataclass(frozen=True)
class ExportResult:
    manifest_bytes: bytes
    digest: str
    meta: EpochMeta


@dataclass(frozen=True)
class VerifyResult:
    epoch: int
    ordinal: int
    epoch_status: str
    root: str
    count: int


def _invalid(message: str) -> None:
    raise InvalidData(message)


def validate_chain_id(chain_id: str) -> None:
    try:
        codec.validate_chain_id(chain_id)
    except codec.CodecError as exc:
        _invalid(str(exc))


def validate_producer_path(producer: str) -> None:
    """Reject anything unsafe before it is interpolated into a qeval expression."""
    try:
        codec.validate_producer(producer)
    except codec.CodecError as exc:
        _invalid(str(exc))
    if not producer.startswith("gno.land/") or not SAFE_PATH.fullmatch(producer):
        _invalid("producer must be a safe gno.land package path")


def validate_rpc_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        _invalid(f"invalid rpc url: {exc}")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        _invalid("rpc url must be an absolute http(s) url")
    if parsed.query or parsed.fragment:
        _invalid("rpc url must not contain a query or fragment")
    return url.rstrip("/")


def parse_decimal(value: object, name: str, max_value: int = codec.MAX_EPOCH) -> int:
    if not isinstance(value, str) or len(value) < 1 or len(value) > 19:
        _invalid(f"{name} must be a decimal string")
    if value != "0" and value[0] == "0":
        _invalid(f"{name} must be canonical")
    for char in value:
        if char < "0" or char > "9":
            _invalid(f"{name} must be canonical")
    number = int(value, 10)
    if number > max_value:
        _invalid(f"{name} out of range")
    return number


def parse_epoch_meta(requested_epoch: int, value: object) -> EpochMeta:
    if value is None:
        raise EpochMissing(f"epoch {requested_epoch} does not exist")
    if not isinstance(value, dict) or set(value) != META_KEYS:
        _invalid("epoch metadata has unexpected fields")
    if value["epoch"] != str(requested_epoch):
        _invalid("epoch metadata id mismatch")

    status = value["status"]
    if status not in (STATUS_OPEN, STATUS_SEALED, STATUS_PRUNED):
        _invalid("invalid epoch status")

    count = value["count"]
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or count > codec.MAX_LEAF_COUNT:
        _invalid("invalid epoch count")

    root = value["root"]
    if not isinstance(root, str):
        _invalid("root must be a string")
    if root:
        try:
            codec.decode_hex_fixed(root, 32, "root")
        except codec.CodecError as exc:
            _invalid(str(exc))

    digest = value["manifest_digest"]
    if not isinstance(digest, str):
        _invalid("manifest_digest must be a string")
    if digest:
        try:
            codec.decode_hex_fixed(digest, 32, "manifest digest")
        except codec.CodecError as exc:
            _invalid(str(exc))

    sealed_height = parse_decimal(value["sealed_height"], "sealed_height")
    prune_after = parse_decimal(value["prune_after"], "prune_after")
    pruned_height = parse_decimal(value["pruned_height"], "pruned_height")

    if status == STATUS_OPEN:
        if count > codec.MAX_LEAF_COUNT or root or digest:
            _invalid("open epoch metadata is inconsistent")
        if sealed_height or prune_after or pruned_height:
            _invalid("open epoch heights must be zero")
    elif status == STATUS_SEALED:
        if count < 1 or not root:
            _invalid("sealed epoch needs a count and root")
        if prune_after <= sealed_height:
            _invalid("prune_after must exceed sealed_height")
        if pruned_height:
            _invalid("sealed epoch must not have pruned_height")
    else:
        if count < 1 or not root or not digest:
            _invalid("pruned epoch needs count, root and digest")
        if prune_after <= sealed_height:
            _invalid("prune_after must exceed sealed_height")
        if pruned_height < prune_after:
            _invalid("pruned_height precedes prune_after")

    return EpochMeta(
        epoch=requested_epoch,
        status=status,
        count=count,
        root=root,
        sealed_height=sealed_height,
        prune_after=prune_after,
        manifest_digest=digest,
        pruned_height=pruned_height,
    )


def read_limited(path: str, max_bytes: int, name: str) -> str:
    """Read at most max_bytes bytes plus one, before any JSON parsing."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        _invalid(f"cannot read {name}: {exc}")
    if len(raw) > max_bytes:
        _invalid(f"{name} exceeds {max_bytes} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        _invalid(f"{name} must be UTF-8")


def write_atomic(path: str, data: bytes) -> None:
    destination = os.path.abspath(path)
    directory = os.path.dirname(destination)
    if not os.path.isdir(directory):
        _invalid(f"output directory does not exist: {directory}")
    fd, temporary = tempfile.mkstemp(prefix=".seasonarchive-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


class RpcClient:
    """Minimal read-only ABCI client with bounded retries."""

    def __init__(
        self,
        base_url: str,
        *,
        retries: int = 2,
        timeout: float = 5.0,
        sleep=time.sleep,
        transport=None,
    ):
        self.base_url = validate_rpc_url(base_url)
        if retries < 0:
            _invalid("retries must be non-negative")
        self.retries = retries
        self.timeout = timeout
        self._sleep = sleep
        self._transport = transport or self._http_get_json

    def _http_get_json(self, url: str):
        with urllib.request.urlopen(url, timeout=self.timeout) as response:
            return json.load(response)

    @staticmethod
    def _retryable(exc: BaseException) -> bool:
        if isinstance(exc, urllib.error.HTTPError):
            return exc.code >= 500 or exc.code == 429
        return isinstance(
            exc,
            (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                OSError,
                http.client.HTTPException,
            ),
        )

    def _get_json(self, url: str):
        last: BaseException | None = None
        for attempt in range(self.retries + 1):
            try:
                return self._transport(url)
            except BaseException as exc:  # narrowed below; never retries a transaction
                if not self._retryable(exc):
                    if isinstance(exc, urllib.error.HTTPError):
                        raise RpcUnavailable(
                            f"rpc http error {exc.code}: {exc.reason}"
                        ) from exc
                    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
                        raise InvalidData(f"invalid rpc json: {exc}") from exc
                    raise
                last = exc
                if attempt < self.retries:
                    self._sleep(0.05 * (attempt + 1))
        raise RpcUnavailable(f"rpc unavailable after {self.retries + 1} attempts: {last}")

    def network(self) -> str:
        """Read the node's chain ID from /status (one read, retried on transport)."""
        body = self._get_json(self.base_url + "/status")
        if not isinstance(body, dict):
            _invalid("rpc status is not an object")
        result = body.get("result", body)
        if not isinstance(result, dict):
            _invalid("rpc status result is not an object")
        node_info = result.get("node_info")
        if not isinstance(node_info, dict):
            _invalid("rpc status has no node_info object")
        network = node_info.get("network")
        if not isinstance(network, str) or not network:
            _invalid("rpc status has no network string")
        return network

    def query_string(self, expression: str) -> str:
        data = "0x" + expression.encode("utf-8").hex()
        query = urllib.parse.urlencode(
            {"path": json.dumps("vm/qeval_json"), "data": data}
        )
        body = self._get_json(self.base_url + "/abci_query?" + query)
        if not isinstance(body, dict):
            _invalid("rpc response is not an object")
        result = body.get("result", body)
        if not isinstance(result, dict):
            _invalid("rpc result is not an object")
        response = result.get("response", result)
        if not isinstance(response, dict):
            _invalid("abci response is not an object")
        base = response.get("ResponseBase", response)
        if not isinstance(base, dict):
            _invalid("abci response base is not an object")
        if base.get("Error"):
            _invalid(f"rpc query error: {base['Error']}")
        encoded = base.get("Data")
        if not isinstance(encoded, str) or not encoded:
            _invalid("rpc response has no data")
        try:
            payload = json.loads(base64.b64decode(encoded, validate=True))
        except (ValueError, json.JSONDecodeError) as exc:
            _invalid(f"invalid rpc data: {exc}")
        if not isinstance(payload, dict) or set(payload) != {"results"}:
            _invalid("unexpected qeval_json payload")
        results = payload["results"]
        if not isinstance(results, list) or len(results) != 1:
            _invalid("unexpected qeval_json result count")
        item = results[0]
        if not isinstance(item, dict):
            _invalid("unexpected qeval_json item")
        value = item.get("V")
        if not isinstance(value, dict) or value.get("@type") != "/gno.StringValue":
            _invalid("qeval_json result is not a string value")
        inner = value.get("value")
        if not isinstance(inner, str):
            _invalid("qeval_json string value is missing")
        type_info = item.get("T")
        if type_info is not None:
            if not isinstance(type_info, dict) or type_info.get("@type") != "/gno.PrimitiveType":
                _invalid("unexpected qeval_json static type")
            if type_info.get("value") != "16":
                _invalid("qeval_json result is not a string type")
        return inner


class Archive:
    """Trusted view of one pinned producer."""

    def __init__(self, client: RpcClient, chain_id: str, producer: str):
        validate_chain_id(chain_id)
        validate_producer_path(producer)
        self.client = client
        self.chain_id = chain_id
        self.producer = producer
        self._chain_checked = False

    def ensure_chain(self) -> None:
        """Bind the pinned RPC to the trusted chain ID exactly once."""
        if self._chain_checked:
            return
        network = self.client.network()
        if network != self.chain_id:
            _invalid(
                f"rpc network {network!r} does not match trusted chain id {self.chain_id!r}"
            )
        self._chain_checked = True

    def _query_json(self, expression: str):
        text = self.client.query_string(expression)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            _invalid(f"realm returned invalid JSON: {exc}")

    def epoch_meta(self, epoch: int) -> EpochMeta:
        if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1 or epoch > codec.MAX_EPOCH:
            _invalid("epoch out of range")
        return parse_epoch_meta(epoch, self._query_json(f"{self.producer}.EpochJSON({epoch})"))

    def records_page(self, meta: EpochMeta, offset: int, limit: int) -> list[tuple[str, bytes]]:
        if offset < 0 or limit < 1 or limit > PAGE_LIMIT:
            _invalid("invalid page request")
        value = self._query_json(f"{self.producer}.RecordsJSON({meta.epoch},{offset},{limit})")
        if value is None:
            raise EpochMissing(f"epoch {meta.epoch} does not exist")
        if not isinstance(value, dict) or set(value) != PAGE_KEYS:
            _invalid("record page has unexpected fields")
        status = value["status"]
        if status != meta.status:
            if status == STATUS_PRUNED:
                raise PayloadPruned(f"epoch {meta.epoch} payload was pruned during export")
            _invalid("record page status changed during export")
        page_offset = value["offset"]
        if not isinstance(page_offset, int) or isinstance(page_offset, bool) or page_offset != offset:
            _invalid("record page offset mismatch")
        records = value["records"]
        if not isinstance(records, list) or len(records) > limit:
            _invalid("record page is malformed")
        if status == STATUS_PRUNED and records:
            _invalid("pruned epoch must not return records")

        page: list[tuple[str, bytes]] = []
        for index, record_hex in enumerate(records):
            if not isinstance(record_hex, str):
                _invalid("record page entry is not a hex string")
            try:
                raw = codec.decode_hex_max(record_hex, codec.MAX_RECORD_BYTES, "record")
                record = codec.decode_record(raw)
            except codec.CodecError as exc:
                _invalid(str(exc))
            if (
                record.chain_id != self.chain_id
                or record.producer != self.producer
                or record.epoch != meta.epoch
                or record.ordinal != offset + index
            ):
                _invalid("record page domain or ordinal mismatch")
            page.append((record_hex, raw))
        if page and offset + len(page) > meta.count:
            _invalid("record page exceeds epoch count")
        return page

    def export(self, epoch: int) -> ExportResult:
        self.ensure_chain()
        before = self.epoch_meta(epoch)
        if before.status == STATUS_PRUNED:
            raise PayloadPruned(f"epoch {epoch} payload is pruned")
        if before.status != STATUS_SEALED:
            raise EpochNotSealed(f"epoch {epoch} is {before.status}, not sealed")
        if before.count < 1:
            _invalid("sealed epoch has no records")

        records: list[str] = []
        offset = 0
        while offset < before.count:
            limit = min(PAGE_LIMIT, before.count - offset)
            page = self.records_page(before, offset, limit)
            if not page:
                raise EmptyPage(f"epoch {epoch} returned an empty page at offset {offset}")
            records.extend(record_hex for record_hex, _ in page)
            offset += len(page)

        raw_records = [codec.decode_hex(record_hex) for record_hex in records]
        try:
            root = codec.compute_root(raw_records)
            manifest = codec.canonical_manifest_bytes(
                {
                    "chain_id": self.chain_id,
                    "count": before.count,
                    "epoch": str(epoch),
                    "format": codec.MANIFEST_FORMAT,
                    "producer": self.producer,
                    "records": records,
                    "root": before.root,
                }
            )
            codec.parse_manifest_json(manifest.decode("utf-8"))
        except codec.CodecError as exc:
            _invalid(str(exc))
        if root.hex() != before.root:
            _invalid("independently computed root does not match sealed metadata")

        digest = hashlib.sha256(manifest).hexdigest()
        if before.manifest_digest and before.manifest_digest != digest:
            _invalid("metadata already confirms a different manifest digest")
        after = self.epoch_meta(epoch)
        if after.status == STATUS_PRUNED:
            raise PayloadPruned(f"epoch {epoch} was pruned during export")
        if after.status != STATUS_SEALED:
            raise EpochNotSealed(f"epoch {epoch} stopped being sealed during export")
        if after.count != before.count or after.root != before.root:
            _invalid("epoch metadata changed during export")
        if after.manifest_digest and after.manifest_digest != digest:
            _invalid("metadata digest changed during export")
        return ExportResult(manifest_bytes=manifest, digest=digest, meta=after)

    def verify(
        self,
        epoch: int,
        ordinal: int,
        record_bytes: bytes,
        proof_bytes: bytes,
    ) -> VerifyResult:
        self.ensure_chain()
        meta = self.epoch_meta(epoch)
        if meta.status == STATUS_PRUNED:
            pass
        elif meta.status != STATUS_SEALED:
            raise EpochNotSealed(f"epoch {epoch} is {meta.status}, not verifiable")
        if meta.count < 1 or ordinal < 0 or ordinal >= meta.count:
            _invalid("receipt ordinal is out of range")
        try:
            root = codec.decode_hex_fixed(meta.root, 32, "root")
            record = codec.decode_record(record_bytes)
            codec.verify_record_domain(record, self.chain_id, self.producer, epoch, ordinal)
            valid = codec.verify_record_proof(root, record_bytes, ordinal, meta.count, proof_bytes)
        except codec.CodecError as exc:
            _invalid(str(exc))
        if not valid:
            _invalid("receipt proof does not verify against trusted metadata")
        return VerifyResult(epoch, ordinal, meta.status, meta.root, meta.count)


def parse_receipt_text(text: str) -> dict:
    try:
        return codec.parse_receipt_json(text)
    except codec.CodecError as exc:
        _invalid(str(exc))


def build_receipt_bytes(manifest_text: str, ordinal: int) -> bytes:
    try:
        manifest = codec.parse_manifest_json(manifest_text)
    except codec.CodecError as exc:
        _invalid(str(exc))
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 0 or ordinal >= manifest["count"]:
        _invalid("ordinal is out of range")
    raw_records = [codec.decode_hex(record_hex) for record_hex in manifest["records"]]
    try:
        proof = b"".join(codec.get_proof(raw_records, ordinal))
        receipt = {
            "chain_id": manifest["chain_id"],
            "epoch": str(manifest["epoch"]),
            "format": codec.RECEIPT_FORMAT,
            "ordinal": ordinal,
            "producer": manifest["producer"],
            "proof": proof.hex(),
            "record": manifest["records"][ordinal],
        }
        payload = (
            json.dumps(receipt, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
        ).encode("utf-8")
        if len(payload) > RECEIPT_MAX_BYTES:
            _invalid("receipt exceeds size limit")
        codec.parse_receipt_json(payload.decode("utf-8"))
    except codec.CodecError as exc:
        _invalid(str(exc))
    return payload


def build_claim_args(receipt: dict) -> dict:
    """Return the Claim ABI values for a receipt that a winner may submit."""
    if receipt["epoch"] >= codec.MAX_EPOCH:
        _invalid("source epoch cannot advance")
    record = receipt["_record"]
    if record.outcome == codec.OUTCOME_PLAYER_A_WIN:
        winner = record.player_a
    elif record.outcome == codec.OUTCOME_PLAYER_B_WIN:
        winner = record.player_b
    else:
        _invalid("draw receipt cannot be claimed")
    return {
        "source_epoch": receipt["epoch"],
        "destination": receipt["epoch"] + 1,
        "ordinal": receipt["ordinal"],
        "winner": winner,
        "args": [
            str(receipt["epoch"]),
            str(receipt["ordinal"]),
            receipt["record"],
            receipt["proof"],
        ],
    }


def _rpc_from_args(args) -> RpcClient:
    return RpcClient(args.rpc, retries=args.retries, timeout=args.timeout)


def _add_rpc_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--rpc", required=True, help="pinned RPC base URL")
    parser.add_argument("--chain-id", required=True, help="trusted chain ID")
    parser.add_argument("--producer", required=True, help="trusted results package path")
    parser.add_argument("--retries", type=int, default=2, help="read retry count (default: 2)")
    parser.add_argument("--timeout", type=float, default=5.0, help="per-read timeout seconds")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="seasonarchive", description=__doc__.splitlines()[0])
    subparsers = parser.add_subparsers(dest="command", required=True)

    export = subparsers.add_parser("export", help="export a sealed epoch manifest")
    _add_rpc_options(export)
    export.add_argument("--epoch", type=int, required=True)
    export.add_argument("--out", required=True)

    receipt = subparsers.add_parser("receipt", help="build a receipt from a manifest copy")
    receipt.add_argument("--manifest", required=True)
    receipt.add_argument("--ordinal", type=int, required=True)
    receipt.add_argument("--out", required=True)

    verify = subparsers.add_parser("verify", help="verify a receipt against trusted metadata")
    _add_rpc_options(verify)
    verify.add_argument("--receipt", required=True)

    claim = subparsers.add_parser("claim-args", help="emit Claim ABI arguments from a receipt")
    claim.add_argument("--receipt", required=True)
    claim.add_argument("--chain-id", required=True)
    claim.add_argument("--producer", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "export":
            archive = Archive(_rpc_from_args(args), args.chain_id, args.producer)
            result = archive.export(args.epoch)
            write_atomic(args.out, result.manifest_bytes)
            print("status: ok")
            print(f"epoch: {args.epoch}")
            print(f"count: {result.meta.count}")
            print(f"root: {result.meta.root}")
            print(f"digest: {result.digest}")
            print(f"manifest: {args.out}")
            return 0

        if args.command == "receipt":
            text = read_limited(args.manifest, MANIFEST_MAX_BYTES, "manifest")
            payload = build_receipt_bytes(text, args.ordinal)
            write_atomic(args.out, payload)
            receipt = parse_receipt_text(payload.decode("utf-8"))
            print("status: ok")
            print(f"epoch: {receipt['epoch']}")
            print(f"ordinal: {receipt['ordinal']}")
            print(f"proof_bytes: {len(receipt['_proof_bytes'])}")
            print(f"receipt: {args.out}")
            return 0

        if args.command == "claim-args":
            text = read_limited(args.receipt, RECEIPT_MAX_BYTES, "receipt")
            receipt = parse_receipt_text(text)
            if receipt["chain_id"] != args.chain_id or receipt["producer"] != args.producer:
                _invalid("receipt domain does not match trusted configuration")
            result = build_claim_args(receipt)
            print("status: ok")
            print("func: Claim")
            print(f"source_epoch: {result['source_epoch']}")
            print(f"destination: {result['destination']}")
            print(f"ordinal: {result['ordinal']}")
            print(f"winner: {result['winner']}")
            print("args_json: " + json.dumps(result["args"], separators=(",", ":")))
            return 0

        text = read_limited(args.receipt, RECEIPT_MAX_BYTES, "receipt")
        receipt = parse_receipt_text(text)
        if receipt["chain_id"] != args.chain_id or receipt["producer"] != args.producer:
            _invalid("receipt domain does not match trusted configuration")
        archive = Archive(_rpc_from_args(args), args.chain_id, args.producer)
        result = archive.verify(
            receipt["epoch"],
            receipt["ordinal"],
            receipt["_record_bytes"],
            receipt["_proof_bytes"],
        )
        print("status: valid")
        print(f"epoch: {result.epoch}")
        print(f"ordinal: {result.ordinal}")
        print(f"epoch_status: {result.epoch_status}")
        print(f"count: {result.count}")
        print(f"root: {result.root}")
        return 0
    except ArchiveError as exc:
        print(f"status: {exc.code}", file=sys.stderr)
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
