package seasonqualification

import (
	"strings"
	"testing"
)

func setupRender() {
	setup()
	testing.SetRealm(testing.NewCodeRealm("gno.land/r/dev/seasonqualification/v1"))
}

func TestRenderHome(t *testing.T) {
	setupRender()
	out := Render("")
	for _, want := range []string{
		"# Qualification",
		":round/<destination>/<address>",
		"[Results realm](/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1)",
		realmBase() + "$source",
		"claim-args",
		receiptDocsURL,
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("home missing %q:\n%s", want, out)
		}
	}
}

func TestRenderQualified(t *testing.T) {
	setupRender()
	claims[claimKey(2, testPlayerA)] = true
	out := Render("round/2/" + string(testPlayerA))
	for _, want := range []string{
		"# Round 2",
		"**Qualified**",
		"A qualification pass is recorded",
		"`" + string(testPlayerA) + "`",
		":epoch/1",
		"$source",
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("qualified render missing %q:\n%s", want, out)
		}
	}
	if strings.Contains(out, "**Not qualified**") {
		t.Fatalf("recorded pass reported as missing:\n%s", out)
	}
}

func TestRenderNotQualified(t *testing.T) {
	setupRender()
	out := Render("round/2/" + string(testPlayerB))
	for _, want := range []string{
		"**Not qualified**",
		"No qualification pass is recorded",
		"`" + string(testPlayerB) + "`",
		":epoch/1",
	} {
		if !strings.Contains(out, want) {
			t.Fatalf("not-qualified render missing %q:\n%s", want, out)
		}
	}
}

func TestRenderFirstDestination(t *testing.T) {
	setupRender()
	out := Render("round/1/" + string(testPlayerA))
	if !strings.Contains(out, "**Not qualified**") {
		t.Fatalf("round 1 render missing status:\n%s", out)
	}
	if strings.Contains(out, ":epoch/0") {
		t.Fatalf("round 1 linked a source epoch 0:\n%s", out)
	}
	if !strings.Contains(out, "[Results realm]") {
		t.Fatalf("round 1 missing results link:\n%s", out)
	}
}

func TestRenderRejectsInvalidRoundPaths(t *testing.T) {
	setupRender()
	playerAddress := string(testPlayerA)
	paths := []string{
		"round/0/" + playerAddress,
		"round/02/" + playerAddress,
		"round/+2/" + playerAddress,
		"round/-2/" + playerAddress,
		"round/9223372036854775808/" + playerAddress,
		"round/12345678901234567890/" + playerAddress,
		"round/2/not-an-address",
		"round/2/" + strings.ToUpper(playerAddress),
		"round/2/" + playerAddress + "/extra",
		"round/2",
		"round/",
		"round/2/",
	}
	for _, path := range paths {
		out := Render(path)
		if !strings.Contains(out, "That path is not valid.") {
			t.Fatalf("path %q was not rejected:\n%s", path, out)
		}
		if strings.Contains(out, "9223372036854775808") || strings.Contains(out, "12345678901234567890") ||
			strings.Contains(out, "not-an-address") {
			t.Fatalf("path %q was reflected:\n%s", path, out)
		}
	}

	marker := "seasonledger_audit_input_reflection"
	for _, path := range []string{"round/2/" + marker, marker, "round/" + marker + "/" + playerAddress} {
		out := Render(path)
		if strings.Contains(out, marker) {
			t.Fatalf("free input was reflected for %q:\n%s", path, out)
		}
	}
}

func TestRenderAcceptsMaxRoundPath(t *testing.T) {
	setupRender()
	out := Render("round/9223372036854775807/" + string(testPlayerA))
	if strings.Contains(out, "That path is not valid.") {
		t.Fatalf("66-byte round path was rejected:\n%s", out)
	}
	if !strings.Contains(out, "**Not qualified**") {
		t.Fatalf("max round path missing status:\n%s", out)
	}
}
