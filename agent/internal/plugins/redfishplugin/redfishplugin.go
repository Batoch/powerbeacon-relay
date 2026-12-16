// Package redfishplugin drives a server's power through its BMC's Redfish API
// (Dell iDRAC, HPE iLO, Lenovo XClarity, Supermicro, OpenBMC...).
//
// The agent talks to the BMC from its own network, so the BMC never has to be
// reachable from the backend. Credentials arrive with each request and are not
// stored by the agent.
package redfishplugin

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
)

const (
	// Name is the plugin name the backend refers to.
	Name    = "redfish"
	version = "1.0.0"

	requestTimeout = 20 * time.Second
	maxBodyBytes   = 1 << 20
	systemsPath    = "/redfish/v1/Systems"
)

// actionTimeout bounds a whole action, which can take up to four requests
// (systems collection, system, ActionInfo, reset). It stays below the
// backend's 45 s plugin timeout so that a slow BMC is reported as an error
// rather than as a timeout. A variable so that tests can shorten it.
var actionTimeout = 40 * time.Second

// Redfish power states (ComputerSystem.PowerState).
const (
	stateOn  = "On"
	stateOff = "Off"
)

// Config is the target description sent by the backend.
type Config struct {
	// Host is the BMC address: "10.0.0.5", "idrac.lan:8443" or a full
	// "https://idrac.lan" URL. HTTPS is used when no scheme is given.
	Host     string `json:"host"`
	Username string `json:"username"`
	Password string `json:"password"`
	// SystemID selects a member of /redfish/v1/Systems (e.g.
	// "System.Embedded.1"). Optional when the BMC manages a single system.
	SystemID string `json:"system_id,omitempty"`
	// TLSSkipVerify accepts the BMC's certificate without checking it. Most
	// BMCs ship with a self-signed certificate.
	TLSSkipVerify bool `json:"tls_skip_verify,omitempty"`
}

var configSchema = json.RawMessage(`{
  "type": "object",
  "required": ["host", "username", "password"],
  "properties": {
    "host": {"type": "string", "title": "BMC address", "description": "IP, host[:port] or https:// URL of the iDRAC, iLO or other Redfish BMC"},
    "username": {"type": "string", "title": "Username"},
    "password": {"type": "string", "title": "Password", "format": "password", "writeOnly": true},
    "system_id": {"type": "string", "title": "System ID", "description": "Only needed when the BMC manages several systems, e.g. System.Embedded.1"},
    "tls_skip_verify": {"type": "boolean", "title": "Skip TLS certificate check", "description": "Needed for the self-signed certificates most BMCs ship with", "default": false}
  },
  "additionalProperties": false
}`)

// resetTypes maps each action to the Redfish ResetType it sends, and the power
// state in which the action has nothing left to do.
var resetTypes = map[string]struct {
	resetType string
	doneState string
}{
	plugin.ActionPowerOn:       {"On", stateOn},
	plugin.ActionPowerOff:      {"GracefulShutdown", stateOff},
	plugin.ActionPowerOffForce: {"ForceOff", stateOff},
	plugin.ActionReboot:        {"GracefulRestart", ""},
	plugin.ActionRebootForce:   {"ForceRestart", ""},
}

// Plugin is the Redfish plugin.
type Plugin struct {
	// newTransport builds the HTTP transport for one target; replaceable in tests.
	newTransport func(cfg Config) http.RoundTripper
}

// New returns the plugin.
func New() *Plugin { return &Plugin{newTransport: defaultTransport} }

// Info implements plugin.Plugin.
func (p *Plugin) Info() plugin.Info {
	return plugin.Info{
		Name:        Name,
		Version:     version,
		Description: "Server power through the BMC's Redfish API (iDRAC, iLO, XClarity, Supermicro, OpenBMC)",
		Actions: []string{
			plugin.ActionPowerOn,
			plugin.ActionPowerOff,
			plugin.ActionPowerOffForce,
			plugin.ActionReboot,
			plugin.ActionRebootForce,
			plugin.ActionStatus,
		},
		ConfigSchema: configSchema,
	}
}

// ParseConfig decodes and validates a target config and returns the BMC base URL.
func ParseConfig(raw json.RawMessage) (Config, *url.URL, error) {
	var cfg Config
	if len(raw) == 0 {
		return cfg, nil, fmt.Errorf("%w: config is required", plugin.ErrInvalidConfig)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&cfg); err != nil {
		return cfg, nil, fmt.Errorf("%w: %v", plugin.ErrInvalidConfig, err)
	}
	if cfg.Username == "" || cfg.Password == "" {
		return cfg, nil, fmt.Errorf("%w: username and password are required", plugin.ErrInvalidConfig)
	}
	if strings.ContainsAny(cfg.SystemID, "/?#") {
		return cfg, nil, fmt.Errorf("%w: system_id %q is not a plain identifier", plugin.ErrInvalidConfig, cfg.SystemID)
	}
	base, err := baseURL(cfg.Host)
	if err != nil {
		return cfg, nil, fmt.Errorf("%w: host: %v", plugin.ErrInvalidConfig, err)
	}
	return cfg, base, nil
}

func baseURL(host string) (*url.URL, error) {
	host = strings.TrimSpace(host)
	if host == "" {
		return nil, errors.New("is required")
	}
	if !strings.Contains(host, "://") {
		host = "https://" + host
	}
	u, err := url.Parse(host)
	if err != nil {
		return nil, err
	}
	if u.Scheme != "https" && u.Scheme != "http" {
		return nil, fmt.Errorf("unsupported scheme %q", u.Scheme)
	}
	if u.Hostname() == "" {
		return nil, errors.New("has no host name")
	}
	if u.User != nil || u.RawQuery != "" || u.Fragment != "" || strings.Trim(u.Path, "/") != "" {
		return nil, errors.New("must be a host, host:port or scheme://host[:port] without path or credentials")
	}
	return &url.URL{Scheme: u.Scheme, Host: u.Host}, nil
}

func defaultTransport(cfg Config) http.RoundTripper {
	t := http.DefaultTransport.(*http.Transport).Clone()
	t.TLSClientConfig = &tls.Config{
		MinVersion: tls.VersionTLS12,
		// The user opts in per target: BMCs commonly use self-signed certificates.
		InsecureSkipVerify: cfg.TLSSkipVerify, //nolint:gosec
	}
	t.DialContext = (&net.Dialer{Timeout: 10 * time.Second}).DialContext
	return t
}

// Execute implements plugin.Plugin.
func (p *Plugin) Execute(ctx context.Context, action string, raw json.RawMessage) (map[string]any, error) {
	if _, ok := resetTypes[action]; !ok && action != plugin.ActionStatus {
		return nil, fmt.Errorf("%w: %q", plugin.ErrUnsupportedAction, action)
	}
	cfg, base, err := ParseConfig(raw)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, actionTimeout)
	defer cancel()
	transport := p.newTransport(cfg)
	c := &bmcClient{
		base: base,
		cfg:  cfg,
		http: &http.Client{
			Transport: transport,
			// Never follow a redirect with the credentials attached.
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}
	if t, ok := transport.(*http.Transport); ok {
		defer t.CloseIdleConnections()
	}

	sys, err := c.system(ctx)
	if err != nil {
		return nil, err
	}

	if action == plugin.ActionStatus {
		return map[string]any{
			"power_state":  sys.PowerState,
			"system_id":    sys.ID,
			"manufacturer": sys.Manufacturer,
			"model":        sys.Model,
			"health":       sys.Status.Health,
		}, nil
	}

	reset := resetTypes[action]
	result := map[string]any{
		"system_id":          sys.ID,
		"power_state_before": sys.PowerState,
		"reset_type":         reset.resetType,
	}
	if reset.doneState != "" && sys.PowerState == reset.doneState {
		result["changed"] = false
		return result, nil
	}
	if reset.doneState == "" && sys.PowerState == stateOff {
		return nil, fmt.Errorf("system %s is off: power it on instead of rebooting it", sys.ID)
	}

	if err := c.reset(ctx, sys, reset.resetType); err != nil {
		return nil, err
	}
	log.Printf("redfish: sent %s to %s (system %s, was %s)", reset.resetType, base.Host, sys.ID, sys.PowerState)
	result["changed"] = true
	return result, nil
}

// computerSystem holds the fields of a Redfish ComputerSystem the plugin uses.
type computerSystem struct {
	ODataID      string `json:"@odata.id"`
	ID           string `json:"Id"`
	PowerState   string `json:"PowerState"`
	Manufacturer string `json:"Manufacturer"`
	Model        string `json:"Model"`
	Status       struct {
		Health string `json:"Health"`
	} `json:"Status"`
	Actions struct {
		Reset struct {
			Target           string   `json:"target"`
			AllowableValues  []string `json:"ResetType@Redfish.AllowableValues"`
			ActionInfoTarget string   `json:"@Redfish.ActionInfo"`
		} `json:"#ComputerSystem.Reset"`
	} `json:"Actions"`
}

type bmcClient struct {
	base *url.URL
	cfg  Config
	http *http.Client
}

// system loads the target ComputerSystem, finding it when no ID was given.
func (c *bmcClient) system(ctx context.Context) (*computerSystem, error) {
	path := systemsPath + "/" + c.cfg.SystemID
	if c.cfg.SystemID == "" {
		var coll struct {
			Members []struct {
				ODataID string `json:"@odata.id"`
			} `json:"Members"`
		}
		if err := c.do(ctx, http.MethodGet, systemsPath, nil, &coll); err != nil {
			return nil, err
		}
		switch len(coll.Members) {
		case 0:
			return nil, errors.New("the BMC lists no system under " + systemsPath)
		case 1:
			path = coll.Members[0].ODataID
		default:
			ids := make([]string, 0, len(coll.Members))
			for _, m := range coll.Members {
				ids = append(ids, m.ODataID[strings.LastIndex(m.ODataID, "/")+1:])
			}
			return nil, fmt.Errorf("%w: the BMC manages several systems, set system_id to one of %s",
				plugin.ErrInvalidConfig, strings.Join(ids, ", "))
		}
	}
	var sys computerSystem
	if err := c.do(ctx, http.MethodGet, path, nil, &sys); err != nil {
		return nil, err
	}
	if sys.ID == "" {
		sys.ID = path[strings.LastIndex(path, "/")+1:]
	}
	return &sys, nil
}

// reset posts a ComputerSystem.Reset action after checking the BMC allows it.
func (c *bmcClient) reset(ctx context.Context, sys *computerSystem, resetType string) error {
	action := sys.Actions.Reset
	target := action.Target
	if target == "" {
		if sys.ODataID == "" {
			return fmt.Errorf("system %s does not advertise a Reset action", sys.ID)
		}
		target = strings.TrimSuffix(sys.ODataID, "/") + "/Actions/ComputerSystem.Reset"
	}

	allowed := action.AllowableValues
	if len(allowed) == 0 && action.ActionInfoTarget != "" {
		allowed = c.actionInfoResetTypes(ctx, action.ActionInfoTarget)
	}
	if len(allowed) > 0 && !slices.Contains(allowed, resetType) {
		return fmt.Errorf("%w: the BMC does not support ResetType %s on system %s (allowed: %s)",
			plugin.ErrUnsupportedAction, resetType, sys.ID, strings.Join(allowed, ", "))
	}
	return c.do(ctx, http.MethodPost, target, map[string]string{"ResetType": resetType}, nil)
}

// actionInfoResetTypes reads the allowed ResetType values from an ActionInfo
// resource (HPE iLO and others). Failures are not fatal: the BMC still checks.
func (c *bmcClient) actionInfoResetTypes(ctx context.Context, path string) []string {
	var info struct {
		Parameters []struct {
			Name            string   `json:"Name"`
			AllowableValues []string `json:"AllowableValues"`
		} `json:"Parameters"`
	}
	if err := c.do(ctx, http.MethodGet, path, nil, &info); err != nil {
		return nil
	}
	for _, p := range info.Parameters {
		if p.Name == "ResetType" {
			return p.AllowableValues
		}
	}
	return nil
}

// do sends one authenticated request to a path on the BMC and decodes the
// JSON answer into out (when not nil).
func (c *bmcClient) do(ctx context.Context, method, path string, body, out any) error {
	ref, err := url.Parse(path)
	if err != nil || ref.IsAbs() || ref.Host != "" || !strings.HasPrefix(ref.Path, "/redfish/") {
		return fmt.Errorf("refusing to follow BMC link %q", path)
	}
	target := c.base.ResolveReference(ref)

	var reader io.Reader
	if body != nil {
		data, err := json.Marshal(body)
		if err != nil {
			return err
		}
		reader = bytes.NewReader(data)
	}

	ctx, cancel := context.WithTimeout(ctx, requestTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, target.String(), reader)
	if err != nil {
		return err
	}
	req.SetBasicAuth(c.cfg.Username, c.cfg.Password)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("OData-Version", "4.0")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}

	resp, err := c.http.Do(req)
	if err != nil {
		return fmt.Errorf("%s %s: %w", method, target.Path, err)
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, maxBodyBytes))
	if err != nil {
		return fmt.Errorf("%s %s: reading response: %w", method, target.Path, err)
	}

	switch {
	case resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden:
		return fmt.Errorf("%s %s: the BMC rejected the credentials (HTTP %d)", method, target.Path, resp.StatusCode)
	case resp.StatusCode >= 300:
		return fmt.Errorf("%s %s: HTTP %d%s", method, target.Path, resp.StatusCode, redfishError(data))
	}
	if out == nil || len(bytes.TrimSpace(data)) == 0 {
		return nil
	}
	if err := json.Unmarshal(data, out); err != nil {
		return fmt.Errorf("%s %s: invalid JSON from the BMC: %w", method, target.Path, err)
	}
	return nil
}

// redfishError extracts the human-readable message of a Redfish error body.
func redfishError(data []byte) string {
	var body struct {
		Error struct {
			Message      string `json:"message"`
			ExtendedInfo []struct {
				Message string `json:"Message"`
			} `json:"@Message.ExtendedInfo"`
		} `json:"error"`
	}
	if json.Unmarshal(data, &body) != nil {
		return ""
	}
	msgs := make([]string, 0, 1+len(body.Error.ExtendedInfo))
	for _, info := range body.Error.ExtendedInfo {
		if info.Message != "" {
			msgs = append(msgs, info.Message)
		}
	}
	if len(msgs) == 0 && body.Error.Message != "" {
		msgs = append(msgs, body.Error.Message)
	}
	if len(msgs) == 0 {
		return ""
	}
	return ": " + strings.Join(msgs, " ")
}
