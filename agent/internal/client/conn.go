package client

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"math/rand/v2"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"
)

const (
	closeReplaced     = 4000
	closeBadHello     = 4400
	closeUnauthorized = 4401

	defaultHeartbeatInterval = 30 * time.Second
	defaultRequestTimeout    = 2 * time.Minute
	readTimeout              = 90 * time.Second
	writeTimeout             = 10 * time.Second
	maxMessageSize           = 1 << 20
	maxConcurrentRequests    = 16

	minBackoff = time.Second
	maxBackoff = time.Minute
	// A connection that lasted this long counts as healthy: backoff restarts.
	stableAfter = time.Minute
)

// Handler serves one backend request and returns a JSON-serialisable result.
type Handler func(ctx context.Context, method string, params json.RawMessage) (any, error)

// Hello is the first message the agent sends on every connection.
type Hello struct {
	Type       string `json:"type"`
	Hostname   string `json:"hostname"`
	OS         string `json:"os"`
	Version    string `json:"version"`
	Plugins    any    `json:"plugins"`
	Interfaces any    `json:"interfaces,omitempty"`
}

// Config configures the connection to the backend.
type Config struct {
	BackendURL string // http(s)://host[:port][/prefix]
	Token      string
	// Hello is called before each (re)connection so it can report fresh data.
	Hello   func() Hello
	Handler Handler
	Dialer  *websocket.Dialer
}

type envelope struct {
	Type              string          `json:"type"`
	ID                string          `json:"id,omitempty"`
	Method            string          `json:"method,omitempty"`
	Params            json.RawMessage `json:"params,omitempty"`
	AgentID           string          `json:"agent_id,omitempty"`
	HeartbeatInterval int             `json:"heartbeat_interval,omitempty"`
}

type response struct {
	Type   string `json:"type"`
	ID     string `json:"id"`
	OK     bool   `json:"ok"`
	Result any    `json:"result,omitempty"`
	Error  string `json:"error,omitempty"`
}

// WebSocketURL converts the backend base URL into the agent socket URL.
func WebSocketURL(backendURL string) string {
	switch {
	case strings.HasPrefix(backendURL, "https://"):
		return "wss://" + strings.TrimPrefix(backendURL, "https://") + "/api/agents/ws"
	case strings.HasPrefix(backendURL, "http://"):
		return "ws://" + strings.TrimPrefix(backendURL, "http://") + "/api/agents/ws"
	default:
		return backendURL + "/api/agents/ws"
	}
}

// Run keeps the agent connected until ctx is cancelled, reconnecting with
// exponential backoff. It returns ctx.Err() on shutdown, or ErrUnauthorized
// when the backend no longer accepts the agent's token (retrying is pointless).
func Run(ctx context.Context, cfg Config) error {
	backoff := minBackoff
	for {
		started := time.Now()
		err := runOnce(ctx, cfg)
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if errors.Is(err, ErrUnauthorized) {
			return err
		}
		if time.Since(started) >= stableAfter {
			backoff = minBackoff
		}
		wait := backoff/2 + rand.N(backoff/2+1)
		log.Printf("Disconnected from backend: %v. Reconnecting in %v", err, wait.Round(100*time.Millisecond))
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(wait):
		}
		backoff = min(backoff*2, maxBackoff)
	}
}

func runOnce(ctx context.Context, cfg Config) error {
	dialer := cfg.Dialer
	if dialer == nil {
		dialer = &websocket.Dialer{
			Proxy:            http.ProxyFromEnvironment,
			HandshakeTimeout: 15 * time.Second,
		}
	}
	header := http.Header{}
	header.Set("Authorization", "Bearer "+cfg.Token)

	wsURL := WebSocketURL(cfg.BackendURL)
	conn, resp, err := dialer.DialContext(ctx, wsURL, header)
	if err != nil {
		if resp != nil && (resp.StatusCode == http.StatusForbidden || resp.StatusCode == http.StatusUnauthorized) {
			return ErrUnauthorized
		}
		return fmt.Errorf("connect to %s: %w", wsURL, err)
	}
	defer conn.Close()

	s := &session{conn: conn, handler: cfg.Handler, slots: make(chan struct{}, maxConcurrentRequests)}
	conn.SetReadLimit(maxMessageSize)
	extend := func() { _ = conn.SetReadDeadline(time.Now().Add(readTimeout)) }
	extend()
	conn.SetPingHandler(func(data string) error {
		extend()
		err := conn.WriteControl(websocket.PongMessage, []byte(data), time.Now().Add(writeTimeout))
		if errors.Is(err, websocket.ErrCloseSent) {
			return nil
		}
		return err
	})
	conn.SetPongHandler(func(string) error { extend(); return nil })

	hello := cfg.Hello()
	hello.Type = "hello"
	if err := s.write(hello); err != nil {
		return fmt.Errorf("send hello: %w", err)
	}

	sessionCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	// Close the socket on shutdown, which unblocks the read loop below.
	go func() {
		<-sessionCtx.Done()
		// WriteControl may run concurrently with other writes.
		_ = conn.WriteControl(websocket.CloseMessage,
			websocket.FormatCloseMessage(websocket.CloseNormalClosure, "agent stopping"),
			time.Now().Add(time.Second))
		_ = conn.Close()
	}()

	heartbeat := make(chan time.Duration, 1)
	go s.heartbeatLoop(sessionCtx, heartbeat)

	for {
		_, data, err := conn.ReadMessage()
		if err != nil {
			var closeErr *websocket.CloseError
			if errors.As(err, &closeErr) {
				switch closeErr.Code {
				case closeUnauthorized:
					return ErrUnauthorized
				case closeBadHello:
					return errors.New("backend rejected the hello message")
				case closeReplaced:
					return errors.New("connection replaced by a newer one")
				}
			}
			return err
		}
		extend()

		var msg envelope
		if err := json.Unmarshal(data, &msg); err != nil {
			log.Printf("Ignoring invalid message from backend: %v", err)
			continue
		}
		switch msg.Type {
		case "welcome":
			log.Printf("Connected to backend as agent %s", msg.AgentID)
			if msg.HeartbeatInterval > 0 {
				select {
				case heartbeat <- time.Duration(msg.HeartbeatInterval) * time.Second:
				default:
				}
			}
		case "request":
			s.serve(sessionCtx, msg)
		default:
			log.Printf("Ignoring unknown message type %q", msg.Type)
		}
	}
}

type session struct {
	conn    *websocket.Conn
	handler Handler
	writeMu sync.Mutex
	slots   chan struct{}
}

func (s *session) write(v any) error {
	s.writeMu.Lock()
	defer s.writeMu.Unlock()
	_ = s.conn.SetWriteDeadline(time.Now().Add(writeTimeout))
	return s.conn.WriteJSON(v)
}

func (s *session) heartbeatLoop(ctx context.Context, intervals <-chan time.Duration) {
	ticker := time.NewTicker(defaultHeartbeatInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case interval := <-intervals:
			ticker.Reset(interval)
		case <-ticker.C:
			if err := s.write(map[string]string{"type": "heartbeat"}); err != nil {
				log.Printf("Heartbeat failed: %v", err)
				_ = s.conn.Close()
				return
			}
		}
	}
}

// serve runs a request in its own goroutine so a slow plugin does not block
// the connection; at most maxConcurrentRequests run at once.
func (s *session) serve(ctx context.Context, msg envelope) {
	if msg.ID == "" {
		log.Printf("Ignoring request without id (method %q)", msg.Method)
		return
	}
	select {
	case s.slots <- struct{}{}:
	default:
		_ = s.write(response{Type: "response", ID: msg.ID, Error: "agent is busy"})
		return
	}
	go func() {
		defer func() { <-s.slots }()
		reqCtx, cancel := context.WithTimeout(ctx, defaultRequestTimeout)
		defer cancel()

		resp := response{Type: "response", ID: msg.ID}
		result, err := s.safeHandle(reqCtx, msg.Method, msg.Params)
		if err != nil {
			resp.Error = err.Error()
		} else {
			resp.OK = true
			resp.Result = result
		}
		if err := s.write(resp); err != nil {
			log.Printf("Failed to answer request %s: %v", msg.ID, err)
		}
	}()
}

func (s *session) safeHandle(ctx context.Context, method string, params json.RawMessage) (result any, err error) {
	defer func() {
		if r := recover(); r != nil {
			err = fmt.Errorf("internal error handling %q: %v", method, r)
		}
	}()
	return s.handler(ctx, method, params)
}
