// Package wolplugin powers machines on with a Wake-on-LAN magic packet.
package wolplugin

import (
	"context"
	"encoding/json"
	"fmt"
	"log"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/wol"
)

const (
	// Name is the plugin name the backend refers to.
	Name    = "wol"
	version = "1.0.0"

	defaultBroadcast = "255.255.255.255"
)

// Config is the target description sent by the backend.
type Config struct {
	MAC       string `json:"mac"`
	Broadcast string `json:"broadcast,omitempty"`
	Port      int    `json:"port,omitempty"`
}

var configSchema = json.RawMessage(`{
  "type": "object",
  "required": ["mac"],
  "properties": {
    "mac": {"type": "string", "title": "MAC address", "pattern": "^([0-9A-Fa-f]{2}[:-]?){5}[0-9A-Fa-f]{2}$"},
    "broadcast": {"type": "string", "title": "Broadcast address", "default": "255.255.255.255"},
    "port": {"type": "integer", "title": "UDP port", "default": 9, "minimum": 1, "maximum": 65535}
  },
  "additionalProperties": false
}`)

// Sender sends a magic packet; replaceable in tests.
type Sender func(mac, broadcast string, port int) error

// Plugin is the Wake-on-LAN plugin.
type Plugin struct {
	send Sender
}

// New returns the plugin sending real UDP packets.
func New() *Plugin { return &Plugin{send: wol.SendWakeOnLAN} }

// NewWithSender returns the plugin using a custom sender (tests).
func NewWithSender(send Sender) *Plugin { return &Plugin{send: send} }

// Info implements plugin.Plugin.
func (p *Plugin) Info() plugin.Info {
	return plugin.Info{
		Name:         Name,
		Version:      version,
		Description:  "Wake-on-LAN magic packet broadcast on the agent's network",
		Actions:      []string{plugin.ActionPowerOn},
		ConfigSchema: configSchema,
	}
}

// ParseConfig decodes and validates a target config, applying defaults.
func ParseConfig(raw json.RawMessage) (Config, error) {
	var cfg Config
	if len(raw) == 0 {
		return cfg, fmt.Errorf("%w: config is required", plugin.ErrInvalidConfig)
	}
	if err := json.Unmarshal(raw, &cfg); err != nil {
		return cfg, fmt.Errorf("%w: %v", plugin.ErrInvalidConfig, err)
	}
	if cfg.MAC == "" {
		return cfg, fmt.Errorf("%w: mac is required", plugin.ErrInvalidConfig)
	}
	if err := wol.ValidateMAC(cfg.MAC); err != nil {
		return cfg, fmt.Errorf("%w: mac: %v", plugin.ErrInvalidConfig, err)
	}
	if cfg.Broadcast == "" {
		cfg.Broadcast = defaultBroadcast
	}
	if err := wol.ValidateBroadcastAddr(cfg.Broadcast); err != nil {
		return cfg, fmt.Errorf("%w: broadcast: %v", plugin.ErrInvalidConfig, err)
	}
	if cfg.Port == 0 {
		cfg.Port = wol.DefaultPort
	}
	if cfg.Port < 1 || cfg.Port > 65535 {
		return cfg, fmt.Errorf("%w: port %d out of range", plugin.ErrInvalidConfig, cfg.Port)
	}
	return cfg, nil
}

// Execute implements plugin.Plugin.
func (p *Plugin) Execute(_ context.Context, action string, raw json.RawMessage) (map[string]any, error) {
	if action != plugin.ActionPowerOn {
		return nil, fmt.Errorf("%w: %q", plugin.ErrUnsupportedAction, action)
	}
	cfg, err := ParseConfig(raw)
	if err != nil {
		return nil, err
	}
	log.Printf("wol: sending magic packet to %s via %s:%d", cfg.MAC, cfg.Broadcast, cfg.Port)
	if err := p.send(cfg.MAC, cfg.Broadcast, cfg.Port); err != nil {
		return nil, err
	}
	return map[string]any{"sent": true, "mac": cfg.MAC, "broadcast": cfg.Broadcast, "port": cfg.Port}, nil
}
