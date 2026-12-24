package main

import (
	"bufio"
	"bytes"
	"io"
	"net"
	"testing"
	"time"
	"unicode/utf8"
)

func TestEchoOptions(t *testing.T) {
	for _, clients := range []int{64, 256, 1024} {
		if c, err := parseEchoCase("", clients); err != nil || c != (echoCase{}) {
			t.Fatalf("unexpected default case at %d sessions", clients)
		}
	}
	for _, name := range []string{"binary", "binary-065536", "binary-65537", "text-64", "fragmented-text-63"} {
		if _, err := parseEchoCase(name, 64); err == nil {
			t.Fatalf("accepted %q", name)
		}
	}
	if _, err := parseEchoCase("binary-64", 256); err == nil {
		t.Fatal("accepted an unsupported session count")
	}
}

func checkFrame(t *testing.T, peer net.Conn, header, payload []byte) {
	t.Helper()
	wire := make([]byte, len(header)+4+len(payload))
	if _, err := io.ReadFull(peer, wire); err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(wire[:len(header)], header) {
		t.Fatalf("frame header %x, want %x", wire[:len(header)], header)
	}
	mask := wire[len(header):][:4]
	for i, b := range wire[len(header)+4:] {
		if b^mask[i%4] != payload[i] {
			t.Fatalf("incorrect payload byte at %d", i)
		}
	}
}

func TestEchoWire(t *testing.T) {
	for _, tc := range []struct {
		name           string
		size, messages int
		first, last    []byte
		response       []byte
	}{
		{"binary-64", 64, 65536, []byte{0x82, 0xc0}, nil, []byte{0x82, 64}},
		{"binary-65536", 65536, 4096, []byte{0x82, 0xff, 0, 0, 0, 0, 0, 1, 0, 0}, nil,
			[]byte{0x82, 127, 0, 0, 0, 0, 0, 1, 0, 0}},
		{"fragmented-text-64", 64, 65536, []byte{0x01, 0xa0}, []byte{0x80, 0xa0}, []byte{0x81, 64}},
		{"fragmented-text-65536", 65536, 4096, []byte{0x01, 0xfe, 0x80, 0}, []byte{0x80, 0xfe, 0x80, 0},
			[]byte{0x81, 127, 0, 0, 0, 0, 0, 1, 0, 0}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			c, err := parseEchoCase(tc.name, 64)
			if err != nil || c.name != tc.name || c.size != tc.size || c.messages != tc.messages {
				t.Fatalf("wrong case %+v, error %v", c, err)
			}
			payload := c.payload()
			tagEcho(payload, 63, echoWarmups+c.messages/64-1)
			client, peer := net.Pipe()
			defer client.Close()
			defer peer.Close()
			if err := peer.SetDeadline(time.Now().Add(ioTimeout)); err != nil {
				t.Fatal(err)
			}
			s := &ws{conn: client, buf: bufio.NewReader(client)}
			done := make(chan error, 1)
			go func() { done <- c.exchange(s, payload) }()
			if tc.last == nil {
				checkFrame(t, peer, tc.first, payload)
			} else {
				mid := tc.size / 2
				if !utf8.Valid(payload) || utf8.Valid(payload[:mid]) || utf8.Valid(payload[mid:]) {
					t.Fatal("text must split a scalar across two frames")
				}
				checkFrame(t, peer, tc.first, payload[:mid])
				checkFrame(t, peer, tc.last, payload[mid:])
			}
			if err := writeAll(peer, append(tc.response, payload...)); err != nil {
				t.Fatal(err)
			}
			if err := <-done; err != nil {
				t.Fatal(err)
			}
		})
	}
}

func TestEchoRejectsMismatches(t *testing.T) {
	c, err := parseEchoCase("fragmented-text-64", 64)
	if err != nil {
		t.Fatal(err)
	}
	want := c.payload()
	tagEcho(want, 12, 256)
	stale := c.payload()
	tagEcho(stale, 12, 255)
	copy(stale[:32], want[:32])
	other := c.payload()
	tagEcho(other, 13, 256)
	for _, response := range [][]byte{
		append([]byte{0x81, 64}, stale...),
		append([]byte{0x81, 64}, other...),
		append([]byte{0x82, 64}, want...),
		append([]byte{0x81, 32}, want[:32]...),
	} {
		s := &ws{buf: bufio.NewReader(bytes.NewReader(response))}
		if err := s.expect(1, want); err == nil {
			t.Fatal("accepted a stale, wrong-session, wrong-opcode or incomplete echo")
		}
	}
}
