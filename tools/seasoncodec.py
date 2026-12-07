"""Season Ledger v1 codec/oracle (stdlib only).

Independent reference implementation for record encoding/decoding,
Merkle root/proof, manifest/receipt parsing, and fixture generation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

DOMAIN_PREFIX = b"SLGR"
VERSION = 1

OUTCOME_PLAYER_A_WIN = 1
OUTCOME_PLAYER_B_WIN = 2
OUTCOME_DRAW = 3

MAX_CHAIN_ID_LEN = 64
MAX_PRODUCER_LEN = 128
MAX_MATCH_ID_LEN = 32
MAX_ADDRESS_LEN = 64
MAX_RECORD_BYTES = 372
MAX_PROOF_BYTES = 160
MAX_LEAF_COUNT = 32
MAX_EPOCH = (1 << 63) - 1

MANIFEST_FORMAT = "seasonledger-manifest-v1"
RECEIPT_FORMAT = "seasonledger-receipt-v1"
MANIFEST_MAX_BYTES = 32 * 1024
RECEIPT_MAX_BYTES = 4 * 1024


class CodecError(ValueError):
    pass


@dataclass(frozen=True)
class Record:
    chain_id: str
    producer: str
    epoch: int
    ordinal: int
    match_id: str
    player_a: str
    player_b: str
    outcome: int


def err(msg: str) -> None:
    raise CodecError(msg)


def is_ascii(s: str) -> bool:
    try:
        s.encode("ascii")
    except UnicodeEncodeError:
        return False
    return True


def is_lowercase_bech32(s: str) -> bool:
    if not is_ascii(s):
        return False
    if any("A" <= c <= "Z" for c in s):
        return False
    if any(not ("a" <= c <= "z" or "0" <= c <= "9" or c == "1") for c in s):
        return False
    sep = s.rfind("1")
    if sep < 1 or sep + 1 + 6 > len(s):
        return False
    return True


def bech32_polymod(values: list[int]) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk


def bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BECH32_REV = {c: i for i, c in enumerate(BECH32_CHARSET)}


def bech32_verify(s: str) -> bool:
    # canonical lowercase only
    if not is_lowercase_bech32(s):
        return False
    pos = s.rfind("1")
    hrp = s[:pos]
    data_part = s[pos + 1 :]
    if not hrp or len(data_part) < 6:
        return False
    try:
        data = [BECH32_REV[c] for c in data_part]
    except KeyError:
        return False
    return bech32_polymod(bech32_hrp_expand(hrp) + data) == 1


def validate_address(value: str, name: str) -> None:
    if not isinstance(value, str):
        err(f"{name} must be string")
    if len(value) < 1 or len(value) > MAX_ADDRESS_LEN:
        err(f"invalid {name} length")
    if not is_ascii(value):
        err(f"{name} must be ASCII")
    if not is_lowercase_bech32(value):
        err(f"{name} must be canonical lowercase bech32")
    # Gno address: hrp "g" + 20-byte payload (38 chars) + 6-char checksum = 40 chars total.
    if not value.startswith("g1") or len(value) != 40:
        err(f"{name} is not a valid address")
    pos = value.rfind("1")
    hrp = value[:pos]
    data_part = value[pos + 1:]
    if hrp != "g" or len(data_part) != 38:
        err(f"{name} is not a valid address")
    if not bech32_verify(value):
        err(f"{name} is not a valid address")


def validate_match_id(value: str) -> None:
    if not isinstance(value, str) or len(value) < 1 or len(value) > MAX_MATCH_ID_LEN:
        err("invalid match_id length")
    if not is_ascii(value):
        err("match_id must be ASCII")
    for i, c in enumerate(value):
        ok = ("a" <= c <= "z") or ("0" <= c <= "9") or (i > 0 and c in "_-")
        if not ok:
            err("invalid match_id")


def validate_chain_id(value: str) -> None:
    if not isinstance(value, str) or len(value) < 1 or len(value) > MAX_CHAIN_ID_LEN:
        err("invalid chain_id length")
    if not is_ascii(value):
        err("chain_id must be ASCII")


def validate_producer(value: str) -> None:
    if not isinstance(value, str) or len(value) < 1 or len(value) > MAX_PRODUCER_LEN:
        err("invalid producer length")
    if not is_ascii(value):
        err("producer must be ASCII")


def validate_record(r: Record) -> None:
    validate_chain_id(r.chain_id)
    validate_producer(r.producer)
    if not isinstance(r.epoch, int) or isinstance(r.epoch, bool) or r.epoch < 1 or r.epoch > MAX_EPOCH:
        err("epoch out of range")
    if not isinstance(r.ordinal, int) or isinstance(r.ordinal, bool) or r.ordinal < 0 or r.ordinal > MAX_LEAF_COUNT - 1:
        err("ordinal out of range")
    validate_match_id(r.match_id)
    validate_address(r.player_a, "player_a")
    validate_address(r.player_b, "player_b")
    if r.player_a == r.player_b:
        err("player addresses must differ")
    if not isinstance(r.outcome, int) or isinstance(r.outcome, bool) or r.outcome not in (OUTCOME_PLAYER_A_WIN, OUTCOME_PLAYER_B_WIN, OUTCOME_DRAW):
        err("invalid outcome")

def encode_record(r: Record) -> bytes:
    validate_record(r)
    out = bytearray()
    out += DOMAIN_PREFIX
    out.append(VERSION)
    out += _encode_u8_string(r.chain_id)
    out += _encode_u8_string(r.producer)
    out += _encode_u64(r.epoch)
    out.append(r.ordinal)
    out += _encode_u8_string(r.match_id)
    out += _encode_u8_string(r.player_a)
    out += _encode_u8_string(r.player_b)
    out.append(r.outcome)
    if len(out) > MAX_RECORD_BYTES:
        err("record too large")
    return bytes(out)


def _encode_u8_string(s: str) -> bytes:
    b = s.encode("ascii")
    if len(b) > 255:
        err("string too long")
    return bytes([len(b)]) + b


def _encode_u64(v: int) -> bytes:
    return v.to_bytes(8, "big")


def decode_record(b: bytes) -> Record:
    if not isinstance(b, (bytes, bytearray)):
        err("record bytes required")
    b = bytes(b)
    if len(b) > MAX_RECORD_BYTES:
        err("record too large")
    if len(b) < 5:
        err("record too short")
    if b[:4] != DOMAIN_PREFIX:
        err("invalid domain prefix")
    if b[4] != VERSION:
        err("invalid version")
    off = 5
    chain_id, off = _read_u8_string(b, off, 1, MAX_CHAIN_ID_LEN, "chain_id")
    producer, off = _read_u8_string(b, off, 1, MAX_PRODUCER_LEN, "producer")
    if len(b) < off + 8:
        err("truncated epoch")
    epoch = int.from_bytes(b[off:off+8], "big")
    off += 8
    if len(b) < off + 1:
        err("truncated ordinal")
    ordinal = b[off]
    off += 1
    match_id, off = _read_u8_string(b, off, 1, MAX_MATCH_ID_LEN, "match_id")
    player_a, off = _read_u8_string(b, off, 1, MAX_ADDRESS_LEN, "player_a")
    player_b, off = _read_u8_string(b, off, 1, MAX_ADDRESS_LEN, "player_b")
    if len(b) < off + 1:
        err("truncated outcome")
    outcome = b[off]
    off += 1
    if off != len(b):
        err("trailing bytes")
    r = Record(chain_id, producer, epoch, ordinal, match_id, player_a, player_b, outcome)
    validate_record(r)
    return r


def _read_u8_string(b: bytes, off: int, min_len: int, max_len: int, name: str) -> tuple[str, int]:
    if len(b) < off + 1:
        err(f"truncated {name} length")
    n = b[off]
    if n < min_len or n > max_len:
        err(f"invalid {name} length")
    if len(b) < off + 1 + n:
        err(f"truncated {name}")
    raw = b[off + 1:off + 1 + n]
    try:
        s = raw.decode("ascii")
    except UnicodeDecodeError:
        err(f"{name} must be ASCII")
    return s, off + 1 + n


def decode_record_hex(hex_str: str) -> Record:
    return decode_record(decode_hex_max(hex_str, MAX_RECORD_BYTES, "record_hex"))


def encode_hex(b: bytes) -> str:
    return b.hex()


def decode_hex(s: str) -> bytes:
    if not isinstance(s, str):
        err("hex must be string")
    if len(s) % 2 != 0:
        err("hex length must be even")
    # reject uppercase, whitespace, 0x
    for c in s:
        if not (("0" <= c <= "9") or ("a" <= c <= "f")):
            err("invalid hex character")
    try:
        return bytes.fromhex(s)
    except ValueError:
        err("invalid hex")


def decode_hex_fixed(s: str, expected_len: int, name: str) -> bytes:
    if not isinstance(s, str):
        err(f"{name} must be string")
    expected_chars = expected_len * 2
    if len(s) != expected_chars:
        err(f"invalid {name} length")
    b = decode_hex(s)
    if len(b) != expected_len:
        err(f"invalid {name} length")
    return b


def decode_hex_max(s: str, max_len: int, name: str) -> bytes:
    if not isinstance(s, str):
        err(f"{name} must be string")
    if len(s) > max_len * 2:
        err(f"{name} too large")
    b = decode_hex(s)
    if len(b) > max_len:
        err(f"{name} too large")
    return b


def parse_ascii_uint(s: str, name: str, min_value: int, max_value: int) -> int:
    if not isinstance(s, str):
        err(f"{name} must be string")
    if len(s) < 1 or len(s) > 19:
        err(f"{name} must be canonical decimal string")
    if s[0] == "0":
        err(f"{name} must be canonical decimal string")
    for c in s:
        if c < "0" or c > "9":
            err(f"{name} must be canonical decimal string")
    n = int(s, 10)
    if n < min_value or n > max_value:
        err(f"{name} out of range")
    return n

# Merkle (Tendermint simple merkle, matching crypto/merkle.HashFromByteSlices)


def leaf_hash(leaf: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + leaf).digest()


def inner_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def encode_merkle_input(records: list[bytes]) -> bytes:
    if not isinstance(records, list) or len(records) < 1 or len(records) > MAX_LEAF_COUNT:
        err("invalid record count")
    out = bytearray()
    out += len(records).to_bytes(4, "big")
    for r in records:
        if not isinstance(r, (bytes, bytearray)) or len(r) < 1 or len(r) > MAX_RECORD_BYTES:
            err("invalid record length")
        r = bytes(r)
        out += len(r).to_bytes(4, "big")
        out += r
    return bytes(out)


def hash_from_byte_slices(records: list[bytes]) -> bytes:
    # records are raw record bytes (not prehashed)
    if len(records) == 0:
        return b""
    if len(records) == 1:
        return leaf_hash(records[0])
    k = largest_power_of_two_less_than(len(records))
    left = hash_from_byte_slices(records[:k])
    right = hash_from_byte_slices(records[k:])
    return inner_hash(left, right)


def compute_root(records: list[bytes]) -> bytes:
    # validates count/lengths via encode_merkle_input
    encode_merkle_input(records)
    root = hash_from_byte_slices(records)
    if len(root) != 32:
        err("unexpected root length")
    return root


def largest_power_of_two_less_than(n: int) -> int:
    k = 1
    while k * 2 < n:
        k *= 2
    return k


def get_proof(records: list[bytes], index: int) -> list[bytes]:
    if len(records) < 1 or len(records) > MAX_LEAF_COUNT:
        err("invalid record count")
    if index < 0 or index >= len(records):
        err("invalid ordinal")
    # return siblings leaf-to-root
    return _proof(records, index)


def _proof(records: list[bytes], index: int) -> list[bytes]:
    total = len(records)
    if total == 1:
        return []
    k = largest_power_of_two_less_than(total)
    if index < k:
        left_proof = _proof(records[:k], index)
        right_hash = hash_from_byte_slices(records[k:])
        return left_proof + [right_hash]
    else:
        right_proof = _proof(records[k:], index - k)
        left_hash = hash_from_byte_slices(records[:k])
        return right_proof + [left_hash]


def verify_record_proof(root: bytes, record: bytes, ordinal: int, count: int, proof: bytes) -> bool:
    if not isinstance(root, (bytes, bytearray)) or len(root) != 32:
        err("invalid root length")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1 or count > MAX_LEAF_COUNT:
        err("invalid count")
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 0 or ordinal >= count:
        err("invalid ordinal")
    if not isinstance(record, (bytes, bytearray)) or len(record) < 1 or len(record) > MAX_RECORD_BYTES:
        err("invalid record length")
    if not isinstance(proof, (bytes, bytearray)) or len(proof) % 32 != 0:
        err("invalid proof length")
    if len(proof) > MAX_PROOF_BYTES:
        err("proof too large")
    proof = bytes(proof)
    if count == 1:
        if len(proof) != 0:
            err("singleton proof must be empty")
        return leaf_hash(bytes(record)) == bytes(root)
    expected = expected_proof_len(ordinal, count)
    if len(proof) != expected * 32:
        err("wrong proof sibling count")
    # Tendermint SimpleProof carries siblings from leaf-to-root, but the hash is
    # computed by recursing from root-to-leaf (aunts consumed from the end).
    aunts = [proof[i:i+32] for i in range(0, len(proof), 32)]
    computed = _compute_hash_from_aunts(ordinal, count, leaf_hash(bytes(record)), aunts)
    return computed == bytes(root)


def _compute_hash_from_aunts(index: int, total: int, leaf: bytes, aunts: list[bytes]) -> bytes:
    if index >= total or index < 0 or total <= 0:
        err("invalid proof shape")
    if total == 1:
        if len(aunts) != 0:
            err("singleton proof must be empty")
        return leaf
    if len(aunts) == 0:
        err("missing proof siblings")
    k = largest_power_of_two_less_than(total)
    if index < k:
        left = _compute_hash_from_aunts(index, k, leaf, aunts[:-1])
        if left is None:
            return None
        return inner_hash(left, aunts[-1])
    right = _compute_hash_from_aunts(index - k, total - k, leaf, aunts[:-1])
    if right is None:
        return None
    return inner_hash(aunts[-1], right)


def expected_proof_len(index: int, total: int) -> int:
    n = 0
    idx = index
    t = total
    while t > 1:
        k = largest_power_of_two_less_than(t)
        if idx < k:
            n += 1
            t = k
        else:
            n += 1
            idx = idx - k
            t = t - k
    return n

# JSON parsing with duplicate-key rejection and size limits

def _json_load_strict(text: str, max_bytes: int, name: str) -> Any:
    if not isinstance(text, str):
        err(f"{name} must be string")
    raw = text.encode("utf-8")
    if len(raw) > max_bytes:
        err(f"{name} too large")

    def object_pairs_hook(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                err(f"duplicate key: {k}")
            obj[k] = v
        return obj

    try:
        value = json.loads(text, object_pairs_hook=object_pairs_hook)
    except json.JSONDecodeError as e:
        err(f"invalid {name} json: {e.msg}")
    return value


def parse_manifest_json(text: str) -> dict:
    v = _json_load_strict(text, MANIFEST_MAX_BYTES, "manifest")
    if not isinstance(v, dict):
        err("manifest must be object")
    allowed = {"format", "chain_id", "producer", "epoch", "count", "root", "records"}
    for k in v.keys():
        if k not in allowed:
            err(f"unknown manifest field: {k}")
    for k in allowed:
        if k not in v:
            err(f"missing manifest field: {k}")
    if v["format"] != MANIFEST_FORMAT:
        err("invalid manifest format")
    validate_chain_id(v["chain_id"])
    validate_producer(v["producer"])
    epoch_n = parse_ascii_uint(v["epoch"], "epoch", 1, MAX_EPOCH)
    count = v["count"]
    if not isinstance(count, int) or isinstance(count, bool) or count < 1 or count > MAX_LEAF_COUNT:
        err("invalid count")
    root = v["root"]
    root_b = decode_hex_fixed(root, 32, "root")
    records = v["records"]
    if not isinstance(records, list):
        err("records must be array")
    if len(records) != count:
        err("record count mismatch")
    seen_match = set()
    decoded_records = []
    rec_bytes = []
    for i, rec_hex in enumerate(records):
        if not isinstance(rec_hex, str):
            err("record must be hex string")
        rb = decode_hex_max(rec_hex, MAX_RECORD_BYTES, "record")
        rec = decode_record(rb)
        if rec.chain_id != v["chain_id"] or rec.producer != v["producer"] or rec.epoch != epoch_n or rec.ordinal != i:
            err("record domain mismatch")
        if rec.match_id in seen_match:
            err("duplicate match_id")
        seen_match.add(rec.match_id)
        decoded_records.append(rec)
        rec_bytes.append(rb)
    computed = compute_root(rec_bytes)
    if computed != root_b:
        err("manifest root mismatch")
    return {
        "format": v["format"],
        "chain_id": v["chain_id"],
        "producer": v["producer"],
        "epoch": epoch_n,
        "count": count,
        "root": root,
        "records": records,
        "_decoded": decoded_records,
    }


def canonical_manifest_bytes(obj: dict) -> bytes:
    # exact contract: UTF-8 JSON without spaces, keys lexicographically ordered, exactly one LF at end.
    # obj must contain only the required fields.
    required = ["chain_id", "count", "epoch", "format", "producer", "records", "root"]
    # Build with ordered keys lexicographically.
    ordered = {k: obj[k] for k in required}
    s = json.dumps(ordered, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    # sort_keys=True gives lexicographic order; required list is same.
    return (s + "\n").encode("utf-8")


def manifest_digest_hex(manifest_bytes: bytes) -> str:
    return hashlib.sha256(manifest_bytes).hexdigest()


def parse_receipt_json(text: str) -> dict:
    v = _json_load_strict(text, RECEIPT_MAX_BYTES, "receipt")
    if not isinstance(v, dict):
        err("receipt must be object")
    allowed = {"format", "chain_id", "producer", "epoch", "ordinal", "record", "proof"}
    for k in v.keys():
        if k not in allowed:
            err(f"unknown receipt field: {k}")
    for k in allowed:
        if k not in v:
            err(f"missing receipt field: {k}")
    if v["format"] != RECEIPT_FORMAT:
        err("invalid receipt format")
    validate_chain_id(v["chain_id"])
    validate_producer(v["producer"])
    epoch_n = parse_ascii_uint(v["epoch"], "epoch", 1, MAX_EPOCH)
    ordinal = v["ordinal"]
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 0 or ordinal > MAX_LEAF_COUNT - 1:
        err("invalid ordinal")
    record_b = decode_hex_max(v["record"], MAX_RECORD_BYTES, "record")
    rec = decode_record(record_b)
    if rec.chain_id != v["chain_id"] or rec.producer != v["producer"] or rec.epoch != epoch_n or rec.ordinal != ordinal:
        err("receipt domain mismatch")
    proof_b = decode_hex_max(v["proof"], MAX_PROOF_BYTES, "proof")
    if len(proof_b) % 32 != 0:
        err("invalid proof length")
    return {
        "format": v["format"],
        "chain_id": v["chain_id"],
        "producer": v["producer"],
        "epoch": epoch_n,
        "ordinal": ordinal,
        "record": v["record"],
        "proof": v["proof"],
        "_record": rec,
        "_record_bytes": record_b,
        "_proof_bytes": proof_b,
    }

def verify_record_domain(r: Record, chain_id: str, producer: str, epoch: int, ordinal: int) -> None:
    if r.chain_id != chain_id:
        err("chain_id mismatch")
    if r.producer != producer:
        err("producer mismatch")
    if r.epoch != epoch:
        err("epoch mismatch")
    if r.ordinal != ordinal:
        err("ordinal mismatch")
