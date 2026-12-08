package seasonclaimproxy

import seasonqualification "gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonqualification/v1"

// AttemptClaim forwards to the qualification realm from a code realm. Claim
// must reject it because the previous frame is not a direct user account.
func AttemptClaim(cur realm, sourceEpoch int64, ordinal int, recordHex, proofHex string) int64 {
	return seasonqualification.Claim(cross(cur), sourceEpoch, ordinal, recordHex, proofHex)
}
