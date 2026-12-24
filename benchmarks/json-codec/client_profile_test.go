package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestProfilePostUsesSharedMeasureAndValidatesResponse(t *testing.T) {
	profileRequestBody = []byte(`{"text":"a"}`)
	defer func() { profileRequestBody = nil }()
	want := workload{"/record", "application/json", string(profileRequestBody)}
	for _, bad := range []bool{false, true} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			body, err := io.ReadAll(r.Body)
			if err != nil || r.Method != "POST" || r.URL.Path != want.path ||
				r.Header.Get("Content-Type") != "application/json" || string(body) != string(profileRequestBody) {
				http.Error(w, "bad request", http.StatusBadRequest)
				return
			}
			w.Header().Set("Content-Type", want.contentType)
			if bad {
				io.WriteString(w, `{"text":"b"}`)
			} else {
				io.WriteString(w, want.body)
			}
		}))
		got := measure(server.Listener.Addr().String(), want, 2, 5, 4, false, 0, 0)
		server.Close()
		if bad {
			if len(got.LatencyNS) != 0 || len(got.Errors) != 2 {
				t.Fatalf("wrong body admitted: %+v", got)
			}
		} else if len(got.LatencyNS) != 10 || len(got.Errors) != 0 || got.Connections != 4 {
			t.Fatalf("POST measurement failed: %+v", got)
		}
	}
}
