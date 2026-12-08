package seasonresults

import (
	"strings"
	"testing"
)

func setupRender() {
	setup()
	testing.SetRealm(testing.NewCodeRealm(testProducer))
}

func TestRenderEmpty(t *testing.T) {
	setupRender()
	out := Render("")
	for _, want := range []string{
		"# Season Ledger",
		"No round has been opened yet.",
		"## Receipts and claims",
		receiptDocsURL,
		"[Qualification realm](" + qualificationBase() + ")",
		realmBase() + "$source",
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("empty render missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "## Rounds") {
		t.Fatalf("empty render listed rounds:\n%s", out)
	}
}

func TestRenderOpenEpoch(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)
	appendAs(cur, testOperator, 1, "m1", testOperator, testPlayerB, 1)
	appendAs(cur, testOperator, 1, "m2", testOperator, testPlayerB, 3)
	testing.SetRealm(testing.NewCodeRealm(testProducer))

	home := Render("")
	base := realmBase()
	for _, want := range []string{
		"**Round 1 · open** · 2 results",
		"[Open round 1 details](" + base + ":epoch/1)",
		"- [Round 1 · open](" + base + ":epoch/1) · 2 results",
		"[Qualification realm](" + qualificationBase() + ")",
	} {
		if !strings.Contains(home, want) {
			t.Fatalf("open home missing %q:\n%s", want, home)
		}
	}

	detail := Render("epoch/1")
	for _, want := range []string{
		"# Round 1",
		"**Status: open** · 2 results",
		"`m1`",
		"`m2`",
		"Player A wins",
		"draw",
		"`" + string(testOperator) + "`",
		receiptDocsURL,
	} {
		if !strings.Contains(detail, want) {
			t.Fatalf("open detail missing %q:\n%s", want, detail)
		}
	}
	if strings.Contains(detail, "pruned") {
		t.Fatalf("open detail mentions prune:\n%s", detail)
	}
}

func TestRenderSealedAndPruned(cur realm, t *testing.T) {
	setup()
	openAs(cur, testOperator)
	appendThree(cur)
	root := sealAs(cur, testOperator, 1)
	testing.SetRealm(testing.NewCodeRealm(testProducer))

	sealed := Render("epoch/1")
	for _, want := range []string{
		"**Status: sealed** · 3 results",
		"Save a receipt before this round is pruned.",
		receiptDocsURL,
		"`m1`",
		root,
	} {
		if !strings.Contains(sealed, want) {
			t.Fatalf("sealed detail missing %q:\n%s", want, sealed)
		}
	}
	if strings.Contains(sealed, digestA) {
		t.Fatalf("unconfirmed digest shown:\n%s", sealed)
	}

	confirmAs(cur, testOperator, 1, root, digestA)
	testing.SetRealm(testing.NewCodeRealm(testProducer))
	if out := Render("epoch/1"); !strings.Contains(out, digestA) {
		t.Fatalf("confirmed digest missing:\n%s", out)
	}

	testing.SetHeight(105)
	pruneAs(cur, testOperator, 1)
	testing.SetRealm(testing.NewCodeRealm(testProducer))
	pruned := Render("epoch/1")
	for _, want := range []string{
		"**Status: pruned** · 3 results",
		"This round is pruned.",
		"no longer stored on chain",
		receiptDocsURL,
		"[Qualification realm](" + qualificationBase() + ")",
		root,
		digestA,
		"Pruned at height: `105`",
	} {
		if !strings.Contains(pruned, want) {
			t.Fatalf("pruned detail missing %q:\n%s", want, pruned)
		}
	}
	for _, gone := range []string{"`m1`", "`m2`", "`m3`", "Player A wins"} {
		if strings.Contains(pruned, gone) {
			t.Fatalf("pruned detail still shows %q:\n%s", gone, pruned)
		}
	}
}

func TestRenderUnknownEpoch(t *testing.T) {
	setupRender()
	out := Render("epoch/99")
	for _, want := range []string{"# Round 99", "Round not found.", "[Back to rounds](" + realmBase() + ")"} {
		if !strings.Contains(out, want) {
			t.Fatalf("unknown epoch missing %q:\n%s", want, out)
		}
	}
}

func TestRenderRejectsInvalidEpochPaths(t *testing.T) {
	setupRender()
	paths := []string{
		"epoch/0",
		"epoch/01",
		"epoch/+1",
		"epoch/-1",
		"epoch/1x",
		"epoch/1/2",
		"epoch/",
		"epoch/ 1",
		"epoch/9223372036854775808",
		"epoch/12345678901234567890",
		"other",
	}
	for _, path := range paths {
		out := Render(path)
		if !strings.Contains(out, "That epoch path is not valid.") {
			t.Fatalf("path %q was not rejected:\n%s", path, out)
		}
		if strings.Contains(out, "9223372036854775808") || strings.Contains(out, "12345678901234567890") ||
			strings.Contains(out, "+1") || strings.Contains(out, "1x") || strings.Contains(out, "other") {
			t.Fatalf("path %q was reflected:\n%s", path, out)
		}
	}

	marker := "seasonledger_audit_input_reflection"
	out := Render("epoch/" + marker)
	if strings.Contains(out, marker) {
		t.Fatalf("free input was reflected:\n%s", out)
	}
}

func TestRenderAcceptsMaxInt64Epoch(t *testing.T) {
	setupRender()
	out := Render("epoch/9223372036854775807")
	if !strings.Contains(out, "Round not found.") {
		t.Fatalf("19-digit epoch was rejected:\n%s", out)
	}
}

func TestRenderBoundsHistory(t *testing.T) {
	setupRender()
	epochs = nil
	for i := 1; i <= 12; i++ {
		epochs = append(epochs, epochMeta{status: StatusPruned, count: i})
	}
	out := Render("")
	for _, want := range []string{
		"**Round 12 · pruned** · 12 results",
		":epoch/12)",
		":epoch/5)",
		"Showing the latest 8 of 12 rounds",
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("bounded history missing %q:\n%s", want, out)
		}
	}
	for _, gone := range []string{":epoch/4)", ":epoch/1)"} {
		if strings.Contains(out, gone) {
			t.Fatalf("history was not bounded, found %q:\n%s", gone, out)
		}
	}
}
