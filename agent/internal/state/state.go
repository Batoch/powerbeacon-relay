// Package state persists the agent's credentials between restarts.
package state

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
)

// State is what the agent keeps on disk after enrolling.
type State struct {
	AgentID    string `json:"agent_id"`
	Token      string `json:"token"`
	BackendURL string `json:"backend_url"`
	// SHA-256 of the enrollment token that produced these credentials, so a
	// restart with the same (consumed) enrollment token does not re-enroll.
	EnrollmentTokenSHA256 string `json:"enrollment_token_sha256,omitempty"`
}

// ErrNotFound is returned by Load when no state file exists yet.
var ErrNotFound = errors.New("no agent state")

// DefaultPath returns the platform's default state file location.
func DefaultPath() string {
	switch runtime.GOOS {
	case "windows":
		base := os.Getenv("ProgramData")
		if base == "" {
			base = `C:\ProgramData`
		}
		return filepath.Join(base, "PowerBeacon", "agent-state.json")
	case "darwin":
		return "/Library/Application Support/PowerBeacon/agent-state.json"
	default:
		return "/var/lib/powerbeacon-agent/state.json"
	}
}

// HashEnrollmentToken returns the hex SHA-256 of an enrollment token.
func HashEnrollmentToken(token string) string {
	sum := sha256.Sum256([]byte(token))
	return hex.EncodeToString(sum[:])
}

// Load reads the state file.
func Load(path string) (State, error) {
	var s State
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return s, ErrNotFound
	}
	if err != nil {
		return s, fmt.Errorf("read agent state: %w", err)
	}
	if err := json.Unmarshal(data, &s); err != nil {
		return s, fmt.Errorf("parse agent state %s: %w", path, err)
	}
	if s.AgentID == "" || s.Token == "" {
		return s, fmt.Errorf("agent state %s is incomplete", path)
	}
	return s, nil
}

// Save writes the state file atomically, readable by its owner only.
func Save(path string, s State) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return fmt.Errorf("create state directory: %w", err)
	}
	data, err := json.MarshalIndent(s, "", "  ")
	if err != nil {
		return err
	}
	tmp, err := os.CreateTemp(filepath.Dir(path), ".agent-state-*")
	if err != nil {
		return fmt.Errorf("write agent state: %w", err)
	}
	defer os.Remove(tmp.Name())
	if err := tmp.Chmod(0o600); err != nil && runtime.GOOS != "windows" {
		tmp.Close()
		return fmt.Errorf("protect agent state: %w", err)
	}
	if _, err := tmp.Write(data); err != nil {
		tmp.Close()
		return fmt.Errorf("write agent state: %w", err)
	}
	if err := tmp.Close(); err != nil {
		return fmt.Errorf("write agent state: %w", err)
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		return fmt.Errorf("write agent state: %w", err)
	}
	return nil
}
