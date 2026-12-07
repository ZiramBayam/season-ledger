package seasoncodec

import "testing"

func baseRecord() Record {
	return Record{
		ChainID:  "dev",
		Producer: "gno.land/r/dev/seasonresults/v1",
		Epoch:    1,
		Ordinal:  0,
		MatchID:  "m1",
		PlayerA:  address("g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5"),
		PlayerB:  address("g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj"),
		Outcome:  1,
	}
}

func mustEncode(t *testing.T, r Record) []byte {
	t.Helper()
	b, err := EncodeRecord(r)
	if err != nil {
		t.Fatalf("encode: %v", err)
	}
	return b
}

func TestEncodeDecodeRoundTrip(t *testing.T) {
	r := baseRecord()
	b := mustEncode(t, r)
	got, err := DecodeRecord(b)
	if err != nil {
		t.Fatalf("decode: %v", err)
	}
	if got != r {
		t.Fatalf("round trip mismatch: %+v vs %+v", got, r)
	}
	// hex round trip
	h := EncodeHex(b)
	got2, err := DecodeRecordHex(h)
	if err != nil {
		t.Fatalf("decode hex: %v", err)
	}
	if got2 != r {
		t.Fatalf("hex round trip mismatch")
	}
}

func TestDecodeRejectsMalformed(t *testing.T) {
	b := mustEncode(t, baseRecord())

	// trailing bytes
	bad := append(append([]byte(nil), b...), 0x00)
	if _, err := DecodeRecord(bad); err == nil {
		t.Fatalf("expected trailing bytes error")
	}

	// bad length prefix (chain id length inflated)
	bad = append([]byte(nil), b...)
	bad[5] = 99
	if _, err := DecodeRecord(bad); err == nil {
		t.Fatalf("expected bad length error")
	}

	// truncated
	if _, err := DecodeRecord(b[:len(b)-2]); err == nil {
		t.Fatalf("expected truncated error")
	}
}

func TestDecodeRejectsDomainAndFields(t *testing.T) {
	cases := []Record{}
	r := baseRecord(); r.ChainID = ""; cases = append(cases, r)
	r = baseRecord(); r.Producer = ""; cases = append(cases, r)
	r = baseRecord(); r.Epoch = 0; cases = append(cases, r)
	r = baseRecord(); r.Ordinal = 32; cases = append(cases, r)
	r = baseRecord(); r.MatchID = "-bad"; cases = append(cases, r)
	r = baseRecord(); r.MatchID = "Bad"; cases = append(cases, r)
	r = baseRecord(); r.Outcome = 9; cases = append(cases, r)
	r = baseRecord(); r.PlayerA = address("not-an-address"); cases = append(cases, r)
	r = baseRecord(); r.PlayerA = address("G1JG8MTUTU9KHHFWC4NXMUHCPFTF0PAJDHFVSQF5"); cases = append(cases, r)
	r = baseRecord(); r.PlayerB = r.PlayerA; cases = append(cases, r)

	for i, c := range cases {
		if _, err := EncodeRecord(c); err == nil {
			t.Fatalf("case %d expected error", i)
		}
	}
}

func TestDecodeRejectsNonASCII(t *testing.T) {
	b := mustEncode(t, baseRecord())
	// match id starts at offset 50 in this fixture (SLGR+ver + len+dev + len+producer(31)+epoch8+ordinal)
	// safer: mutate known byte to 0x80
	bad := append([]byte(nil), b...)
	bad[51] = 0x80
	if _, err := DecodeRecord(bad); err == nil {
		t.Fatalf("expected non-ascii error")
	}
}

func TestHexRejects(t *testing.T) {
	if _, err := DecodeHex("abc"); err == nil { // odd
		t.Fatalf("expected odd length error")
	}
	if _, err := DecodeHex("ABCD"); err == nil {
		t.Fatalf("expected uppercase error")
	}
	if _, err := DecodeHex("ab cd"); err == nil {
		t.Fatalf("expected whitespace error")
	}
	if _, err := DecodeHex("0xabcd"); err == nil {
		t.Fatalf("expected 0x/invalid char error")
	}
}

func TestValidateRecordDomain(t *testing.T) {
	r := baseRecord()
	if err := ValidateRecordDomain(r, "dev", "gno.land/r/dev/seasonresults/v1", 1, 0); err != nil {
		t.Fatalf("unexpected: %v", err)
	}
	if err := ValidateRecordDomain(r, "other", "gno.land/r/dev/seasonresults/v1", 1, 0); err == nil {
		t.Fatalf("expected chain mismatch")
	}
	if err := ValidateRecordDomain(r, "dev", "gno.land/r/other/v1", 1, 0); err == nil {
		t.Fatalf("expected producer mismatch")
	}
	if err := ValidateRecordDomain(r, "dev", "gno.land/r/dev/seasonresults/v1", 2, 0); err == nil {
		t.Fatalf("expected epoch mismatch")
	}
	if err := ValidateRecordDomain(r, "dev", "gno.land/r/dev/seasonresults/v1", 1, 1); err == nil {
		t.Fatalf("expected ordinal mismatch")
	}
}

func TestVerifyProofRejectsShape(t *testing.T) {
	r0 := baseRecord()
	r1 := baseRecord(); r1.Ordinal = 1; r1.MatchID = "m2"; r1.Outcome = 2
	r2 := baseRecord(); r2.Ordinal = 2; r2.MatchID = "m3"; r2.Outcome = 3
	records := [][]byte{mustEncode(t, r0), mustEncode(t, r1), mustEncode(t, r2)}
	root, err := ComputeRoot(records)
	if err != nil { t.Fatalf("root: %v", err) }
	// get proof for ordinal 2 via known bootstrap? compute manually by using merkle expectations not exposed.
	// Use proof from golden by recomputing through DecodeHex of known value.
	proof := mustDecodeHexBytes(t, "bedd02ba0c4aca5bbf5edc775e011f48bfa5d8710bce97b3993f09214fd28548")
	ok, err := VerifyRecordProof(root, records[2], 2, 3, proof)
	if err != nil || !ok { t.Fatalf("expected valid proof, ok=%v err=%v", ok, err) }

	if _, err := VerifyRecordProof(root, records[2], 2, 3, []byte{}); err == nil {
		t.Fatalf("expected missing sibling error")
	}
	if _, err := VerifyRecordProof(root, records[2], 2, 3, append(append([]byte{}, proof...), make([]byte, 32)...)); err == nil {
		t.Fatalf("expected too many siblings error")
	}
	bad := append([]byte(nil), proof...)
	bad[0] ^= 0xff
	ok2, err2 := VerifyRecordProof(root, records[2], 2, 3, bad)
	if err2 != nil || ok2 {
		t.Fatalf("expected invalid proof result, ok=%v err=%v", ok2, err2)
	}
	mut := append([]byte(nil), records[2]...)
	mut[len(mut)-1] = 1
	ok3, err3 := VerifyRecordProof(root, mut, 2, 3, proof)
	if err3 != nil || ok3 {
		t.Fatalf("expected mutated record to fail, ok=%v err=%v", ok3, err3)
	}
}

func mustDecodeHexBytes(t *testing.T, s string) []byte {
	t.Helper()
	b, err := DecodeHex(s)
	if err != nil { t.Fatalf("hex: %v", err) }
	return b
}
