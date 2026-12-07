package seasonproxy

import (
	seasonresults "gno.land/r/g1q7t8nj2uerseu8vv6l9sygr8rerm4xkwz23jve/seasonresults/v1"
)

// AttemptOpen forwards to the results realm from a code realm. The results
// mutator must reject it because the previous frame is not a user call.
func AttemptOpen(cur realm) int64 {
	return seasonresults.Open(cross(cur))
}

// AttemptAppend forwards an append across realms for the same negative test.
func AttemptAppend(cur realm, epoch int64, matchID string, playerA address, playerB address, outcome int) int {
	return seasonresults.Append(cross(cur), epoch, matchID, playerA, playerB, outcome)
}
