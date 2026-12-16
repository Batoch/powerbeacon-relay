package agent

import (
	"context"
	"encoding/json"
	"errors"
	"testing"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/plugins/wolplugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/reachability"
)

func newTestDispatcher(t *testing.T, sent *[]string) *Dispatcher {
	t.Helper()
	registry := plugin.NewRegistry()
	if err := registry.Register(wolplugin.NewWithSender(func(mac, _ string, _ int) error {
		*sent = append(*sent, mac)
		return nil
	})); err != nil {
		t.Fatal(err)
	}
	d := NewDispatcher(registry)
	d.Probe = func(_ context.Context, mac, ip string) (reachability.ProbeResponse, error) {
		return reachability.ProbeResponse{Online: true, ResolvedIP: ip}, nil
	}
	d.Discover = func(context.Context) (reachability.DiscoveryResponse, error) {
		return reachability.DiscoveryResponse{Message: "ok"}, nil
	}
	return d
}

func TestPowerExecuteRoutesToPlugin(t *testing.T) {
	var sent []string
	d := newTestDispatcher(t, &sent)
	_, err := d.Handle(context.Background(), MethodPowerExecute, json.RawMessage(
		`{"plugin":"wol","action":"power_on","config":{"mac":"aa:bb:cc:dd:ee:ff"}}`))
	if err != nil {
		t.Fatal(err)
	}
	if len(sent) != 1 || sent[0] != "aa:bb:cc:dd:ee:ff" {
		t.Fatalf("sent = %v", sent)
	}
}

func TestPowerExecuteErrors(t *testing.T) {
	var sent []string
	d := newTestDispatcher(t, &sent)
	cases := map[string]string{
		"missing fields": `{"plugin":"wol"}`,
		"unknown plugin": `{"plugin":"idrac","action":"power_on","config":{}}`,
		"bad action":     `{"plugin":"wol","action":"power_off","config":{"mac":"aa:bb:cc:dd:ee:ff"}}`,
		"bad config":     `{"plugin":"wol","action":"power_on","config":{"mac":"nope"}}`,
		"bad json":       `{`,
	}
	for name, params := range cases {
		if _, err := d.Handle(context.Background(), MethodPowerExecute, json.RawMessage(params)); err == nil {
			t.Errorf("%s: expected an error", name)
		}
	}
	if len(sent) != 0 {
		t.Fatalf("no packet should have been sent, got %v", sent)
	}
}

func TestReachabilityProbeValidatesInput(t *testing.T) {
	var sent []string
	d := newTestDispatcher(t, &sent)
	if _, err := d.Handle(context.Background(), MethodReachabilityProbe, json.RawMessage(`{"mac":"bad"}`)); err == nil {
		t.Fatal("expected invalid MAC to fail")
	}
	if _, err := d.Handle(context.Background(), MethodReachabilityProbe, json.RawMessage(`{"mac":"aa:bb:cc:dd:ee:ff","ip":"x"}`)); err == nil {
		t.Fatal("expected invalid IP to fail")
	}
	if _, err := d.Handle(context.Background(), MethodReachabilityProbe, json.RawMessage(`{}`)); err == nil {
		t.Fatal("expected a probe without MAC and IP to fail")
	}
	if result, err := d.Handle(context.Background(), MethodReachabilityProbe, json.RawMessage(`{"ip":"10.0.0.3"}`)); err != nil || !result.(reachability.ProbeResponse).Online {
		t.Fatalf("IP-only probe: %v %v", result, err)
	}
	result, err := d.Handle(context.Background(), MethodReachabilityProbe, json.RawMessage(`{"mac":"aa:bb:cc:dd:ee:ff","ip":"10.0.0.2"}`))
	if err != nil {
		t.Fatal(err)
	}
	if probe := result.(reachability.ProbeResponse); !probe.Online || probe.ResolvedIP != "10.0.0.2" {
		t.Fatalf("unexpected probe result %+v", probe)
	}
}

func TestUnknownMethod(t *testing.T) {
	var sent []string
	d := newTestDispatcher(t, &sent)
	if _, err := d.Handle(context.Background(), "shell.exec", nil); !errors.Is(err, ErrUnknownMethod) {
		t.Fatalf("expected ErrUnknownMethod, got %v", err)
	}
}
