// Package plugin defines how the agent drives a machine's power.
//
// A plugin is one way of acting on a machine (Wake-on-LAN magic packet, a BMC
// such as iDRAC over Redfish, IPMI, a smart plug...). The backend chooses the
// plugin and passes it an opaque JSON config describing the target; the plugin
// validates that config itself. Each plugin also publishes a JSON Schema of its
// config so the web UI can build the matching form without knowing the plugin.
package plugin

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sort"
	"sync"
)

// Standard actions. A plugin lists the ones it supports in Info.Actions.
// power_off and reboot ask the operating system to shut down cleanly; the
// _force variants cut or cycle the power without waiting for it.
const (
	ActionPowerOn       = "power_on"
	ActionPowerOff      = "power_off"
	ActionPowerOffForce = "power_off_force"
	ActionReboot        = "reboot"
	ActionRebootForce   = "reboot_force"
	ActionStatus        = "status"
)

var (
	// ErrUnknownPlugin is returned when no plugin is registered under a name.
	ErrUnknownPlugin = errors.New("unknown plugin")
	// ErrUnsupportedAction is returned when a plugin does not support an action.
	ErrUnsupportedAction = errors.New("unsupported action")
	// ErrInvalidConfig wraps target config validation errors.
	ErrInvalidConfig = errors.New("invalid config")
)

// Info describes a plugin to the backend (sent in the agent's hello message).
type Info struct {
	Name         string          `json:"name"`
	Version      string          `json:"version"`
	Description  string          `json:"description"`
	Actions      []string        `json:"actions"`
	ConfigSchema json.RawMessage `json:"config_schema,omitempty"`
}

// Plugin performs power actions on a target described by a JSON config.
type Plugin interface {
	Info() Info
	// Execute runs action against the target described by config. It must honour
	// ctx cancellation and return a JSON-serialisable result.
	Execute(ctx context.Context, action string, config json.RawMessage) (map[string]any, error)
}

// Registry holds the plugins compiled into the agent.
type Registry struct {
	mu      sync.RWMutex
	plugins map[string]Plugin
}

// NewRegistry returns an empty registry.
func NewRegistry() *Registry {
	return &Registry{plugins: make(map[string]Plugin)}
}

// Register adds a plugin. Names must be unique and non-empty.
func (r *Registry) Register(p Plugin) error {
	name := p.Info().Name
	if name == "" {
		return errors.New("plugin name is empty")
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	if _, exists := r.plugins[name]; exists {
		return fmt.Errorf("plugin %q is already registered", name)
	}
	r.plugins[name] = p
	return nil
}

// Get returns the plugin registered under name.
func (r *Registry) Get(name string) (Plugin, bool) {
	r.mu.RLock()
	defer r.mu.RUnlock()
	p, ok := r.plugins[name]
	return p, ok
}

// List returns the description of every plugin, sorted by name.
func (r *Registry) List() []Info {
	r.mu.RLock()
	defer r.mu.RUnlock()
	infos := make([]Info, 0, len(r.plugins))
	for _, p := range r.plugins {
		infos = append(infos, p.Info())
	}
	sort.Slice(infos, func(i, j int) bool { return infos[i].Name < infos[j].Name })
	return infos
}

// Execute runs action through the named plugin after checking it supports it.
func (r *Registry) Execute(ctx context.Context, name, action string, config json.RawMessage) (map[string]any, error) {
	p, ok := r.Get(name)
	if !ok {
		return nil, fmt.Errorf("%w: %q", ErrUnknownPlugin, name)
	}
	if !slices.Contains(p.Info().Actions, action) {
		return nil, fmt.Errorf("%w: plugin %q does not support %q", ErrUnsupportedAction, name, action)
	}
	return p.Execute(ctx, action, config)
}
