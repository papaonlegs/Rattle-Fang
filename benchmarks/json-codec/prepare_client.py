"""Materialize a POST-capable copy of the checked-in Go benchmark client.

This diagnostic never modifies the tracked shared generator. Each exact-match
anchor must still occur once; the dedicated build and old client tests use this
copy, while ordinary benchmark workflows compile their unchanged sources.
"""
import argparse
from pathlib import Path


EDITS = (
    (
        "const timeout = 8 * time.Second\n",
        """const timeout = 8 * time.Second

// Diagnostic-only process-local request bytes, set before measure launches workers.
var profileRequestBody []byte

func profileFile(path string) ([]byte, error) {
    file, err := os.Open(path)
    if err != nil {
        return nil, err
    }
    defer file.Close()
    data, err := io.ReadAll(io.LimitReader(file, 8*1024*1024+1))
    if err != nil {
        return nil, err
    }
    if len(data) == 0 || len(data) > 8*1024*1024 {
        return nil, fmt.Errorf("profile payload length outside configured bound")
    }
    return data, nil
}
""",
    ),
    (
        """	request := "GET " + want.path + " HTTP/1.1\\r\\nHost: " + address + "\\r\\n"
""",
        """	request := "GET " + want.path + " HTTP/1.1\\r\\nHost: " + address + "\\r\\n"
	if profileRequestBody != nil {
		request = "POST " + want.path + " HTTP/1.1\\r\\nHost: " + address + "\\r\\nContent-Type: application/json\\r\\nContent-Length: " + strconv.Itoa(len(profileRequestBody)) + "\\r\\n"
	}
""",
    ),
    (
        """	response, err := http.ReadResponse(reader, nil)
""",
        """	if profileRequestBody != nil {
		n, err := conn.Write(profileRequestBody)
		if err != nil {
			return err
		}
		if n != len(profileRequestBody) {
			return io.ErrShortWrite
		}
	}
	response, err := http.ReadResponse(reader, nil)
""",
    ),
    (
        """	if response.Proto != "HTTP/1.1" || response.StatusCode != 200 ||
""",
        """	if profileRequestBody != nil && len(response.Header.Values("Content-Type")) != 1 {
		return fmt.Errorf("invalid profile response media type count")
	}
	if response.Proto != "HTTP/1.1" || response.StatusCode != 200 ||
""",
    ),
    (
        """	if plan != nil {
		out.CPUNS = processCPU() - cpu
	}
""",
        """	if plan != nil || profileRequestBody != nil {
		out.CPUNS = processCPU() - cpu
	}
""",
    ),
    (
        """	flag.Parse()
	want, ok := lookup(*name)
""",
        """	profilePath := flag.String("profile-path", "", "diagnostic POST route")
	profileRequest := flag.String("profile-request", "", "diagnostic request bytes")
	profileResponse := flag.String("profile-response", "", "diagnostic expected response bytes")
	flag.Parse()
	want, ok := lookup(*name)
	maxRequests := 4096
	if *name == "json-profile" {
		if (*profilePath != "/record" && *profilePath != "/string" && *profilePath != "/nodes") ||
			*profileRequest == "" || *profileResponse == "" || *trace || *stagger != 0 || *rate != 0 {
			log.Fatal("invalid diagnostic workload")
		}
		var err error
		profileRequestBody, err = profileFile(*profileRequest)
		if err != nil {
			log.Fatal(err)
		}
		expected, err := profileFile(*profileResponse)
		if err != nil {
			log.Fatal(err)
		}
		media := "application/json"
		if *profilePath == "/nodes" {
			media = "text/plain; charset=utf-8"
		}
		want, ok = workload{*profilePath, media, string(expected)}, true
		maxRequests = 16384
	} else if *profilePath != "" || *profileRequest != "" || *profileResponse != "" {
		log.Fatal("profile options require the diagnostic workload")
	}
""",
    ),
    (
        "*perClient > 4096 || *batch",
        "*perClient > maxRequests || *batch",
    ),
)


def materialize(source):
    for old, new in EDITS:
        if source.count(old) != 1:
            raise ValueError(f"shared benchmark client anchor not unique: {old!r}")
        source = source.replace(old, new, 1)
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    args.destination.write_text(materialize(args.source.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
