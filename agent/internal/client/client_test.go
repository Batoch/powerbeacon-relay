package client

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"
)

var upgrader = websocket.Upgrader{}

func TestNormalizeBackendURL(t *testing.T) {
	got, err := NormalizeBackendURL(" https://pb.example.com/base/ ")
	if err != nil || got != "https://pb.example.com/base" {
		t.Fatalf("got %q, %v", got, err)
	}
	for _, bad := range []string{"pb.example.com", "ftp://pb", "http://"} {
		if _, err := NormalizeBackendURL(bad); err == nil {
			t.Errorf("%q: expected an error", bad)
		}
	}
	if WebSocketURL("https://pb.example.com/base") != "wss://pb.example.com/base/api/agents/ws" {
		t.Fatal("unexpected wss URL")
	}
	if WebSocketURL("http://10.0.0.1:8000") != "ws://10.0.0.1:8000/api/agents/ws" {
		t.Fatal("unexpected ws URL")
	}
}

func TestEnroll(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/agents/enroll" || r.Method != http.MethodPost {
			http.NotFound(w, r)
			return
		}
		var req EnrollRequest
		_ = json.NewDecoder(r.Body).Decode(&req)
		if req.EnrollmentToken != "good-token" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.WriteHeader(http.StatusCreated)
		_ = json.NewEncoder(w).Encode(Credentials{AgentID: "agent-1", Token: "secret"})
	}))
	defer srv.Close()

	creds, err := Enroll(context.Background(), nil, srv.URL, EnrollRequest{EnrollmentToken: "good-token", Hostname: "h"})
	if err != nil || creds.AgentID != "agent-1" || creds.Token != "secret" {
		t.Fatalf("got %+v, %v", creds, err)
	}
	if _, err := Enroll(context.Background(), nil, srv.URL, EnrollRequest{EnrollmentToken: "bad"}); !errors.Is(err, ErrUnauthorized) {
		t.Fatalf("expected ErrUnauthorized, got %v", err)
	}
}

// fakeBackend accepts one agent connection per call of serve.
func fakeBackend(t *testing.T, serve func(t *testing.T, conn *websocket.Conn)) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/agents/ws" {
			http.NotFound(w, r)
			return
		}
		if r.Header.Get("Authorization") != "Bearer secret" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		conn, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			t.Errorf("upgrade: %v", err)
			return
		}
		defer conn.Close()
		serve(t, conn)
	}))
}

func testConfig(url, token string, handler Handler) Config {
	return Config{
		BackendURL: url,
		Token:      token,
		Hello: func() Hello {
			return Hello{Hostname: "relay", OS: "linux", Version: "test", Plugins: []string{"wol"}}
		},
		Handler: handler,
	}
}

func TestRunServesRequestsThenStopsWhenUnauthorized(t *testing.T) {
	got := make(chan map[string]any, 1)
	srv := fakeBackend(t, func(t *testing.T, conn *websocket.Conn) {
		var hello map[string]any
		if err := conn.ReadJSON(&hello); err != nil || hello["type"] != "hello" || hello["hostname"] != "relay" {
			t.Errorf("bad hello %v: %v", hello, err)
			return
		}
		_ = conn.WriteJSON(map[string]any{"type": "welcome", "agent_id": "agent-1", "heartbeat_interval": 30})
		_ = conn.WriteJSON(map[string]any{
			"type": "request", "id": "req-1", "method": "power.execute",
			"params": map[string]any{"plugin": "wol"},
		})
		var resp map[string]any
		if err := conn.ReadJSON(&resp); err != nil {
			t.Errorf("read response: %v", err)
			return
		}
		got <- resp
		// The agent was deleted: the backend closes with 4401.
		_ = conn.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(closeUnauthorized, "gone"))
		time.Sleep(100 * time.Millisecond)
	})
	defer srv.Close()

	handler := func(_ context.Context, method string, params json.RawMessage) (any, error) {
		return map[string]any{"method": method, "params": string(params)}, nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	err := Run(ctx, testConfig(srv.URL, "secret", handler))
	if !errors.Is(err, ErrUnauthorized) {
		t.Fatalf("Run returned %v, want ErrUnauthorized", err)
	}
	resp := <-got
	if resp["type"] != "response" || resp["id"] != "req-1" || resp["ok"] != true {
		t.Fatalf("unexpected response %v", resp)
	}
	if result := resp["result"].(map[string]any); result["method"] != "power.execute" {
		t.Fatalf("unexpected result %v", result)
	}
}

func TestRunReportsHandlerErrors(t *testing.T) {
	got := make(chan map[string]any, 1)
	srv := fakeBackend(t, func(t *testing.T, conn *websocket.Conn) {
		var hello map[string]any
		_ = conn.ReadJSON(&hello)
		_ = conn.WriteJSON(map[string]any{"type": "request", "id": "req-2", "method": "boom"})
		var resp map[string]any
		_ = conn.ReadJSON(&resp)
		got <- resp
		_ = conn.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(closeUnauthorized, ""))
		time.Sleep(100 * time.Millisecond)
	})
	defer srv.Close()

	handler := func(context.Context, string, json.RawMessage) (any, error) {
		panic("plugin crashed")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = Run(ctx, testConfig(srv.URL, "secret", handler))

	resp := <-got
	if resp["ok"] != false || resp["error"] == "" {
		t.Fatalf("expected an error response, got %v", resp)
	}
}

func TestRunRejectedAtHandshake(t *testing.T) {
	srv := fakeBackend(t, func(*testing.T, *websocket.Conn) {})
	defer srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := Run(ctx, testConfig(srv.URL, "wrong", nil)); !errors.Is(err, ErrUnauthorized) {
		t.Fatalf("Run returned %v, want ErrUnauthorized", err)
	}
}

func TestRunReconnectsAfterDrop(t *testing.T) {
	var connections atomic.Int32
	srv := fakeBackend(t, func(t *testing.T, conn *websocket.Conn) {
		n := connections.Add(1)
		var hello map[string]any
		_ = conn.ReadJSON(&hello)
		if n == 1 {
			return // drop the first connection abruptly
		}
		_ = conn.WriteMessage(websocket.CloseMessage, websocket.FormatCloseMessage(closeUnauthorized, ""))
		time.Sleep(100 * time.Millisecond)
	})
	defer srv.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := Run(ctx, testConfig(srv.URL, "secret", nil)); !errors.Is(err, ErrUnauthorized) {
		t.Fatalf("Run returned %v", err)
	}
	if connections.Load() != 2 {
		t.Fatalf("expected 2 connections, got %d", connections.Load())
	}
}

func TestRunStopsOnContextCancel(t *testing.T) {
	srv := fakeBackend(t, func(t *testing.T, conn *websocket.Conn) {
		for {
			if _, _, err := conn.ReadMessage(); err != nil {
				return
			}
		}
	})
	defer srv.Close()

	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- Run(ctx, testConfig(srv.URL, "secret", nil)) }()
	time.Sleep(200 * time.Millisecond)
	cancel()
	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) {
			t.Fatalf("Run returned %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("Run did not stop after cancel")
	}
}
