#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path

from seasoncodec import (
    Record,
    compute_root,
    encode_hex,
    encode_record,
    get_proof,
    manifest_digest_hex,
    canonical_manifest_bytes,
)

ROOT = Path(__file__).resolve().parents[1]
VECTORS_JSON = ROOT / "fixtures/golden/vectors.json"
GNO_GEN = ROOT / "gno/codec/vectors_gen_test.gno"

PLAYER_A = "g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"
PLAYER_B = "g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj"
CHAIN = "dev"
PRODUCER = "gno.land/r/dev/seasonresults/v1"


def rec(ordinal: int, match: str, outcome: int, epoch: int = 1) -> Record:
    return Record(CHAIN, PRODUCER, epoch, ordinal, match, PLAYER_A, PLAYER_B, outcome)


def make_batch(n: int) -> list[Record]:
    out = []
    for i in range(n):
        # outcomes cycle 1,2,3 but keep deterministic
        outcome = (i % 3) + 1
        match = f"m{i+1}"
        out.append(rec(i, match, outcome))
    return out


def proof_obj(records: list[Record], ordinal: int) -> dict:
    raw = [encode_record(r) for r in records]
    root = compute_root(raw)
    proof = b"".join(get_proof(raw, ordinal))
    return {
        "ordinal": ordinal,
        "record_hex": encode_hex(raw[ordinal]),
        "proof_hex": encode_hex(proof),
        "proof_siblings": len(proof) // 32,
    }


def build_vectors() -> dict:
    # bootstrap from spec appendix
    bootstrap_records = [rec(0, "m1", 1), rec(1, "m2", 2), rec(2, "m3", 3)]
    bootstrap_raw = [encode_record(r) for r in bootstrap_records]
    bootstrap = {
        "chain_id": CHAIN,
        "producer": PRODUCER,
        "epoch": "1",
        "player_a": PLAYER_A,
        "player_b": PLAYER_B,
        "record0_hex": encode_hex(bootstrap_raw[0]),
        "root_record0": encode_hex(compute_root([bootstrap_raw[0]])),
        "root_three": encode_hex(compute_root(bootstrap_raw)),
        "proof_ordinal_2_three": encode_hex(b"".join(get_proof(bootstrap_raw, 2))),
        "proof_ordinal_2_three_siblings": 1,
    }

    batches = {}
    for n in (1, 2, 3, 17, 32):
        rs = make_batch(n)
        raw = [encode_record(r) for r in rs]
        root = compute_root(raw)
        # positions: first, last, and cross-subtree boundary where meaningful
        ordinals = [0, n - 1]
        if n == 3:
            ordinals.extend([1, 2])  # cross-subtree boundary: ordinal 2 is right subtree alone
        if n == 17:
            ordinals.extend([1, 15, 16])  # 16 crosses into rightmost singleton subtree (split 16/1)
        if n == 32:
            ordinals.extend([15, 16])
        # dedupe preserve order
        seen = set()
        picked = []
        for o in ordinals:
            if o not in seen:
                seen.add(o)
                picked.append(o)
        proofs = [proof_obj(rs, o) for o in picked]
        batches[str(n)] = {
            "count": n,
            "root_hex": encode_hex(root),
            "records_hex": [encode_hex(b) for b in raw],
            "proofs": proofs,
        }

    # manifest/receipt sample from 3-record batch
    rs3 = make_batch(3)
    raw3 = [encode_record(r) for r in rs3]
    manifest_obj = {
        "chain_id": CHAIN,
        "count": 3,
        "epoch": "1",
        "format": "seasonledger-manifest-v1",
        "producer": PRODUCER,
        "records": [encode_hex(b) for b in raw3],
        "root": encode_hex(compute_root(raw3)),
    }
    manifest_bytes = canonical_manifest_bytes(manifest_obj)
    manifest = {
        "json": manifest_bytes.decode("utf-8"),
        "digest_hex": manifest_digest_hex(manifest_bytes),
    }
    receipt = {
        "format": "seasonledger-receipt-v1",
        "chain_id": CHAIN,
        "producer": PRODUCER,
        "epoch": "1",
        "ordinal": 2,
        "record": encode_hex(raw3[2]),
        "proof": encode_hex(b"".join(get_proof(raw3, 2))),
    }

    return {
        "format": "seasonledger-golden-v1",
        "bootstrap": bootstrap,
        "batches": batches,
        "manifest": manifest,
        "receipt": receipt,
    }


def render_gno(v: dict) -> str:
    b = v["bootstrap"]
    lines = []
    lines.append("package seasoncodec")
    lines.append("")
    lines.append("import \"testing\"")
    lines.append("")
    lines.append("// Generated from fixtures/golden/vectors.json by tools/generate_golden_vectors.py.")
    lines.append("// Do not edit by hand.")
    lines.append("")
    lines.append("func TestGoldenBootstrapAndBatches(t *testing.T) {")
    # bootstrap checks
    lines.append(f"\tbootstrapRecord0 := \"{b['record0_hex']}\"")
    lines.append(f"\tbootstrapRoot0 := \"{b['root_record0']}\"")
    lines.append(f"\tbootstrapRoot3 := \"{b['root_three']}\"")
    lines.append(f"\tbootstrapProof2 := \"{b['proof_ordinal_2_three']}\"")
    lines.append("")
    lines.append("\tr0, err := DecodeRecordHex(bootstrapRecord0)")
    lines.append("\tif err != nil { t.Fatalf(\"decode bootstrap record0: %v\", err) }")
    lines.append("\t_ = r0")
    lines.append("\tb0, err := DecodeHex(bootstrapRecord0)")
    lines.append("\tif err != nil { t.Fatalf(\"decode bootstrap record0 hex: %v\", err) }")
    lines.append("\troot0, err := ComputeRoot([][]byte{b0})")
    lines.append("\tif err != nil { t.Fatalf(\"root0: %v\", err) }")
    lines.append("\tif EncodeHex(root0) != bootstrapRoot0 { t.Fatalf(\"bootstrap root0 mismatch: %s\", EncodeHex(root0)) }")
    lines.append("")
    lines.append("\t// bootstrap 3 records")
    lines.append("\trec0 := bootstrapRecord0")
    # build record1/2 from constants in file? easier: embed
    # We'll embed full batches below and also assert bootstrap equals batch 3 prefix.
    lines.append("}")

    # better: generate a more complete test with all batches
    lines = []
    lines.append("package seasoncodec")
    lines.append("")
    lines.append("import \"testing\"")
    lines.append("")
    lines.append("// Generated from fixtures/golden/vectors.json by tools/generate_golden_vectors.py.")
    lines.append("// Do not edit by hand.")
    lines.append("")
    lines.append("type goldenProof struct {")
    lines.append("\tordinal int")
    lines.append("\trecordHex string")
    lines.append("\tproofHex string")
    lines.append("}")
    lines.append("")
    lines.append("type goldenBatch struct {")
    lines.append("\tcount int")
    lines.append("\trootHex string")
    lines.append("\trecords []string")
    lines.append("\tproofs []goldenProof")
    lines.append("}")
    lines.append("")
    lines.append("func goldenBatches() []goldenBatch {")
    lines.append("\treturn []goldenBatch{")
    for n in ("1", "2", "3", "17", "32"):
        batch = v["batches"][n]
        lines.append("\t\t{")
        lines.append(f"\t\t\tcount: {batch['count']},")
        lines.append(f"\t\t\trootHex: \"{batch['root_hex']}\",")
        lines.append("\t\t\trecords: []string{")
        for rh in batch["records_hex"]:
            lines.append(f"\t\t\t\t\"{rh}\",")
        lines.append("\t\t\t},")
        lines.append("\t\t\tproofs: []goldenProof{")
        for p in batch["proofs"]:
            lines.append(f"\t\t\t\t{{ordinal: {p['ordinal']}, recordHex: \"{p['record_hex']}\", proofHex: \"{p['proof_hex']}\"}},")
        lines.append("\t\t\t},")
        lines.append("\t\t},")
    lines.append("\t}")
    lines.append("}")
    lines.append("")
    lines.append("func mustDecodeHex(t *testing.T, s string) []byte {")
    lines.append("\tt.Helper()")
    lines.append("\tb, err := DecodeHex(s)")
    lines.append("\tif err != nil { t.Fatalf(\"decode hex: %v\", err) }")
    lines.append("\treturn b")
    lines.append("}")
    lines.append("")
    lines.append("func TestGoldenBootstrap(t *testing.T) {")
    lines.append(f"\trecord0Hex := \"{b['record0_hex']}\"")
    lines.append(f"\troot0 := \"{b['root_record0']}\"")
    lines.append(f"\troot3 := \"{b['root_three']}\"")
    lines.append(f"\tproof2 := \"{b['proof_ordinal_2_three']}\"")
    lines.append("\tb0 := mustDecodeHex(t, record0Hex)")
    lines.append("\tr, err := DecodeRecord(b0)")
    lines.append("\tif err != nil { t.Fatalf(\"decode: %v\", err) }")
    lines.append("\tif r.ChainID != \"dev\" || r.Producer != \"gno.land/r/dev/seasonresults/v1\" || r.Epoch != 1 || r.Ordinal != 0 || r.MatchID != \"m1\" || r.Outcome != 1 { t.Fatalf(\"unexpected record: %+v\", r) }")
    lines.append("\tif string(r.PlayerA) != \"g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5\" { t.Fatalf(\"player A: %s\", r.PlayerA) }")
    lines.append("\tif string(r.PlayerB) != \"g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj\" { t.Fatalf(\"player B: %s\", r.PlayerB) }")
    lines.append("\tgot0, err := ComputeRoot([][]byte{b0})")
    lines.append("\tif err != nil { t.Fatalf(\"root0: %v\", err) }")
    lines.append("\tif EncodeHex(got0) != root0 { t.Fatalf(\"root0 mismatch: got %s want %s\", EncodeHex(got0), root0) }")
    lines.append("")
    lines.append("\t// three records from bootstrap")
    lines.append("\tb1 := mustDecodeHex(t, goldenBatches()[2].records[0])")
    lines.append("\tb2 := mustDecodeHex(t, goldenBatches()[2].records[1])")
    lines.append("\tb3 := mustDecodeHex(t, goldenBatches()[2].records[2])")
    lines.append("\tgot3, err := ComputeRoot([][]byte{b1,b2,b3})")
    lines.append("\tif err != nil { t.Fatalf(\"root3: %v\", err) }")
    lines.append("\tif EncodeHex(got3) != root3 { t.Fatalf(\"root3 mismatch: got %s want %s\", EncodeHex(got3), root3) }")
    lines.append("\tok, err := VerifyRecordProof(mustDecodeHex(t, root3), b3, 2, 3, mustDecodeHex(t, proof2))")
    lines.append("\tif err != nil || !ok { t.Fatalf(\"bootstrap proof verify failed: ok=%v err=%v\", ok, err) }")
    lines.append("\t// mutated outcome must fail")
    lines.append("\tmut := append([]byte(nil), b3...)")
    lines.append("\tmut[len(mut)-1] = 1")
    lines.append("\tok2, err2 := VerifyRecordProof(mustDecodeHex(t, root3), mut, 2, 3, mustDecodeHex(t, proof2))")
    lines.append("\tif err2 != nil { t.Fatalf(\"mutated proof verify err: %v\", err2) }")
    lines.append("\tif ok2 { t.Fatalf(\"mutated proof should fail\") }")
    lines.append("}")
    lines.append("")
    lines.append("func TestGoldenBatches(t *testing.T) {")
    lines.append("\tfor _, batch := range goldenBatches() {")
    lines.append("\t\trecords := make([][]byte, 0, len(batch.records))")
    lines.append("\t\tfor _, rh := range batch.records {")
    lines.append("\t\t\trb := mustDecodeHex(t, rh)")
    lines.append("\t\t\trec, err := DecodeRecord(rb)")
    lines.append("\t\t\tif err != nil { t.Fatalf(\"batch %d decode: %v\", batch.count, err) }")
    lines.append("\t\t\tif int(rec.Ordinal) != len(records) { t.Fatalf(\"ordinal mismatch\") }")
    lines.append("\t\t\trecords = append(records, rb)")
    lines.append("\t\t}")
    lines.append("\t\troot, err := ComputeRoot(records)")
    lines.append("\t\tif err != nil { t.Fatalf(\"batch %d root: %v\", batch.count, err) }")
    lines.append("\t\tif EncodeHex(root) != batch.rootHex { t.Fatalf(\"batch %d root mismatch: got %s want %s\", batch.count, EncodeHex(root), batch.rootHex) }")
    lines.append("\t\tfor _, p := range batch.proofs {")
    lines.append("\t\t\tok, err := VerifyRecordProof(root, mustDecodeHex(t, p.recordHex), p.ordinal, batch.count, mustDecodeHex(t, p.proofHex))")
    lines.append("\t\t\tif err != nil || !ok { t.Fatalf(\"batch %d ordinal %d verify failed: ok=%v err=%v\", batch.count, p.ordinal, ok, err) }")
    lines.append("\t\t}")
    lines.append("\t\t// singleton proof must be empty")
    lines.append("\t\tif batch.count == 1 {")
    lines.append("\t\t\tok, err := VerifyRecordProof(root, records[0], 0, 1, []byte{})")
    lines.append("\t\t\tif err != nil || !ok { t.Fatalf(\"singleton empty proof failed: ok=%v err=%v\", ok, err) }")
    lines.append("\t\t\tok2, err2 := VerifyRecordProof(root, records[0], 0, 1, make([]byte, 32))")
    lines.append("\t\t\tif err2 == nil || ok2 { t.Fatalf(\"singleton non-empty proof should be rejected\") }")
    lines.append("\t\t}")
    lines.append("\t}")
    lines.append("}")
    lines.append("")
    return "\n".join(lines) + "\n"


def main() -> None:
    v = build_vectors()
    VECTORS_JSON.parent.mkdir(parents=True, exist_ok=True)
    VECTORS_JSON.write_text(json.dumps(v, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    GNO_GEN.write_text(render_gno(v), encoding="utf-8")
    print(f"wrote {VECTORS_JSON}")
    print(f"wrote {GNO_GEN}")


if __name__ == "__main__":
    main()
