package dockerapi

import (
	"strings"
	"testing"
)

func TestSplitImageRef(t *testing.T) {
	for _, tc := range []struct {
		ref       string
		wantImage string
		wantTag   string
	}{
		{"langgenius/dify-agent-local-sandbox:1.17.1-fix", "langgenius/dify-agent-local-sandbox", "1.17.1-fix"},
		{"busybox", "busybox", "latest"},
		{"busybox:1.36", "busybox", "1.36"},
		// A colon in the registry host is not a tag separator. Splitting on it
		// would ask the daemon for image "registry.example" tag "5000/img".
		{"registry.example:5000/img", "registry.example:5000/img", "latest"},
		{"registry.example:5000/img:v2", "registry.example:5000/img", "v2"},
		// A digest reference goes through whole; fromImage carries it.
		{"busybox@sha256:abc123", "busybox@sha256:abc123", ""},
	} {
		image, tag := splitImageRef(tc.ref)
		if image != tc.wantImage || tag != tc.wantTag {
			t.Errorf("splitImageRef(%q) = (%q, %q), want (%q, %q)",
				tc.ref, image, tag, tc.wantImage, tc.wantTag)
		}
	}
}

// The whole reason PullImage reads the body: the daemon answers 200 and then
// reports the failure inside the stream. Trusting the status code means
// believing a failed pull succeeded, and the truth only surfaces later as
// "no such image" on every container create.
func TestScanPullStreamCatchesAnErrorAfterA200(t *testing.T) {
	stream := strings.Join([]string{
		`{"status":"Pulling from library/busybox","id":"latest"}`,
		`{"status":"Pulling fs layer","progressDetail":{},"id":"a1b2c3"}`,
		`{"errorDetail":{"message":"manifest for busybox:nope not found"},"error":"manifest unknown"}`,
	}, "\n")

	err := scanPullStream(strings.NewReader(stream), "busybox:nope")
	if err == nil {
		t.Fatal("an error object in the stream was ignored")
	}
	// The detail is the useful half; the bare "error" field is usually a code.
	if !strings.Contains(err.Error(), "manifest for busybox:nope not found") {
		t.Fatalf("the message lost the daemon detail: %v", err)
	}
}

func TestScanPullStreamFallsBackToTheBareErrorField(t *testing.T) {
	stream := `{"error":"toomanyrequests: rate limit exceeded"}`

	err := scanPullStream(strings.NewReader(stream), "busybox")
	if err == nil || !strings.Contains(err.Error(), "rate limit") {
		t.Fatalf("want the bare error field reported, got %v", err)
	}
}

func TestScanPullStreamAcceptsACleanPull(t *testing.T) {
	stream := strings.Join([]string{
		`{"status":"Pulling from library/busybox","id":"latest"}`,
		`{"status":"Download complete","id":"a1b2c3"}`,
		`{"status":"Status: Downloaded newer image for busybox:latest"}`,
		``,
	}, "\n")

	if err := scanPullStream(strings.NewReader(stream), "busybox"); err != nil {
		t.Fatalf("a clean pull was rejected: %v", err)
	}
}

// Progress lines carry fields this code does not model, and new daemon
// versions add more. An unparseable line must not fail a pull that is working.
func TestScanPullStreamIgnoresLinesItCannotParse(t *testing.T) {
	stream := "not json at all\n" + `{"status":"Download complete"}`

	if err := scanPullStream(strings.NewReader(stream), "busybox"); err != nil {
		t.Fatalf("an unparseable progress line failed the pull: %v", err)
	}
}

// A stream that stops early means the layers are incomplete. Same reasoning as
// the snapshot trailer check: reporting success leaves a surprise for later.
func TestScanPullStreamReportsAnEarlyEnd(t *testing.T) {
	err := scanPullStream(&failingReader{}, "busybox")
	if err == nil || !strings.Contains(err.Error(), "stream ended early") {
		t.Fatalf("want a truncated stream reported, got %v", err)
	}
}

type failingReader struct{}

func (failingReader) Read([]byte) (int, error) { return 0, errBroken }

var errBroken = &StatusError{Status: 500, Message: "connection reset"}
