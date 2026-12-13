// Package client talks to the PowerBeacon backend. Every connection is opened
// by the agent: an HTTP(S) call to enroll once, then a long-lived WebSocket.
package client

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// ErrUnauthorized means the backend rejected the agent's credentials: the agent
// was deleted or re-enrolled elsewhere, or an enrollment token is invalid.
var ErrUnauthorized = errors.New("backend rejected the agent credentials")

// EnrollRequest is sent to POST /api/agents/enroll.
type EnrollRequest struct {
	EnrollmentToken string `json:"enrollment_token"`
	Hostname        string `json:"hostname"`
	OS              string `json:"os"`
	Version         string `json:"version"`
}

// Credentials are returned by a successful enrollment.
type Credentials struct {
	AgentID string `json:"agent_id"`
	Token   string `json:"token"`
}

// NormalizeBackendURL validates the backend base URL and strips trailing slashes.
func NormalizeBackendURL(raw string) (string, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return "", fmt.Errorf("invalid backend URL: %w", err)
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return "", fmt.Errorf("backend URL must start with http:// or https://, got %q", raw)
	}
	if u.Host == "" {
		return "", fmt.Errorf("backend URL %q has no host", raw)
	}
	u.Path = strings.TrimRight(u.Path, "/")
	u.RawQuery, u.Fragment = "", ""
	return u.String(), nil
}

// Enroll exchanges a one-time enrollment token for agent credentials.
func Enroll(ctx context.Context, httpClient *http.Client, backendURL string, req EnrollRequest) (Credentials, error) {
	var creds Credentials
	body, err := json.Marshal(req)
	if err != nil {
		return creds, err
	}
	if httpClient == nil {
		httpClient = &http.Client{Timeout: 15 * time.Second}
	}
	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost, backendURL+"/api/agents/enroll", bytes.NewReader(body))
	if err != nil {
		return creds, err
	}
	httpReq.Header.Set("Content-Type", "application/json")

	resp, err := httpClient.Do(httpReq)
	if err != nil {
		return creds, fmt.Errorf("enrollment request failed: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		return creds, fmt.Errorf("%w: enrollment token is invalid, expired or already used", ErrUnauthorized)
	}
	if resp.StatusCode != http.StatusCreated && resp.StatusCode != http.StatusOK {
		msg, _ := io.ReadAll(io.LimitReader(resp.Body, 4096))
		return creds, fmt.Errorf("enrollment failed with status %d: %s", resp.StatusCode, strings.TrimSpace(string(msg)))
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&creds); err != nil {
		return creds, fmt.Errorf("decode enrollment response: %w", err)
	}
	if creds.AgentID == "" || creds.Token == "" {
		return creds, errors.New("enrollment response is missing credentials")
	}
	return creds, nil
}
