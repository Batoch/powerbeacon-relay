// Package agent maps backend requests to the agent's capabilities.
package agent

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/reachability"
	"github.com/Batoch/powerbeacon-relay/agent/internal/wol"
)

// Methods the backend can call.
const (
	MethodPowerExecute      = "power.execute"
	MethodReachabilityProbe = "reachability.probe"
	MethodNetworkDiscover   = "network.discover"
)

// ErrUnknownMethod is returned for methods this agent does not implement.
var ErrUnknownMethod = errors.New("unknown method")

// PowerExecuteParams are the parameters of power.execute.
type PowerExecuteParams struct {
	Plugin string          `json:"plugin"`
	Action string          `json:"action"`
	Config json.RawMessage `json:"config"`
}

// Dispatcher serves backend requests.
type Dispatcher struct {
	Plugins *plugin.Registry
	// Replaceable in tests.
	Probe    func(ctx context.Context, mac, ip string) (reachability.ProbeResponse, error)
	Discover func(ctx context.Context) (reachability.DiscoveryResponse, error)
}

// NewDispatcher returns a dispatcher using the real network probes.
func NewDispatcher(plugins *plugin.Registry) *Dispatcher {
	return &Dispatcher{
		Plugins:  plugins,
		Probe:    reachability.ProbeDevice,
		Discover: reachability.DiscoverNetwork,
	}
}

// Handle implements client.Handler.
func (d *Dispatcher) Handle(ctx context.Context, method string, params json.RawMessage) (any, error) {
	switch method {
	case MethodPowerExecute:
		var p PowerExecuteParams
		if err := decode(params, &p); err != nil {
			return nil, err
		}
		if p.Plugin == "" || p.Action == "" {
			return nil, errors.New("plugin and action are required")
		}
		return d.Plugins.Execute(ctx, p.Plugin, p.Action, p.Config)

	case MethodReachabilityProbe:
		var p reachability.ProbeRequest
		if err := decode(params, &p); err != nil {
			return nil, err
		}
		if p.MAC == "" && p.IP == "" {
			return nil, errors.New("a MAC or an IP address is required")
		}
		if p.MAC != "" {
			if err := wol.ValidateMAC(p.MAC); err != nil {
				return nil, fmt.Errorf("invalid MAC address: %w", err)
			}
		}
		if p.IP != "" && net.ParseIP(p.IP) == nil {
			return nil, fmt.Errorf("invalid IP address %q", p.IP)
		}
		return d.Probe(ctx, p.MAC, p.IP)

	case MethodNetworkDiscover:
		return d.Discover(ctx)

	default:
		return nil, fmt.Errorf("%w: %q", ErrUnknownMethod, method)
	}
}

func decode(params json.RawMessage, v any) error {
	if len(params) == 0 {
		params = json.RawMessage(`{}`)
	}
	if err := json.Unmarshal(params, v); err != nil {
		return fmt.Errorf("invalid params: %w", err)
	}
	return nil
}
