// Package seasonprobe is a local Stage 1 deployment probe. It records the
// direct user that submitted MsgAddPackage and exposes it for comparison.
package seasonprobe

var deployer address

func init(cur realm) {
	if !cur.Previous().IsUserCall() {
		panic("seasonprobe: deployer must be a user call")
	}
	deployer = cur.Previous().Address()
}

func Deployer() string {
	return deployer.String()
}

func Render(path string) string {
	return "deployer=" + deployer.String() + "\n"
}
