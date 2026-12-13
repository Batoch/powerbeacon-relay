package wolplugin

import (
	"context"
	"encoding/json"
	"errors"
	"testing"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
)

func TestParseConfigAppliesDefaults(t *testing.T) {
	cfg, err := ParseConfig(json.RawMessage(`{"mac":"aa:bb:cc:dd:ee:ff"}`))
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Broadcast != "255.255.255.255" || cfg.Port != 9 {
		t.Fatalf("defaults not applied: %+v", cfg)
	}
}

func TestParseConfigRejectsBadInput(t *testing.T) {
	for name, raw := range map[string]string{
		"empty":         ``,
		"not json":      `nope`,
		"missing mac":   `{"broadcast":"10.0.0.255"}`,
		"bad mac":       `{"mac":"zz:bb:cc:dd:ee:ff"}`,
		"bad broadcast": `{"mac":"aa:bb:cc:dd:ee:ff","broadcast":"not-an-ip"}`,
		"bad port":      `{"mac":"aa:bb:cc:dd:ee:ff","port":70000}`,
	} {
		if _, err := ParseConfig(json.RawMessage(raw)); !errors.Is(err, plugin.ErrInvalidConfig) {
			t.Errorf("%s: expected ErrInvalidConfig, got %v", name, err)
		}
	}
}

func TestExecuteSendsPacket(t *testing.T) {
	var gotMAC, gotBroadcast string
	var gotPort int
	p := NewWithSender(func(mac, broadcast string, port int) error {
		gotMAC, gotBroadcast, gotPort = mac, broadcast, port
		return nil
	})

	result, err := p.Execute(context.Background(), plugin.ActionPowerOn,
		json.RawMessage(`{"mac":"AA:BB:CC:DD:EE:FF","broadcast":"192.168.1.255","port":7}`))
	if err != nil {
		t.Fatal(err)
	}
	if gotMAC != "AA:BB:CC:DD:EE:FF" || gotBroadcast != "192.168.1.255" || gotPort != 7 {
		t.Fatalf("sender got %s %s %d", gotMAC, gotBroadcast, gotPort)
	}
	if result["sent"] != true {
		t.Fatalf("unexpected result %v", result)
	}
}

func TestExecuteRejectsOtherActions(t *testing.T) {
	p := NewWithSender(func(string, string, int) error { return nil })
	if _, err := p.Execute(context.Background(), plugin.ActionPowerOff, json.RawMessage(`{"mac":"aa:bb:cc:dd:ee:ff"}`)); !errors.Is(err, plugin.ErrUnsupportedAction) {
		t.Fatalf("expected ErrUnsupportedAction, got %v", err)
	}
}

func TestSchemaIsValidJSON(t *testing.T) {
	var schema map[string]any
	if err := json.Unmarshal(New().Info().ConfigSchema, &schema); err != nil {
		t.Fatalf("schema: %v", err)
	}
}
