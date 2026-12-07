import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import seasoncodec as sc  # noqa: E402


def load_vectors():
    return json.loads((ROOT / "fixtures/golden/vectors.json").read_text())


class TestBootstrap(unittest.TestCase):
    def test_bootstrap_matches_spec(self):
        v = load_vectors()["bootstrap"]
        rec0 = sc.decode_record_hex(v["record0_hex"])
        self.assertEqual(rec0.chain_id, "dev")
        self.assertEqual(rec0.producer, "gno.land/r/dev/seasonresults/v1")
        self.assertEqual(rec0.epoch, 1)
        self.assertEqual(rec0.ordinal, 0)
        self.assertEqual(rec0.match_id, "m1")
        self.assertEqual(rec0.player_a, "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5")
        self.assertEqual(rec0.player_b, "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj")
        self.assertEqual(rec0.outcome, 1)

        raw0 = sc.decode_hex(v["record0_hex"])
        self.assertEqual(sc.encode_hex(sc.compute_root([raw0])), v["root_record0"])

        batches = load_vectors()["batches"]["3"]
        raw3 = [sc.decode_hex(x) for x in batches["records_hex"]]
        self.assertEqual(sc.encode_hex(sc.compute_root(raw3)), v["root_three"])
        self.assertEqual(sc.encode_hex(b"".join(sc.get_proof(raw3, 2))), v["proof_ordinal_2_three"])

        ok = sc.verify_record_proof(sc.decode_hex(v["root_three"]), raw3[2], 2, 3, sc.decode_hex(v["proof_ordinal_2_three"]))
        self.assertTrue(ok)
        mut = bytearray(raw3[2])
        mut[-1] = 1
        ok2 = sc.verify_record_proof(sc.decode_hex(v["root_three"]), bytes(mut), 2, 3, sc.decode_hex(v["proof_ordinal_2_three"]))
        self.assertFalse(ok2)


class TestBatches(unittest.TestCase):
    def test_roots_and_proofs(self):
        vectors = load_vectors()
        for n in ("1", "2", "3", "17", "32"):
            batch = vectors["batches"][n]
            raws = [sc.decode_hex(x) for x in batch["records_hex"]]
            # decode/validate
            for i, raw in enumerate(raws):
                rec = sc.decode_record(raw)
                self.assertEqual(rec.ordinal, i)
            root = sc.compute_root(raws)
            self.assertEqual(sc.encode_hex(root), batch["root_hex"])
            for p in batch["proofs"]:
                ok = sc.verify_record_proof(root, sc.decode_hex(p["record_hex"]), p["ordinal"], batch["count"], sc.decode_hex(p["proof_hex"]))
                self.assertTrue(ok, msg=f"batch {n} ordinal {p['ordinal']}")
            if batch["count"] == 1:
                self.assertTrue(sc.verify_record_proof(root, raws[0], 0, 1, b""))
                with self.assertRaises(sc.CodecError):
                    sc.verify_record_proof(root, raws[0], 0, 1, b"\x00" * 32)


class TestDecodeRejects(unittest.TestCase):
    def base_record_bytes(self):
        v = load_vectors()["bootstrap"]
        return bytearray(sc.decode_hex(v["record0_hex"]))

    def test_reject_odd_hex_uppercase_whitespace_0x(self):
        v = load_vectors()["bootstrap"]["record0_hex"]
        with self.assertRaises(sc.CodecError):
            sc.decode_hex(v[:-1])
        with self.assertRaises(sc.CodecError):
            sc.decode_hex(v.upper())
        with self.assertRaises(sc.CodecError):
            sc.decode_hex(" " + v)
        with self.assertRaises(sc.CodecError):
            sc.decode_hex("0x" + v)
        # oversize record hex rejected before decode
        with self.assertRaises(sc.CodecError):
            sc.decode_record_hex("00" * (sc.MAX_RECORD_BYTES + 1))

    def test_reject_trailing_bytes(self):
        b = self.base_record_bytes() + b"\x00"
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_bad_length_prefix(self):
        b = self.base_record_bytes()
        # inflate chain_id length byte (offset 5)
        b[5] = 99
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_wrong_domain_chain_producer_epoch_ordinal(self):
        r = sc.decode_record_hex(load_vectors()["bootstrap"]["record0_hex"])
        # wrong chain/prod checked by caller via domain validation helper; record itself decodes
        # but manifest/receipt parsing and explicit domain check must reject
        with self.assertRaises(sc.CodecError):
            sc.verify_record_domain(r, "other", r.producer, r.epoch, r.ordinal)
        with self.assertRaises(sc.CodecError):
            sc.verify_record_domain(r, r.chain_id, "other", r.epoch, r.ordinal)
        with self.assertRaises(sc.CodecError):
            sc.verify_record_domain(r, r.chain_id, r.producer, 2, r.ordinal)
        with self.assertRaises(sc.CodecError):
            sc.verify_record_domain(r, r.chain_id, r.producer, r.epoch, 1)

    def test_reject_non_ascii(self):
        b = self.base_record_bytes()
        # replace a char in match id 'm1' -> non ascii
        # find match id position: prefix(5)+chainlen(1+3)+producerlen(1+31)+epoch8+ordinal1 = 50, match len at 50
        self.assertEqual(b[50], 2)
        b[51] = 0x80
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_bad_match_id(self):
        b = self.base_record_bytes()
        b[51] = ord('-')  # starts with '-'
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_bad_outcome_enum(self):
        b = self.base_record_bytes()
        b[-1] = 9
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_bad_ordinal_range(self):
        b = self.base_record_bytes()
        # ordinal at offset 5+1+3+1+31+8 = 49
        b[49] = 32
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b))

    def test_reject_invalid_addresses_and_same_address(self):
        r = sc.decode_record_hex(load_vectors()["bootstrap"]["record0_hex"])
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, "not-an-address", r.player_b, r.outcome))
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, r.player_a.upper(), r.player_b, r.outcome))
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, r.player_a, r.player_a, r.outcome))
        # wrong HRP but valid bech32 checksum/length-ish shape
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, "x1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqxa06sl", r.player_b, r.outcome))
        # wrong data length but valid bech32 checksum
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, "g1q6534q9", r.player_b, r.outcome))

    def test_reject_bad_epoch(self):
        r = sc.decode_record_hex(load_vectors()["bootstrap"]["record0_hex"])
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, 0, r.ordinal, r.match_id, r.player_a, r.player_b, r.outcome))
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, True, r.ordinal, r.match_id, r.player_a, r.player_b, r.outcome))
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, 1.0, r.ordinal, r.match_id, r.player_a, r.player_b, r.outcome))

    def test_reject_bad_outcome_type(self):
        r = sc.decode_record_hex(load_vectors()["bootstrap"]["record0_hex"])
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, r.player_a, r.player_b, True))
        with self.assertRaises(sc.CodecError):
            sc.encode_record(sc.Record(r.chain_id, r.producer, r.epoch, r.ordinal, r.match_id, r.player_a, r.player_b, 1.0))

    def test_reject_oversized_record_bytes(self):
        # craft by making producer huge is blocked by field max; total max also guarded
        b = self.base_record_bytes()
        with self.assertRaises(sc.CodecError):
            sc.decode_record(bytes(b) + b"a" * 400)


class TestProofRejects(unittest.TestCase):
    def test_wrong_sibling_count_and_mutations(self):
        v = load_vectors()["batches"]["3"]
        raws = [sc.decode_hex(x) for x in v["records_hex"]]
        root = sc.decode_hex(v["root_hex"])
        p2 = [p for p in v["proofs"] if p["ordinal"] == 2][0]
        proof = sc.decode_hex(p2["proof_hex"])
        # too few siblings
        with self.assertRaises(sc.CodecError):
            sc.verify_record_proof(root, raws[2], 2, 3, b"")
        # too many siblings
        with self.assertRaises(sc.CodecError):
            sc.verify_record_proof(root, raws[2], 2, 3, proof + b"\x00" * 32)
        # mutated proof
        bad = bytearray(proof)
        bad[0] ^= 0xFF
        self.assertFalse(sc.verify_record_proof(root, raws[2], 2, 3, bytes(bad)))
        # mutated record
        badr = bytearray(raws[2])
        badr[0] ^= 0xFF
        self.assertFalse(sc.verify_record_proof(root, bytes(badr), 2, 3, proof))
        # wrong root
        badroot = bytearray(root)
        badroot[0] ^= 0xFF
        self.assertFalse(sc.verify_record_proof(bytes(badroot), raws[2], 2, 3, proof))
        # wrong record bytes (different outcome) should not verify
        other = sc.encode_record(sc.Record("dev", "gno.land/r/dev/seasonresults/v1", 1, 2, "m3", "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5", "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj", 1))
        self.assertFalse(sc.verify_record_proof(root, other, 2, 3, proof))


class TestManifestReceipt(unittest.TestCase):
    def test_manifest_parse_and_digest(self):
        v = load_vectors()
        m = sc.parse_manifest_json(v["manifest"]["json"])
        self.assertEqual(m["count"], 3)
        self.assertEqual(sc.manifest_digest_hex(v["manifest"]["json"].encode("utf-8")), v["manifest"]["digest_hex"])

    def test_receipt_parse(self):
        v = load_vectors()
        r = sc.parse_receipt_json(json.dumps(v["receipt"]))
        self.assertEqual(r["ordinal"], 2)
        self.assertEqual(r["epoch"], 1)

    def test_duplicate_key_rejected(self):
        # duplicate key in manifest
        manifest = '{"format":"seasonledger-manifest-v1","format":"x"}'
        with self.assertRaises(sc.CodecError):
            sc._json_load_strict(manifest, 1024, "manifest")
        receipt = '{"format":"seasonledger-receipt-v1","format":"x"}'
        with self.assertRaises(sc.CodecError):
            sc._json_load_strict(receipt, 1024, "receipt")

    def test_oversized_rejected(self):
        big = '{"a":"' + ("x" * (sc.RECEIPT_MAX_BYTES + 10)) + '"}'
        with self.assertRaises(sc.CodecError):
            sc._json_load_strict(big, sc.RECEIPT_MAX_BYTES, "receipt")

    def test_manifest_rejects_unknown_or_bad_count_or_bad_root(self):
        v = load_vectors()
        m = json.loads(v["manifest"]["json"])
        m["extra"] = 1
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m))
        m2 = json.loads(v["manifest"]["json"])
        m2["count"] = 2
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m2))
        m3 = json.loads(v["manifest"]["json"])
        m3["root"] = "00" * 32
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m3))
        m4 = json.loads(v["manifest"]["json"])
        m4["epoch"] = "01"
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m4))
        m5 = json.loads(v["manifest"]["json"])
        m5["epoch"] = "१"  # non-ascii digit
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m5))
        m6 = json.loads(v["manifest"]["json"])
        m6["root"] = "AB" * 32
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m6))
        m7 = json.loads(v["manifest"]["json"])
        m7["records"][0] = "00" * (sc.MAX_RECORD_BYTES + 1)
        with self.assertRaises(sc.CodecError):
            sc.parse_manifest_json(json.dumps(m7))

    def test_receipt_rejects_domain_mismatch(self):
        v = load_vectors()
        r = dict(v["receipt"])
        r["ordinal"] = 1
        with self.assertRaises(sc.CodecError):
            sc.parse_receipt_json(json.dumps(r))
        r2 = dict(v["receipt"])
        r2["epoch"] = "01"
        with self.assertRaises(sc.CodecError):
            sc.parse_receipt_json(json.dumps(r2))
        r3 = dict(v["receipt"])
        r3["epoch"] = "¹"
        with self.assertRaises(sc.CodecError):
            sc.parse_receipt_json(json.dumps(r3))
        r4 = dict(v["receipt"])
        r4["proof"] = "AB"
        with self.assertRaises(sc.CodecError):
            sc.parse_receipt_json(json.dumps(r4))
        r5 = dict(v["receipt"])
        r5["record"] = "00" * (sc.MAX_RECORD_BYTES + 1)
        with self.assertRaises(sc.CodecError):
            sc.parse_receipt_json(json.dumps(r5))


if __name__ == "__main__":
    unittest.main()
