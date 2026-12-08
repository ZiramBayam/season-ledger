package seasonqualification

import (
	"chain"
	"strings"
	"testing"

	seasoncodec "gno.land/p/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasoncodec/v1"
)

const (
	testPlayerA = address("g1jg8mtutu9khhfwc4nxmuhcpftf0pajdhfvsqf5")
	testPlayerB = address("g1us8428u2a5satrlxzagqqa5m6vmuze025anjlj")
	testOutsider = address("g1wymu47drhr0kuq2098m792lytgtj2nyx77yrsm")
	testChainID  = "dev"
)

func setup() {
	claims = make(map[string]bool)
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

func claimAs(cur realm, user address, sourceEpoch int64, ordinal int, recordHex, proofHex string) int64 {
	testing.SetRealm(testing.NewUserRealm(user))
	var result int64
	func(cur realm) {
		result = Claim(cur, sourceEpoch, ordinal, recordHex, proofHex)
	}(cross(cur))
	return result
}

func claimAsWithCoins(cur realm, user address, coins chain.Coins, recordHex string) int64 {
	testing.SetRealm(testing.NewUserRealm(user))
	testing.SetOriginSend(coins)
	var result int64
	func(cur realm) {
		result = Claim(cur, 1, 0, recordHex, "")
	}(cross(cur))
	return result
}

func claimFromCode(cur realm, recordHex string) int64 {
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonrelay/v1"))
	var result int64
	func(cur realm) {
		result = Claim(cur, 1, 0, recordHex, "")
	}(cross(cur))
	return result
}

func claimFromCodeWithCoins(cur realm, recordHex string) int64 {
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonrelay/v1"))
	testing.SetOriginSend(chain.Coins{chain.NewCoin("ugnot", 1)})
	var result int64
	func(cur realm) {
		result = Claim(cur, 1, 0, recordHex, "")
	}(cross(cur))
	return result
}

func testRecordHex(t *testing.T, chainID, producer string, epoch uint64, ordinal uint8, outcome uint8) string {
	t.Helper()
	raw, err := seasoncodec.EncodeRecord(seasoncodec.Record{
		ChainID:  chainID,
		Producer: producer,
		Epoch:    epoch,
		Ordinal:  ordinal,
		MatchID:  "m1",
		PlayerA:  testPlayerA,
		PlayerB:  testPlayerB,
		Outcome:  outcome,
	})
	if err != nil {
		t.Fatalf("encode record: %v", err)
	}
	return seasoncodec.EncodeHex(raw)
}

func TestClaimAuthorizationAndAttachment(cur realm, t *testing.T) {
	setup()
	winA := testRecordHex(t, testChainID, ResultsPackage, 1, 0, seasoncodec.OutcomePlayerAWin)

	expectPanic(t, "directly by a user account", func() {
		claimFromCode(cur, winA)
	})
	// Attachment must only be inspected after the direct-user check.
	expectPanic(t, "directly by a user account", func() {
		claimFromCodeWithCoins(cur, winA)
	})
	testing.SetOriginSend(chain.Coins{})
	expectPanic(t, "coin attachment", func() {
		claimAsWithCoins(cur, testPlayerA, chain.Coins{chain.NewCoin("ugnot", 10)}, winA)
	})
	testing.SetOriginSend(chain.Coins{})
	if Qualified(2, testPlayerA) {
		t.Fatalf("rejected claim recorded a pass")
	}
}

func TestClaimRejectsDrawAndWrongCaller(cur realm, t *testing.T) {
	setup()
	draw := testRecordHex(t, testChainID, ResultsPackage, 1, 0, seasoncodec.OutcomeDraw)
	winA := testRecordHex(t, testChainID, ResultsPackage, 1, 0, seasoncodec.OutcomePlayerAWin)

	expectPanic(t, "proof does not verify", func() {
		claimAs(cur, testPlayerA, 1, 0, draw, "")
	})
	expectPanic(t, "proof does not verify", func() {
		claimAs(cur, testPlayerB, 1, 0, winA, "")
	})
	expectPanic(t, "proof does not verify", func() {
		claimAs(cur, testOutsider, 1, 0, winA, "")
	})
	if Qualified(2, testPlayerA) || Qualified(2, testPlayerB) {
		t.Fatalf("rejected claim recorded a pass")
	}
}

func TestClaimRejectsDomainAndBounds(cur realm, t *testing.T) {
	setup()
	winA := testRecordHex(t, testChainID, ResultsPackage, 1, 0, seasoncodec.OutcomePlayerAWin)

	foreign := []string{
		testRecordHex(t, "other", ResultsPackage, 1, 0, seasoncodec.OutcomePlayerAWin),
		testRecordHex(t, testChainID, "gno.land/r/dev/seasonresults/v1", 1, 0, seasoncodec.OutcomePlayerAWin),
		testRecordHex(t, testChainID, ResultsPackage, 2, 0, seasoncodec.OutcomePlayerAWin),
		testRecordHex(t, testChainID, ResultsPackage, 1, 1, seasoncodec.OutcomePlayerAWin),
	}
	for _, recordHex := range foreign {
		withRecord := recordHex
		expectPanic(t, "proof does not verify", func() {
			claimAs(cur, testPlayerA, 1, 0, withRecord, "")
		})
	}

	expectPanic(t, "proof does not verify", func() {
		claimAs(cur, testPlayerA, 1, 0, "zz", "")
	})
	expectPanic(t, "ordinal out of range", func() {
		claimAs(cur, testPlayerA, 1, 32, winA, "")
	})
	expectPanic(t, "ordinal out of range", func() {
		claimAs(cur, testPlayerA, 1, -1, winA, "")
	})
	expectPanic(t, "source epoch out of range", func() {
		claimAs(cur, testPlayerA, 0, 0, winA, "")
	})
	expectPanic(t, "destination epoch overflow", func() {
		claimAs(cur, testPlayerA, MaxEpoch, 0, winA, "")
	})
}

func TestClaimRequiresVerifiedResult(cur realm, t *testing.T) {
	setup()
	winA := testRecordHex(t, testChainID, ResultsPackage, 1, 0, seasoncodec.OutcomePlayerAWin)

	expectPanic(t, "proof does not verify", func() {
		claimAs(cur, testPlayerA, 1, 0, winA, "")
	})
	if Qualified(2, testPlayerA) {
		t.Fatalf("failed verification recorded a pass")
	}
}

func TestQualifiedReadsRecordedClaim(cur realm, t *testing.T) {
	setup()
	if Qualified(2, testPlayerA) {
		t.Fatalf("empty state reported a pass")
	}
	claims[claimKey(2, testPlayerA)] = true
	if !Qualified(2, testPlayerA) {
		t.Fatalf("recorded pass not read")
	}
	if Qualified(2, testPlayerB) || Qualified(3, testPlayerA) || Qualified(0, testPlayerA) {
		t.Fatalf("unrelated key reported a pass")
	}
}
