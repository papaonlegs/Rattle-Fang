package main

import (
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"time"
)

const (
	echoSessions      = 64
	echoWarmups       = 4
	largeEchoMessages = 4096
)

type echoCase struct {
	name       string
	size       int
	messages   int
	fragmented bool
}

func parseEchoCase(name string, clients int) (echoCase, error) {
	if name == "" {
		return echoCase{}, nil
	}
	if clients != echoSessions {
		return echoCase{}, errors.New("paired echo requires 64 sessions")
	}
	switch name {
	case "binary-64", "fragmented-text-64":
		return echoCase{name, messageBytes, phaseMessages, name == "fragmented-text-64"}, nil
	case "binary-65536", "fragmented-text-65536":
		return echoCase{name, maxMessage, largeEchoMessages, name == "fragmented-text-65536"}, nil
	default:
		return echoCase{}, fmt.Errorf("unknown echo case %q", name)
	}
}

func (c echoCase) payload() []byte {
	data := make([]byte, c.size)
	for i := range data {
		if c.fragmented {
			data[i] = 'a' + byte(i%26)
		} else {
			data[i] = byte(i)
		}
	}
	if c.fragmented {
		// The first frame ends halfway through a four-byte scalar.
		copy(data[len(data)/2-2:], "\xf0\x90\x80\x80")
	}
	return data
}

// Mark both halves so a stale continuation cannot pass the echo check.
func tagEcho(data []byte, session, sequence int) {
	var tag [4]byte
	binary.BigEndian.PutUint16(tag[:2], uint16(session))
	binary.BigEndian.PutUint16(tag[2:], uint16(sequence))
	n := hex.Encode(data, tag[:])
	copy(data[len(data)-n:], data[:n])
}

func (c echoCase) exchange(s *ws, payload []byte) error {
	if !c.fragmented {
		return s.exchange(2, 2, payload)
	}
	if err := s.conn.SetDeadline(time.Now().Add(ioTimeout)); err != nil {
		return err
	}
	mid := len(payload) / 2
	if err := s.sendFrame(false, 1, payload[:mid]); err != nil {
		return err
	}
	if err := s.send(0, payload[mid:]); err != nil {
		return err
	}
	return s.expect(1, payload)
}

func (c echoCase) measure(port, pid, ticks, serverCPUs, clientCPUs int, sockets []*ws) (phase, error) {
	payloads := make([][]byte, len(sockets))
	warm := parallel(len(sockets), 16, func(i int) ([]int64, error) {
		s, _, err := upgrade(port, "")
		if err != nil {
			return nil, err
		}
		sockets[i] = s
		data := c.payload()
		payloads[i] = data
		for k := range echoWarmups {
			tagEcho(data, i, k)
			if err := c.exchange(s, data); err != nil {
				return nil, fmt.Errorf("warm-up session %d message %d: %w", i, k, err)
			}
		}
		return nil, nil
	})
	if len(warm.Errors) != 0 {
		return phase{}, errors.New(strings.Join(warm.Errors, "\n"))
	}

	perSession := c.messages / len(sockets)
	return timed(pid, ticks, serverCPUs, clientCPUs, c.messages, c.name, func() outcome {
		return parallel(len(sockets), len(sockets), func(i int) ([]int64, error) {
			data := payloads[i]
			times := make([]int64, 0, perSession)
			for k := range perSession {
				tagEcho(data, i, echoWarmups+k)
				start := time.Now()
				if err := c.exchange(sockets[i], data); err != nil {
					return times, fmt.Errorf("session %d message %d: %w", i, k, err)
				}
				times = append(times, time.Since(start).Nanoseconds())
			}
			return times, nil
		})
	})
}
