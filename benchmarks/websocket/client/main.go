// The common load generator implements only the fixed RFC 6455 benchmark messages.
// It is not a general-purpose WebSocket client or a conformance suite.
package main

import (
	"bufio"
	"bytes"
	"crypto/rand"
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	maxMessage = 65536
	messageBytes = 64
	phaseMessages = 65536
	httpCount = 4096
	ioTimeout = 5 * time.Second
)

type ws struct {
	conn net.Conn
	buf *bufio.Reader
}

func upgrade(port int, origin string) (*ws, int, error) {
	conn, err := net.DialTimeout("tcp4", fmt.Sprintf("127.0.0.1:%d", port), ioTimeout)
	if err != nil { return nil, 0, err }
	keep := false
	defer func() { if !keep { _ = conn.Close() } }()
	if err = conn.SetDeadline(time.Now().Add(ioTimeout)); err != nil { return nil, 0, err }
	var nonce [16]byte
	if _, err = rand.Read(nonce[:]); err != nil { return nil, 0, err }
	key := base64.StdEncoding.EncodeToString(nonce[:])
	header := "GET /echo HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + key + "\r\n"
	if origin != "" { header += "Origin: " + origin + "\r\n" }
	if err := writeAll(conn, []byte(header + "\r\n")); err != nil { return nil, 0, err }
	reader := bufio.NewReaderSize(conn, 4096)
	response, err := http.ReadResponse(reader, &http.Request{Method: "GET"})
	if err != nil { return nil, 0, err }
	if response.StatusCode != 101 { return nil, response.StatusCode, fmt.Errorf("upgrade status %d", response.StatusCode) }
	hash := sha1.Sum([]byte(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
	if !strings.EqualFold(response.Header.Get("Upgrade"), "websocket") ||
		!strings.EqualFold(response.Header.Get("Connection"), "upgrade") ||
		response.Header.Get("Sec-WebSocket-Accept") != base64.StdEncoding.EncodeToString(hash[:]) ||
		response.Header.Get("Sec-WebSocket-Extensions") != "" || response.Header.Get("Sec-WebSocket-Protocol") != "" {
		return nil, 101, errors.New("invalid upgrade handshake")
	}
	keep = true
	return &ws{conn: conn, buf: reader}, 101, nil
}

func writeAll(w io.Writer, data []byte) error {
	for len(data) != 0 {
		n, err := w.Write(data)
		if err != nil { return err }
		if n <= 0 || n > len(data) { return io.ErrShortWrite }
		data = data[n:]
	}
	return nil
}

func (s *ws) send(op byte, data []byte) error {
	return s.sendFrame(true, op, data)
}

func (s *ws) sendFrame(final bool, op byte, data []byte) error {
	if !final && op >= 8 {
		return errors.New("fragmented control frame")
	}
	if len(data) > maxMessage+1 || (op >= 8 && len(data) > 125) { return errors.New("invalid fixture length") }
	frame := make([]byte, 0, len(data)+14)
	if final {
		op |= 0x80
	}
	frame = append(frame, op)
	switch {
	case len(data) <= 125:
		frame = append(frame, 0x80|byte(len(data)))
	case len(data) <= 65535:
		frame = append(frame, 0xfe, byte(len(data)>>8), byte(len(data)))
	default:
		frame = append(frame, 0xff)
		frame = binary.BigEndian.AppendUint64(frame, uint64(len(data)))
	}
	var mask [4]byte
	if _, err := rand.Read(mask[:]); err != nil { return err }
	frame = append(frame, mask[:]...)
	for i, b := range data { frame = append(frame, b^mask[i%4]) }
	return writeAll(s.conn, frame)
}

func (s *ws) receive() (byte, []byte, error) {
	var header [2]byte
	if _, err := io.ReadFull(s.buf, header[:]); err != nil { return 0, nil, err }
	if header[0]&0xf0 != 0x80 || header[1]&0x80 != 0 { return 0, nil, errors.New("unexpected server frame flags") }
	op := header[0] & 15
	size := uint64(header[1])
	if size == 126 {
		var n [2]byte
		if _, err := io.ReadFull(s.buf, n[:]); err != nil { return 0, nil, err }
		size = uint64(binary.BigEndian.Uint16(n[:]))
		if size < 126 { return 0, nil, errors.New("nonminimal server frame length") }
	} else if size == 127 {
		var n [8]byte
		if _, err := io.ReadFull(s.buf, n[:]); err != nil { return 0, nil, err }
		size = binary.BigEndian.Uint64(n[:])
		if size < 65536 { return 0, nil, errors.New("nonminimal server frame length") }
	}
	if size > maxMessage || (op >= 8 && size > 125) { return 0, nil, errors.New("oversized server frame") }
	data := make([]byte, int(size))
	_, err := io.ReadFull(s.buf, data)
	return op, data, err
}

func (s *ws) exchange(op, expected byte, payload []byte) error {
	if err := s.conn.SetDeadline(time.Now().Add(ioTimeout)); err != nil { return err }
	if err := s.send(op, payload); err != nil { return err }
	return s.expect(expected, payload)
}

func (s *ws) expect(expected byte, payload []byte) error {
	got, data, err := s.receive()
	if err != nil { return err }
	if got != expected || !bytes.Equal(data, payload) { return errors.New("incorrect echo or pong") }
	return nil
}

func httpProbe(port int) error {
	conn, err := net.DialTimeout("tcp4", fmt.Sprintf("127.0.0.1:%d", port), ioTimeout)
	if err != nil { return err }
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(ioTimeout)); err != nil { return err }
	if err := writeAll(conn, []byte("GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")); err != nil { return err }
	resp, err := http.ReadResponse(bufio.NewReaderSize(conn, 4096), &http.Request{Method: "GET"})
	if err != nil { return err }
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 3))
	if err != nil { return err }
	if resp.StatusCode != 200 || !bytes.Equal(body, []byte("ok")) { return errors.New("incorrect HTTP probe") }
	return nil
}

type proc struct {
	Ticks uint64
	RSS uint64
	PeakRSS uint64
	Threads uint64
	Affinity string
}

func process(pid int) (proc, error) {
	stat, err := os.ReadFile(fmt.Sprintf("/proc/%d/stat", pid))
	if err != nil { return proc{}, err }
	tail := strings.LastIndexByte(string(stat), ')')
	if tail < 0 { return proc{}, errors.New("invalid process stat") }
	fields := strings.Fields(string(stat[tail+1:]))
	if len(fields) < 13 { return proc{}, errors.New("short process stat") }
	u, err := strconv.ParseUint(fields[11], 10, 64)
	if err != nil { return proc{}, err }
	k, err := strconv.ParseUint(fields[12], 10, 64)
	if err != nil { return proc{}, err }
	row := proc{Ticks: u+k}
	status, err := os.ReadFile(fmt.Sprintf("/proc/%d/status", pid))
	if err != nil { return proc{}, err }
	seen := 0
	for _, line := range strings.Split(string(status), "\n") {
		key, value, ok := strings.Cut(line, ":")
		if !ok { continue }
		switch key {
		case "VmRSS", "VmHWM", "Threads":
			tokens := strings.Fields(value)
			if len(tokens) == 0 { return proc{}, errors.New("invalid process status") }
			number, err := strconv.ParseUint(tokens[0], 10, 64)
			if err != nil { return proc{}, err }
			switch key {
			case "VmRSS": row.RSS = number*1024
			case "VmHWM": row.PeakRSS = number*1024
			case "Threads": row.Threads = number
			}
			seen++
		case "Cpus_allowed_list":
			row.Affinity = strings.TrimSpace(value)
			seen++
		}
	}
	if seen != 4 { return proc{}, errors.New("missing process metrics") }
	return row, nil
}

type outcome struct {
	LatencyNS []int64
	Errors []string
}

func parallel(n, workers int, fn func(int) ([]int64, error)) outcome {
	all := make([]outcome, workers)
	start := make(chan struct{})
	var wg sync.WaitGroup
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			<-start
			for i := w; i < n; i += workers {
				values, err := fn(i)
				all[w].LatencyNS = append(all[w].LatencyNS, values...)
				if err != nil { all[w].Errors = append(all[w].Errors, err.Error()) }
			}
		}(w)
	}
	close(start)
	wg.Wait()
	result := outcome{LatencyNS: []int64{}, Errors: []string{}}
	for _, a := range all {
		result.LatencyNS = append(result.LatencyNS, a.LatencyNS...)
		result.Errors = append(result.Errors, a.Errors...)
	}
	return result
}

type phase struct {
	Name string
	Expected int
	Success int
	WallSeconds float64
	RPS float64
	P50NS int64
	P95NS int64
	P99NS int64
	LatencyNS []int64
	Errors []string
	ServerBefore proc
	ServerAfter proc
	ClientBefore proc
	ClientAfter proc
	ServerCPUSeconds float64
	ClientCPUSeconds float64
	CPUStatus string
	ServerCPUFraction *float64
	ClientCPUFraction *float64
	ClientNearBudget *bool
}

type report struct {
	Status string
	Error string
	Sessions int
	ReadyServer proc
	ReadyClient proc
	Phases []phase
	OriginStatus int
	MaximumEcho bool
	OversizeCloseCode uint16
	OversizeResult string
	OverflowStatus int
	ShutdownGoingAway int
	ShutdownAbrupt int
	ShutdownInvalid int
	ShutdownSeconds float64
	SlowReaderFrames int
	SlowReaderOutcome string
	SlowReaderHTTPNS int64
}

func timed(pid, ticks, serverCPUs, clientCPUs, expected int, name string, work func() outcome) (phase, error) {
	p := phase{Name: name, Expected: expected}
	var err error
	if p.ServerBefore, err = process(pid); err != nil { return p, err }
	if p.ClientBefore, err = process(os.Getpid()); err != nil { return p, err }
	start := time.Now()
	result := work()
	p.WallSeconds = time.Since(start).Seconds()
	p.LatencyNS = result.LatencyNS
	p.Errors = result.Errors
	p.Success = len(result.LatencyNS)
	if p.ServerAfter, err = process(pid); err != nil { return p, err }
	if p.ClientAfter, err = process(os.Getpid()); err != nil { return p, err }
	if p.ServerAfter.Ticks < p.ServerBefore.Ticks || p.ClientAfter.Ticks < p.ClientBefore.Ticks { return p, errors.New("CPU ticks decreased") }
	p.ServerCPUSeconds = float64(p.ServerAfter.Ticks-p.ServerBefore.Ticks)/float64(ticks)
	p.ClientCPUSeconds = float64(p.ClientAfter.Ticks-p.ClientBefore.Ticks)/float64(ticks)
	p.CPUStatus = "insufficient_window"
	if p.WallSeconds >= 10/float64(ticks) {
		sf := p.ServerCPUSeconds / p.WallSeconds / float64(serverCPUs)
		cf := p.ClientCPUSeconds / p.WallSeconds / float64(clientCPUs)
		p.CPUStatus = "implausible_tick_window"
		if sf <= 1.1 && cf <= 1.1 {
			p.CPUStatus = "measured"
			near := cf >= 0.9
			p.ServerCPUFraction = &sf
			p.ClientCPUFraction = &cf
			p.ClientNearBudget = &near
		}
	}
	p.RPS = float64(p.Success)/p.WallSeconds
	if p.Success != 0 {
		times := append([]int64(nil), p.LatencyNS...)
		sort.Slice(times, func(i,j int) bool { return times[i]<times[j] })
		p.P50NS = times[int(math.Ceil(float64(len(times))*.50))-1]
		p.P95NS = times[int(math.Ceil(float64(len(times))*.95))-1]
		p.P99NS = times[int(math.Ceil(float64(len(times))*.99))-1]
	}
	if p.Success != expected || len(p.Errors) != 0 { return p, fmt.Errorf("%s: %d/%d successful, %d errors", name,p.Success,expected,len(p.Errors)) }
	return p,nil
}

func abrupt(err error) bool {
	return errors.Is(err,io.EOF) || errors.Is(err,io.ErrUnexpectedEOF) || errors.Is(err,net.ErrClosed) ||
		errors.Is(err,syscall.ECONNRESET) || errors.Is(err,syscall.EPIPE)
}

func run(port, pid, clients, ticks, serverCPUs, clientCPUs int, ready string, echo echoCase) (rep report, err error) {
	rep = report{Status: "failed", Sessions: clients}
	if err = httpProbe(port); err != nil { return rep,err }
	// Warm and challenge the public route limits before the measured sessions.
	bad,status,err := upgrade(port, "https://not-authorized.example")
	if bad != nil { bad.conn.Close(); return rep,errors.New("Origin unexpectedly accepted") }
	rep.OriginStatus = status
	if status != 403 { return rep,errors.New("Origin rejection was not HTTP 403") }
	check,_,err := upgrade(port,"")
	if err != nil { return rep,err }
	if err := check.exchange(2,2,bytes.Repeat([]byte{0xa5},maxMessage)); err != nil {
		check.conn.Close()
		return rep,fmt.Errorf("maximum frame echo: %w",err)
	}
	rep.MaximumEcho = true
	_ = check.conn.SetDeadline(time.Now().Add(ioTimeout))
	// A frame-size violation may close before the complete input arrives.
	_ = check.send(2,bytes.Repeat([]byte{0xa5},maxMessage+1))
	op,data,err := check.receive()
	check.conn.Close()
	if err != nil && abrupt(err) {
		rep.OversizeResult = "abrupt"
	} else if err == nil && op == 8 && len(data)>=2 && binary.BigEndian.Uint16(data[:2]) == 1009 {
		rep.OversizeCloseCode = 1009
		rep.OversizeResult = "1009"
	} else {
		return rep,fmt.Errorf("oversized frame was not rejected: op=%d bytes=%d error=%v",op,len(data),err)
	}
	// Let the previous connection release its admission slot.
	time.Sleep(100*time.Millisecond)
	if rep.ReadyServer,err = process(pid); err != nil { return rep,err }
	if rep.ReadyClient,err = process(os.Getpid()); err != nil { return rep,err }
	sockets := make([]*ws,clients)
	defer func() { for _, s := range sockets { if s!=nil { s.conn.Close() } } }()
	if echo.name != "" {
		measured, err := echo.measure(port, pid, ticks, serverCPUs, clientCPUs, sockets)
		if measured.Name != "" {
			rep.Phases = append(rep.Phases, measured)
		}
		if err != nil {
			return rep, err
		}
		return shutdown(rep, ready, sockets)
	}
	measure := func(name string,expected int,fn func() outcome) error {
		p, err := timed(pid,ticks,serverCPUs,clientCPUs,expected,name,fn)
		rep.Phases = append(rep.Phases,p)
		return err
	}
	err = measure("upgrade",clients,func() outcome {
		return parallel(clients,min(clients,16),func(i int)([]int64,error) {
			start := time.Now()
			s,_,err := upgrade(port,"")
			if err!=nil { return nil,err }
			sockets[i]=s
			return []int64{time.Since(start).Nanoseconds()},nil
		})
	})
	if err != nil { return rep,err }
	if clients == 1024 {
		extra,status,_ := upgrade(port,"")
		rep.OverflowStatus = status
		if extra!=nil { extra.conn.Close(); return rep,errors.New("1025th session unexpectedly accepted") }
		if status!=503 { return rep,fmt.Errorf("1025th session status %d, expected 503",status) }
	}
	if err := measure("idle",0,func() outcome { time.Sleep(time.Second); return outcome{} }); err!=nil { return rep,err }
	if err := measure("mixed_http",httpCount,func() outcome {
		return parallel(httpCount,16,func(i int)([]int64,error) {
			start := time.Now(); err := httpProbe(port)
			if err!=nil { return nil,err }
			return []int64{time.Since(start).Nanoseconds()},nil
		})
	}); err!=nil { return rep,err }
	for _, kind := range []struct{name string;opcode,expected byte;count,size int}{
		{"text",1,1,phaseMessages/clients,messageBytes},
		{"binary",2,2,phaseMessages/clients,messageBytes},
		{"ping",9,10,phaseMessages/clients,16},
	} {
		if err := measure(kind.name,clients*kind.count,func() outcome {
			return parallel(clients,clients,func(i int)([]int64,error) {
				times := make([]int64,0,kind.count)
				payload := make([]byte,kind.size)
				for k:=0;k<kind.count;k++ {
					for j:=range payload {
						value:=i+k+j
						if kind.opcode==1 { payload[j]=byte('a'+value%26) } else { payload[j]=byte(value%256) }
					}
					start:=time.Now()
					if err:=sockets[i].exchange(kind.opcode,kind.expected,payload);err!=nil { return times,err }
					times=append(times,time.Since(start).Nanoseconds())
				}
				return times,nil
			})
		});err!=nil { return rep,err }
	}
	// Separate bounded pressure probe; it does not enter echo/HTTP timings.
	if clients == 64 {
		slow,_,err:=upgrade(port,"")
		if err!=nil { return rep,err }
		if tcp,ok:=slow.conn.(*net.TCPConn);ok { _=tcp.SetReadBuffer(4096) }
		payload:=bytes.Repeat([]byte{0xa5},maxMessage)
		rep.SlowReaderOutcome="all_frames_sent"
		pressureEnd:=time.Now().Add(time.Second)
		for i:=0;i<64;i++ {
			end:=time.Now().Add(100*time.Millisecond)
			if end.After(pressureEnd) { end=pressureEnd }
			_ = slow.conn.SetWriteDeadline(end)
			if err:=slow.send(2,payload);err!=nil {
				if e,ok:=err.(net.Error);ok && e.Timeout(){rep.SlowReaderOutcome="client_write_timeout"} else {rep.SlowReaderOutcome="transport_closed_or_error"}
				break
			}
			rep.SlowReaderFrames++
		}
		at:=time.Now()
		err=httpProbe(port)
		rep.SlowReaderHTTPNS=time.Since(at).Nanoseconds()
		slow.conn.Close()
		if err!=nil { return rep,fmt.Errorf("HTTP failed under bounded slow-reader pressure: %w",err) }
	}
	return shutdown(rep, ready, sockets)
}

func shutdown(rep report, ready string, sockets []*ws) (report, error) {
	clients := len(sockets)
	if err:=os.WriteFile(ready,[]byte("ready\n"),0600);err!=nil { return rep,err }
	var signal [1]byte
	if _,err:=io.ReadFull(os.Stdin,signal[:]);err!=nil { return rep,err }
	shutdownStart:=time.Now()
	// Record server close frames and abrupt closes separately. Ack close where possible.
	results:=make([]int,clients)
	parallel(clients,clients,func(i int)([]int64,error) {
		s:=sockets[i]
		_ = s.conn.SetDeadline(time.Now().Add(10*time.Second))
		op,data,err:=s.receive()
		if err!=nil {
			if abrupt(err) { results[i]=2 } else { results[i]=3 }
		} else if op==8 && bytes.Equal(data,[]byte{3,233}) {
			results[i]=1
			_ = s.send(8,data)
		} else { results[i]=3 }
		s.conn.Close()
		return nil,nil
	})
	rep.ShutdownSeconds=time.Since(shutdownStart).Seconds()
	for _,result:=range results {
		switch result {case 1:rep.ShutdownGoingAway++;case 2:rep.ShutdownAbrupt++;default:rep.ShutdownInvalid++}
	}
	if rep.ShutdownInvalid!=0 { return rep,errors.New("invalid shutdown frame or timeout") }
	rep.Status="passed"
	return rep,nil
}

func main() {
	port:=flag.Int("port",0,"fixture port")
	pid:=flag.Int("pid",0,"server PID")
	clients:=flag.Int("clients",0,"session count")
	ticks:=flag.Int("ticks",0,"clock tick frequency")
	serverCPUs:=flag.Int("server-cpus",0,"server CPU budget")
	clientCPUs:=flag.Int("client-cpus",0,"client CPU budget")
	out:=flag.String("output","","JSON report output")
	ready:=flag.String("ready","","shutdown checkpoint path")
	echoName := flag.String("echo-case", "", "paired Fang workload (binary or fragmented-text, suffixed -64 or -65536)")
	flag.Parse()
	if *port<=0 || *pid<=0 || *ticks<=0 || *serverCPUs<=0 || *clientCPUs<=0 || *out=="" || *ready=="" ||
		(*clients!=64 && *clients!=256 && *clients!=1024) { fmt.Fprintln(os.Stderr,"invalid fixture arguments");os.Exit(2) }
	echo, err := parseEchoCase(*echoName, *clients)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(2)
	}
	rep,err:=run(*port,*pid,*clients,*ticks,*serverCPUs,*clientCPUs,*ready,echo)
	if err!=nil { rep.Status="failed";rep.Error=err.Error() }
	data,encodeErr:=json.Marshal(rep)
	if encodeErr!=nil { fmt.Fprintln(os.Stderr,encodeErr); os.Exit(1) }
	if err:=os.WriteFile(*out,append(data,'\n'),0600);err!=nil { fmt.Fprintln(os.Stderr,err);os.Exit(1) }
	if rep.Status!="passed" { fmt.Fprintln(os.Stderr,rep.Error);os.Exit(1) }
}
