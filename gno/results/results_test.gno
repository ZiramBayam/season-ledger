package seasonresults

import (
	"chain"
	"strings"
	"testing"

	seasoncodec "gno.land/p/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasoncodec/v1"
)

const (
	testOperator = address("g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5")
	testPlayerB  = address("g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj")
	testPlayerC  = address("g1wymu47drhr0kuq2098m792lytgtj2nyx77yrsm")
	testProducer = "gno.land/r/dev/seasonresults/v1"
	testChainID  = "dev"

	goldenRecord0Hex = "534c475201036465761f676e6f2e6c616e642f722f6465762f736561736f6e726573756c74732f7631000000000000000100026d312867316a67386d74757475396b6868667763346e786d756863706674663070616a646866767371663528673175733834323875326135736174726c787a6167717161356d36766d757a65303235616e6a6c6a01"
	goldenRoot3Hex   = "91f38fe2c65ea135ebf04eedd6bd8909deb95c90f92c31f5c581629da3bb361d"
	goldenProof2Hex  = "bedd02ba0c4aca5bbf5edc775e011f48bfa5d8710bce97b3993f09214fd28548"

	digestA = "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789"
	digestB = "2222222222222222222222222222222222222222222222222222222222222222"
)

func setup() {
	operator = testOperator
	producer = testProducer
	chainID = testChainID
	graceBlocks = 5
	epochs = nil
	payload = nil
	payloadEpoch = 0
	testing.SetHeight(100)
	testing.SetOriginSend(chain.Coins{})
}

func expectPanic(t *testing.T, want string, f func()) {
	t.Helper()
	var r interface{}
	func() {
		defer func() {
			if p := recover(); p != nil {
				r = p
			}
		}()
		r = revive(f)
	}()
	if r == nil {
		t.Fatalf("expected panic containing %q", want)
	}
	msg, ok := r.(string)
	if !ok {
		t.Fatalf("panic type %T: %v", r, r)
	}
	if !strings.Contains(msg, want) {
		t.Fatalf("panic %q does not contain %q", msg, want)
	}
}

func openAs(cur realm, user address) int64 {
	testing.SetRealm(testing.NewUserRealm(user))
	var result int64
	func(cur realm) { result = Open(cur) }(cross(cur))
	return result
}

func openCrossRealm(cur realm) int64 {
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonrelay/v1"))
	var result int64
	func(cur realm) { result = Open(cur) }(cross(cur))
	return result
}

func appendAs(cur realm, user address, epoch int64, matchID string, playerA, playerB address, outcome int) int {
	testing.SetRealm(testing.NewUserRealm(user))
	var result int
	func(cur realm) {
		result = Append(cur, epoch, matchID, playerA, playerB, outcome)
	}(cross(cur))
	return result
}

func sealAs(cur realm, user address, epoch int64) string {
	testing.SetRealm(testing.NewUserRealm(user))
	var result string
	func(cur realm) { result = Seal(cur, epoch) }(cross(cur))
	return result
}

func confirmAs(cur realm, user address, epoch int64, rootHex, digestHex string) {
	testing.SetRealm(testing.NewUserRealm(user))
	func(cur realm) { ConfirmExport(cur, epoch, rootHex, digestHex) }(cross(cur))
}

func pruneAs(cur realm, user address, epoch int64) {
	testing.SetRealm(testing.NewUserRealm(user))
	func(cur realm) { Prune(cur, epoch) }(cross(cur))
}

func openWithCoins(cur realm, user address, coins chain.Coins) int64 {
	testing.SetRealm(testing.NewUserRealm(user))
	testing.SetOriginSend(coins)
	var result int64
	func(cur realm) { result = Open(cur) }(cross(cur))
	return result
}

func appendWithCoins(cur realm, user address, coins chain.Coins) int {
	testing.SetRealm(testing.NewUserRealm(user))
	testing.SetOriginSend(coins)
	var result int
	func(cur realm) { result = Append(cur, 1, "m1", testOperator, testPlayerB, 1) }(cross(cur))
	return result
}

func appendFromCode(cur realm) int {
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonrelay/v1"))
	var result int
	func(cur realm) { result = Append(cur, 1, "m1", testOperator, testPlayerB, 1) }(cross(cur))
	return result
}

func sealFromCode(cur realm) string {
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonrelay/v1"))
	var result string
	func(cur realm) { result = Seal(cur, 1) }(cross(cur))
	return result
}

func appendThree(cur realm) {
	appendAs(cur, testOperator, 1, "m1", testOperator, testPlayerB, 1)
	appendAs(cur, testOperator, 1, "m2", testOperator, testPlayerB, 2)
	appendAs(cur, testOperator, 1, "m3", testOperator, testPlayerB, 3)
}

func sealedThree(cur realm) string {
	openAs(cur, testOperator)
	appendThree(cur)
	return sealAs(cur, testOperator, 1)
}

func TestLifecycle(cur realm, t *testing.T) {
	setup()
	if got := openAs(cur, testOperator); got != 1 {
		t.Fatalf("open returned %d", got)
	}
	appendThree(cur)
	if len(payload) != 3 || epochs[0].count != 3 {
		t.Fatalf("expected three records, payload=%d count=%d", len(payload), epochs[0].count)
	}
	if got := seasoncodec.EncodeHex(payload[0]); got != goldenRecord0Hex {
		t.Fatalf("record 0 mismatch: %s", got)
	}
	metaJSON := EpochJSON(1)
	if !strings.Contains(metaJSON, "\"status\":\"open\"") || !strings.Contains(metaJSON, "\"count\":3") {
		t.Fatalf("unexpected open metadata: %s", metaJSON)
	}
	if got := RecordsJSON(1, 0, 16); !strings.Contains(got, goldenRecord0Hex) {
		t.Fatalf("records page missing record 0: %s", got)
	}

	root := sealAs(cur, testOperator, 1)
	if root != goldenRoot3Hex {
		t.Fatalf("root mismatch: %s", root)
	}
	metaJSON = EpochJSON(1)
	if !strings.Contains(metaJSON, "\"status\":\"sealed\"") ||
		!strings.Contains(metaJSON, "\"sealed_height\":\"100\"") ||
		!strings.Contains(metaJSON, "\"prune_after\":\"105\"") {
		t.Fatalf("unexpected sealed metadata: %s", metaJSON)
	}

	record2, err := seasoncodec.EncodeRecord(seasoncodec.Record{
		ChainID:  testChainID,
		Producer: testProducer,
		Epoch:    1,
		Ordinal:  2,
		MatchID:  "m3",
		PlayerA:  testOperator,
		PlayerB:  testPlayerB,
		Outcome:  3,
	})
	if err != nil {
		t.Fatalf("encode record 2: %v", err)
	}
	record2Hex := seasoncodec.EncodeHex(record2)
	if !VerifyResult(1, 2, record2Hex, goldenProof2Hex) {
		t.Fatalf("valid proof rejected")
	}
	if VerifyResult(1, 2, goldenRecord0Hex, goldenProof2Hex) {
		t.Fatalf("wrong record accepted")
	}
	if VerifyResult(1, 0, record2Hex, goldenProof2Hex) {
		t.Fatalf("wrong ordinal accepted")
	}
	if VerifyResult(2, 0, record2Hex, goldenProof2Hex) {
		t.Fatalf("unknown epoch accepted")
	}

	confirmAs(cur, testOperator, 1, root, digestA)
	confirmAs(cur, testOperator, 1, root, digestA)
	expectPanic(t, "different value", func() {
		confirmAs(cur, testOperator, 1, root, digestB)
	})
	wrongRoot := "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
	expectPanic(t, "root does not match", func() {
		confirmAs(cur, testOperator, 1, wrongRoot, digestA)
	})

	testing.SetHeight(104)
	expectPanic(t, "prune height not reached", func() {
		pruneAs(cur, testOperator, 1)
	})
	testing.SetHeight(105)
	pruneAs(cur, testOperator, 1)
	if len(payload) != 0 || payloadEpoch != 0 {
		t.Fatalf("payload not released on prune")
	}
	prunedJSON := EpochJSON(1)
	if !strings.Contains(prunedJSON, "\"status\":\"pruned\"") ||
		!strings.Contains(prunedJSON, "\"pruned_height\":\"105\"") ||
		!strings.Contains(prunedJSON, "\"root\":\""+root+"\"") ||
		!strings.Contains(prunedJSON, "\"manifest_digest\":\""+digestA+"\"") {
		t.Fatalf("unexpected pruned metadata: %s", prunedJSON)
	}
	if got := RecordsJSON(1, 0, 16); !strings.Contains(got, "\"records\":[]") {
		t.Fatalf("pruned records should be empty: %s", got)
	}
	if !VerifyResult(1, 2, record2Hex, goldenProof2Hex) {
		t.Fatalf("valid proof rejected after prune")
	}
	expectPanic(t, "already pruned", func() {
		pruneAs(cur, testOperator, 1)
	})

	if got := openAs(cur, testOperator); got != 2 {
		t.Fatalf("second open returned %d", got)
	}
	expectPanic(t, "previous epoch must be pruned", func() {
		openAs(cur, testOperator)
	})
	expectPanic(t, "cannot seal an empty epoch", func() {
		sealAs(cur, testOperator, 2)
	})
}

func TestAuthorizationAndAttachments(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)

	expectPanic(t, "caller is not the operator", func() {
		openAs(cur, testPlayerB)
	})
	expectPanic(t, "directly by a user account", func() {
		openCrossRealm(cur)
	})
	expectPanic(t, "coin attachment", func() {
		openWithCoins(cur, testOperator, chain.Coins{chain.NewCoin("ugnot", 1)})
	})
	testing.SetOriginSend(chain.Coins{})

	expectPanic(t, "caller is not the operator", func() {
		appendAs(cur, testPlayerB, 1, "m1", testOperator, testPlayerB, 1)
	})
	expectPanic(t, "directly by a user account", func() {
		appendFromCode(cur)
	})
	expectPanic(t, "coin attachment", func() {
		appendWithCoins(cur, testOperator, chain.Coins{chain.NewCoin("ugnot", 1)})
	})
	testing.SetOriginSend(chain.Coins{})

	expectPanic(t, "caller is not the operator", func() {
		sealAs(cur, testPlayerB, 1)
	})
	expectPanic(t, "directly by a user account", func() {
		sealFromCode(cur)
	})

	meta := EpochJSON(1)
	if !strings.Contains(meta, "\"status\":\"open\"") || !strings.Contains(meta, "\"count\":0") {
		t.Fatalf("rejected calls changed state: %s", meta)
	}
	if len(payload) != 0 || len(epochs) != 1 {
		t.Fatalf("rejected calls changed payload or rounds")
	}
}

func TestAppendLimitsAndValidation(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)

	appendAs(cur, testOperator, 1, "dup", testOperator, testPlayerB, 1)
	expectPanic(t, "duplicate match_id", func() {
		appendAs(cur, testOperator, 1, "dup", testPlayerB, testPlayerC, 2)
	})
	if len(payload) != 1 {
		t.Fatalf("duplicate append changed payload")
	}

	expectPanic(t, "epoch does not exist", func() {
		appendAs(cur, testOperator, 2, "m2", testOperator, testPlayerB, 1)
	})
	expectPanic(t, "outcome must be", func() {
		appendAs(cur, testOperator, 1, "m2", testOperator, testPlayerB, 0)
	})
	expectPanic(t, "outcome must be", func() {
		appendAs(cur, testOperator, 1, "m2", testOperator, testPlayerB, 4)
	})
	expectPanic(t, "invalid record", func() {
		appendAs(cur, testOperator, 1, "Bad", testOperator, testPlayerB, 1)
	})
	expectPanic(t, "invalid record", func() {
		appendAs(cur, testOperator, 1, "m2", testOperator, testOperator, 1)
	})

	longID := "m0123456789012345678901234567890"
	if len(longID) != 32 {
		t.Fatalf("fixture match id length %d", len(longID))
	}
	for i := 2; i <= seasoncodec.MaxLeafCount; i++ {
		outcome := (i % 3) + 1
		appendAs(cur, testOperator, 1, "m"+pad2(i), testOperator, testPlayerB, outcome)
	}
	if epochs[0].count != seasoncodec.MaxLeafCount || len(payload) != seasoncodec.MaxLeafCount {
		t.Fatalf("expected 32 records, got %d", epochs[0].count)
	}
	expectPanic(t, "already has 32 records", func() {
		appendAs(cur, testOperator, 1, "overflow", testOperator, testPlayerB, 1)
	})

	sealAs(cur, testOperator, 1)
	expectPanic(t, "not open", func() {
		appendAs(cur, testOperator, 1, "m99", testOperator, testPlayerB, 1)
	})
	expectPanic(t, "not open", func() {
		sealAs(cur, testOperator, 1)
	})
}

func pad2(v int) string {
	if v < 10 {
		return "0" + string(rune('0'+v))
	}
	return string(rune('0'+v/10)) + string(rune('0'+v%10))
}

func TestConfirmExportAndRecordsJSON(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)
	appendThree(cur)
	root := sealAs(cur, testOperator, 1)

	testing.SetHeight(105)
	expectPanic(t, "export must be confirmed", func() {
		pruneAs(cur, testOperator, 1)
	})

	expectPanic(t, "invalid root", func() {
		confirmAs(cur, testOperator, 1, "abcd", digestA)
	})
	expectPanic(t, "invalid manifest digest", func() {
		confirmAs(cur, testOperator, 1, root, "abcd")
	})
	expectPanic(t, "invalid manifest digest", func() {
		confirmAs(cur, testOperator, 1, root, strings.ToUpper(digestA))
	})

	firstPage := "{\"status\":\"sealed\",\"offset\":0,\"records\":[\"" +
		goldenRecord0Hex + "\",\"" + recordHexFor(t, 1, "m2", 2) + "\"]}"
	if got := RecordsJSON(1, 0, 2); got != firstPage {
		t.Fatalf("unexpected first page: %s", got)
	}
	lastPage := "{\"status\":\"sealed\",\"offset\":2,\"records\":[\"" +
		recordHexFor(t, 2, "m3", 3) + "\"]}"
	if got := RecordsJSON(1, 2, 16); got != lastPage {
		t.Fatalf("unexpected last page: %s", got)
	}
	emptyPage := "{\"status\":\"sealed\",\"offset\":9,\"records\":[]}"
	if got := RecordsJSON(1, 9, 16); got != emptyPage {
		t.Fatalf("offset past count should be empty: %s", got)
	}
	expectPanic(t, "offset must be non-negative", func() {
		RecordsJSON(1, -1, 16)
	})
	expectPanic(t, "limit must be between", func() {
		RecordsJSON(1, 0, 0)
	})
	expectPanic(t, "limit must be between", func() {
		RecordsJSON(1, 0, 17)
	})
	if got := EpochJSON(2); got != "null" {
		t.Fatalf("unknown epoch JSON %s", got)
	}
	if got := RecordsJSON(2, 0, 16); got != "null" {
		t.Fatalf("unknown epoch records %s", got)
	}

	confirmAs(cur, testOperator, 1, root, digestA)
	pruneAs(cur, testOperator, 1)
	prunedPage := "{\"status\":\"pruned\",\"offset\":0,\"records\":[]}"
	if got := RecordsJSON(1, 0, 16); got != prunedPage {
		t.Fatalf("unexpected pruned page: %s", got)
	}
	expectPanic(t, "not sealed", func() {
		confirmAs(cur, testOperator, 1, root, digestA)
	})
}

func TestVerifyResultRejectsBadProofs(cur realm, t *testing.T) {
	setup()
	sealedThree(cur)

	if !VerifyResult(1, 2, recordHexFor(t, 2, "m3", 3), goldenProof2Hex) {
		t.Fatalf("valid proof rejected")
	}
	if VerifyResult(1, 2, "", goldenProof2Hex) {
		t.Fatalf("empty record accepted")
	}
	if VerifyResult(1, 2, goldenRecord0Hex, "zz") {
		t.Fatalf("bad proof hex accepted")
	}
	proof := mustHex(t, goldenProof2Hex)
	tooMany := seasoncodec.EncodeHex(append(proof, make([]byte, 32)...))
	if VerifyResult(1, 2, recordHexFor(t, 2, "m3", 3), tooMany) {
		t.Fatalf("extra sibling accepted")
	}
	shortProof := seasoncodec.EncodeHex(proof[:len(proof)-1])
	if VerifyResult(1, 2, recordHexFor(t, 2, "m3", 3), shortProof) {
		t.Fatalf("partial sibling accepted")
	}

	foreign := seasoncodec.Record{
		ChainID:  "other",
		Producer: testProducer,
		Epoch:    1,
		Ordinal:  2,
		MatchID:  "m3",
		PlayerA:  testOperator,
		PlayerB:  testPlayerB,
		Outcome:  3,
	}
	raw, err := seasoncodec.EncodeRecord(foreign)
	if err != nil {
		t.Fatalf("encode foreign: %v", err)
	}
	if VerifyResult(1, 2, seasoncodec.EncodeHex(raw), goldenProof2Hex) {
		t.Fatalf("foreign chain accepted")
	}

	mutated := recordHexFor(t, 2, "m3", 1)
	if VerifyResult(1, 2, mutated, goldenProof2Hex) {
		t.Fatalf("mutated outcome accepted")
	}
}

func TestSealOverflow(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)
	appendAs(cur, testOperator, 1, "m1", testOperator, testPlayerB, 1)
	graceBlocks = 5
	testing.SetHeight(MaxEpochInt64 - 2)
	expectPanic(t, "prune_after overflow", func() {
		sealAs(cur, testOperator, 1)
	})
	if epochs[0].status != StatusOpen {
		t.Fatalf("overflowed seal changed state")
	}
}

func recordHexFor(t *testing.T, ordinal uint8, matchID string, outcome uint8) string {
	t.Helper()
	raw, err := seasoncodec.EncodeRecord(seasoncodec.Record{
		ChainID:  testChainID,
		Producer: testProducer,
		Epoch:    1,
		Ordinal:  ordinal,
		MatchID:  matchID,
		PlayerA:  testOperator,
		PlayerB:  testPlayerB,
		Outcome:  outcome,
	})
	if err != nil {
		t.Fatalf("encode record %d: %v", ordinal, err)
	}
	return seasoncodec.EncodeHex(raw)
}

func mustHex(t *testing.T, value string) []byte {
	t.Helper()
	b, err := seasoncodec.DecodeHex(value)
	if err != nil {
		t.Fatalf("decode hex: %v", err)
	}
	return b
}
