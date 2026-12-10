#!/usr/bin/env python3
"""Season Ledger public receipt portal (read-only, stdlib only).

Serves a small web UI and JSON adapter over the existing seasoncodec/seasonarchive
modules. Trusted chain/producer/RPC are pinned here; user input never selects them.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import seasonarchive as archive  # noqa: E402
import seasoncodec as codec  # noqa: E402

# Pinned trust anchor. User input does not select these.
RPC_URL = "https://rpc.onyx.testnets.gno.land:443"
CHAIN_ID = "onyx-1"
PRODUCER = "gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1"
WEB_BASE = "https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1"
QUALIFICATION_WEB = "https://onyx.testnets.gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonqualification/v1"
RPC_TIMEOUT = 6.0
RPC_RETRIES = 1
MAX_BODY = codec.RECEIPT_MAX_BYTES

# Known rounds map to existing fixture manifests (read-only). No copying.
ROUND_MANIFESTS = {
    1: ROOT / "fixtures/onyx/epoch-1/manifest.json",
    2: ROOT / "fixtures/onyx/epoch-2/manifest.json",
}

STATIC_DIR = Path(__file__).resolve().parent / "static"


class PortalError(Exception):
    def __init__(self, status: str, message: str, http: int = 400, **extra):
        super().__init__(message)
        self.status = status
        self.message = message
        self.http = http
        self.extra = extra


def _json_bytes(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")


def _epoch_text(value):
    """Epoch is int64 on-chain; keep it an exact decimal string in JSON for JS."""
    return None if value is None else str(value)


def _parse_route_uint(value: str, name: str, minimum: int, maximum: int) -> int:
    """Validate an ASCII decimal route segment before converting it to int."""
    if not value or len(value) > 19 or not value.isascii() or not value.isdigit():
        raise PortalError("invalid", f"{name} must be an ASCII decimal integer.", 400)
    number = int(value, 10)
    if number < minimum or number > maximum:
        raise PortalError("invalid", f"{name} is out of range.", 400)
    return number


def _client() -> archive.Archive:
    return archive.Archive(archive.RpcClient(RPC_URL, retries=RPC_RETRIES, timeout=RPC_TIMEOUT), CHAIN_ID, PRODUCER)


def _meta_dict(meta: archive.EpochMeta) -> dict:
    return {
        "epoch": str(meta.epoch),
        "status": meta.status,
        "count": meta.count,
        "root": meta.root,
        "sealed_height": str(meta.sealed_height),
        "prune_after": str(meta.prune_after),
        "manifest_digest": meta.manifest_digest,
        "pruned_height": str(meta.pruned_height),
    }


def _load_trusted_manifest(epoch: int, meta: archive.EpochMeta) -> dict:
    """Load a known local fixture manifest only when it matches on-chain metadata."""
    path = ROUND_MANIFESTS.get(epoch)
    if path is None:
        raise PortalError("archive_unavailable", "Trusted archive copy is not available for this round.", 404)
    try:
        with open(path, "rb") as handle:
            raw = handle.read(codec.MANIFEST_MAX_BYTES + 1)
    except OSError as exc:
        raise PortalError("archive_unavailable", f"Trusted archive copy could not be read: {exc}", 404)
    if len(raw) > codec.MANIFEST_MAX_BYTES:
        raise PortalError("archive_unavailable", "Trusted archive copy exceeds the manifest size limit.", 404)
    digest = codec.manifest_digest_hex(raw)
    if not meta.manifest_digest or digest != meta.manifest_digest:
        raise PortalError(
            "archive_unavailable",
            "Local archive copy digest does not match the on-chain confirmed digest; receipt download is disabled.",
            409,
            manifest_digest=digest,
            onchain_manifest_digest=meta.manifest_digest,
        )
    try:
        manifest = codec.parse_manifest_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, codec.CodecError) as exc:
        raise PortalError("archive_unavailable", f"Local archive copy is not a valid manifest: {exc}", 409)
    if (
        manifest["chain_id"] != CHAIN_ID
        or manifest["producer"] != PRODUCER
        or manifest["epoch"] != epoch
        or manifest["count"] != meta.count
        or manifest["root"] != meta.root
    ):
        raise PortalError(
            "archive_unavailable",
            "Local archive copy does not match on-chain round metadata; receipt download is disabled.",
            409,
        )
    # parse_manifest_json already re-derives the Merkle root from the records and
    # rejects a mismatch with the manifest's root field.
    if manifest["root"] != meta.root:
        raise PortalError("archive_unavailable", "Local archive copy root mismatch.", 409)
    return {"manifest": manifest, "digest": digest, "bytes": raw}


def _record_view(manifest: dict) -> list[dict]:
    return [
        {
            "ordinal": rec.ordinal,
            "match_id": rec.match_id,
            "player_a": rec.player_a,
            "player_b": rec.player_b,
            "outcome": rec.outcome,
        }
        for rec in manifest["_decoded"]
    ]


def round_payload(epoch: int) -> dict:
    if epoch < 1 or epoch > codec.MAX_EPOCH:
        raise PortalError("invalid", "Round id is out of range.", 400)
    arch = _client()
    try:
        arch.ensure_chain()
    except archive.InvalidData as exc:
        raise PortalError("rpc_unavailable", str(exc), 503)
    except archive.RpcUnavailable as exc:
        raise PortalError("rpc_unavailable", str(exc), 503)
    try:
        meta = arch.epoch_meta(epoch)
    except archive.EpochMissing as exc:
        raise PortalError("epoch_missing", str(exc), 404)
    except archive.RpcUnavailable as exc:
        raise PortalError("rpc_unavailable", str(exc), 503)
    except archive.InvalidData as exc:
        raise PortalError("invalid", str(exc), 502)

    payload = {
        "status": "ok",
        "round": _meta_dict(meta),
        "links": {
            "gnoweb": f"{WEB_BASE}:epoch/{epoch}",
            "qualification": QUALIFICATION_WEB,
        },
        "archive": {"status": "unavailable", "message": "No trusted archive copy is configured for this round."},
        "records": [],
    }

    trusted = None
    try:
        trusted = _load_trusted_manifest(epoch, meta)
    except PortalError as exc:
        payload["archive"] = {"status": exc.status, "message": exc.message, **exc.extra}
    else:
        payload["archive"] = {
            "status": "available",
            "message": "Manifest digest matches on-chain metadata. Receipts are built from this trusted local copy.",
            "manifest_digest": trusted["digest"],
            "record_count": len(trusted["manifest"]["records"]),
        }
        payload["records"] = _record_view(trusted["manifest"])
    return payload


def receipt_payload(epoch: int, ordinal: int) -> tuple[dict, bytes]:
    base = round_payload(epoch)
    if base["archive"]["status"] != "available":
        raise PortalError(
            "archive_unavailable",
            base["archive"].get("message") or "Trusted archive copy is not available.",
            409,
        )
    meta = archive.parse_epoch_meta(epoch, base["round"])
    trusted = _load_trusted_manifest(epoch, meta)
    manifest_text = trusted["bytes"].decode("utf-8")
    try:
        receipt_bytes = archive.build_receipt_bytes(manifest_text, ordinal)
        receipt = archive.parse_receipt_text(receipt_bytes.decode("utf-8"))
    except (archive.InvalidData, codec.CodecError) as exc:
        raise PortalError("invalid", str(exc), 400)

    record = receipt["_record"]
    info = {
        "status": "ok",
        "epoch": str(epoch),
        "ordinal": ordinal,
        "match_id": record.match_id,
        "filename": f"seasonledger-epoch-{epoch}-ordinal-{ordinal}-receipt.json",
    }
    return info, receipt_bytes


def verify_receipt_text(text: str) -> dict:
    if not isinstance(text, str) or not text:
        return {
            "status": "invalid",
            "message": "Receipt JSON is required.",
            "verified_epoch": None,
        }
    raw = text.encode("utf-8")
    if len(raw) > codec.RECEIPT_MAX_BYTES:
        return {
            "status": "invalid",
            "message": f"Receipt exceeds {codec.RECEIPT_MAX_BYTES} bytes.",
            "verified_epoch": None,
        }

    try:
        receipt = archive.parse_receipt_text(text)
    except (archive.InvalidData, codec.CodecError) as exc:
        return {
            "status": "invalid",
            "message": str(exc),
            "verified_epoch": None,
        }

    # Domain must match pinned trusted config before any network trust decision.
    if receipt["chain_id"] != CHAIN_ID or receipt["producer"] != PRODUCER:
        return {
            "status": "invalid",
            "message": "Receipt domain does not match the pinned chain/producer.",
            "verified_epoch": _epoch_text(receipt.get("epoch")),
            "receipt_chain_id": receipt.get("chain_id"),
            "receipt_producer": receipt.get("producer"),
        }

    arch = _client()
    try:
        result = arch.verify(
            receipt["epoch"],
            receipt["ordinal"],
            receipt["_record_bytes"],
            receipt["_proof_bytes"],
        )
    except archive.EpochMissing as exc:
        return {
            "status": "epoch_missing",
            "message": str(exc),
            "verified_epoch": _epoch_text(receipt["epoch"]),
        }
    except archive.EpochNotSealed as exc:
        return {
            "status": "not_verifiable",
            "message": str(exc),
            "verified_epoch": _epoch_text(receipt["epoch"]),
        }
    except archive.RpcUnavailable as exc:
        return {
            "status": "rpc_unavailable",
            "message": str(exc),
            "verified_epoch": _epoch_text(receipt["epoch"]),
        }
    except (archive.InvalidData, codec.CodecError) as exc:
        return {
            "status": "invalid",
            "message": str(exc),
            "verified_epoch": _epoch_text(receipt["epoch"]),
        }

    record = receipt["_record"]
    outcome_name = {1: "player_a_win", 2: "player_b_win", 3: "draw"}.get(record.outcome, "unknown")
    # A valid proof means the record was published in the committed round.
    # Eligibility/qualification is a separate state.
    return {
        "status": "valid",
        "message": "Proof matches the on-chain root for the verified epoch. This confirms inclusion; it does not by itself mean the receipt is still claim-eligible.",
        "verified_epoch": _epoch_text(result.epoch),
        "epoch_status": result.epoch_status,
        "ordinal": result.ordinal,
        "count": result.count,
        "root": result.root,
        "match_id": record.match_id,
        "player_a": record.player_a,
        "player_b": record.player_b,
        "outcome": record.outcome,
        "outcome_name": outcome_name,
        "claim_eligible_by_outcome": record.outcome in (codec.OUTCOME_PLAYER_A_WIN, codec.OUTCOME_PLAYER_B_WIN),
        "claim_note": "Draw receipts can verify but are not qualification-eligible." if record.outcome == codec.OUTCOME_DRAW else "Only the winning player can claim qualification; replay/signer rules are enforced on-chain.",
    }


def load_example(name: str) -> dict:
    examples = {
        "valid-r1-ordinal-0": {
            "label": "Valid receipt (round 1, smoke-01)",
            "path": ROOT / "fixtures/onyx/epoch-1/receipt-0.json",
            "kind": "valid",
        },
        "mutated-r1-ordinal-0": {
            "label": "Mutated receipt (round 1, tampered match_id)",
            "path": ROOT / "fixtures/onyx/epoch-1/receipt-mutated.json",
            "kind": "mutated",
        },
    }
    if name not in examples:
        raise PortalError("invalid", "Unknown example.", 404)
    entry = examples[name]
    text = entry["path"].read_text(encoding="utf-8")
    # sanity parse only for metadata; verification still runs through same path
    try:
        receipt = archive.parse_receipt_text(text)
        meta = {"epoch": receipt["epoch"], "ordinal": receipt["ordinal"]}
    except Exception:
        meta = {}
    return {"name": name, "label": entry["label"], "kind": entry["kind"], "receipt_text": text, **meta}


def list_examples() -> list[dict]:
    return [load_example("valid-r1-ordinal-0"), load_example("mutated-r1-ordinal-0")]


def config_payload() -> dict:
    return {
        "status": "ok",
        "chain_id": CHAIN_ID,
        "producer": PRODUCER,
        "rpc": RPC_URL,
        "gnoweb": WEB_BASE,
        "qualification": QUALIFICATION_WEB,
        "rounds": sorted(ROUND_MANIFESTS.keys()),
    }


class PortalHandler(BaseHTTPRequestHandler):
    server_version = "SeasonLedgerPortal/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        # Avoid logging request bodies; keep default request-line logging minimal.
        sys.stderr.write("%s - - [%s] %s\n" % (self.address_string(), self.log_date_time_string(), fmt % args))

    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, obj: dict) -> None:
        self._send(status, _json_bytes(obj), "application/json; charset=utf-8")

    def _send_error_json(self, err: PortalError) -> None:
        payload = {"status": err.status, "message": err.message}
        payload.update(err.extra)
        self._send_json(err.http, payload)

    def _read_body(self, limit: int = MAX_BODY) -> bytes:
        length = self.headers.get("Content-Length")
        if length is None:
            raise PortalError("invalid", "Content-Length is required.", 411)
        try:
            size = int(length)
        except ValueError:
            raise PortalError("invalid", "Invalid Content-Length.", 400)
        if size < 0 or size > limit:
            raise PortalError("invalid", f"Request body exceeds {limit} bytes.", 413)
        return self.rfile.read(size)

    def _serve_static(self, path: str) -> None:
        # only serve known files from STATIC_DIR
        name = path.lstrip("/")
        if not name:
            name = "index.html"
        allowed = {"index.html", "styles.css", "app.js"}
        if name not in allowed:
            raise PortalError("not_found", "Not found.", 404)
        file_path = (STATIC_DIR / name).resolve()
        if STATIC_DIR.resolve() not in file_path.parents and file_path != STATIC_DIR.resolve():
            raise PortalError("not_found", "Not found.", 404)
        if not file_path.is_file():
            raise PortalError("not_found", "Not found.", 404)
        data = file_path.read_bytes()
        ctype = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    def _route_get(self, path: str):
        if path == "/" or path == "/index.html":
            return self._serve_static("index.html")
        if path == "/styles.css":
            return self._serve_static("styles.css")
        if path == "/app.js":
            return self._serve_static("app.js")
        if path == "/api/config":
            return self._send_json(200, config_payload())
        if path == "/api/examples":
            return self._send_json(200, {"status": "ok", "examples": list_examples()})

        parts = [p for p in path.split("/") if p]
        if len(parts) == 2 and parts[0] == "round":
            # SPA route
            _parse_route_uint(parts[1], "Round id", 1, codec.MAX_EPOCH)
            return self._serve_static("index.html")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "round":
            epoch = _parse_route_uint(parts[2], "Round id", 1, codec.MAX_EPOCH)
            return self._send_json(200, round_payload(epoch))
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "example":
            # /api/example/<name>/receipt
            name = parts[2]
            if parts[3] != "receipt":
                raise PortalError("not_found", "Not found.", 404)
            ex = load_example(name)
            body = ex["receipt_text"].encode("utf-8")
            name_part = ex["name"]
            return self._send(200, body, "application/json; charset=utf-8", {
                "Content-Disposition": f'attachment; filename="{name_part}.json"'
            })
        if len(parts) == 6 and parts[0] == "api" and parts[1] == "round" and parts[3] == "receipt":
            if parts[5] != "download":
                raise PortalError("not_found", "Not found.", 404)
            epoch = _parse_route_uint(parts[2], "Round id", 1, codec.MAX_EPOCH)
            ordinal = _parse_route_uint(parts[4], "Ordinal", 0, codec.MAX_LEAF_COUNT - 1)
            info, receipt_bytes = receipt_payload(epoch, ordinal)
            return self._send(200, receipt_bytes, "application/json; charset=utf-8", {
                "Content-Disposition": f'attachment; filename="{info["filename"]}"'
            })

        raise PortalError("not_found", "Not found.", 404)

    def _route_post(self, path: str):
        if path == "/api/verify":
            raw = self._read_body()
            try:
                receipt_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise PortalError("invalid", "Receipt body must be valid UTF-8.", 400)
            # do not store/log receipt_text
            return self._send_json(200, verify_receipt_text(receipt_text))

        if path.startswith("/api/example/") and path.endswith("/verify"):
            parts = [p for p in path.split("/") if p]
            # /api/example/<name>/verify
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "example" and parts[3] == "verify":
                ex = load_example(parts[2])
                result = verify_receipt_text(ex["receipt_text"])
                result["example"] = ex["name"]
                result["example_label"] = ex["label"]
                return self._send_json(200, result)

        raise PortalError("not_found", "Not found.", 404)

    def do_GET(self):  # noqa: N802
        try:
            parsed = urlparse(self.path)
            self._route_get(parsed.path)
        except PortalError as exc:
            self._send_error_json(exc)
        except Exception as exc:
            self._send_error_json(PortalError("internal_error", "Internal server error.", 500))

    def do_POST(self):  # noqa: N802
        try:
            parsed = urlparse(self.path)
            self._route_post(parsed.path)
        except PortalError as exc:
            self._send_error_json(exc)
        except Exception:
            self._send_error_json(PortalError("internal_error", "Internal server error.", 500))


def serve(host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), PortalHandler)
    return httpd


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Season Ledger receipt portal")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args(argv)
    httpd = serve(args.host, args.port)
    print(f"Season Ledger portal: http://{args.host}:{args.port}/round/1")
    print(f"Pinned RPC: {RPC_URL}")
    print(f"Pinned producer: {PRODUCER}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
