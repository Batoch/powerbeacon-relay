package plugin

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
)

type fakePlugin struct {
	name    string
	actions []string
	calls   []string
}

func (f *fakePlugin) Info() Info { return Info{Name: f.name, Actions: f.actions} }

func (f *fakePlugin) Execute(_ context.Context, action string, _ json.RawMessage) (map[string]any, error) {
	f.calls = append(f.calls, action)
	return map[string]any{"done": action}, nil
}

func TestRegistryRejectsDuplicatesAndEmptyNames(t *testing.T) {
	r := NewRegistry()
	if err := r.Register(&fakePlugin{name: "wol"}); err != nil {
		t.Fatalf("first register: %v", err)
	}
	if err := r.Register(&fakePlugin{name: "wol"}); err == nil {
		t.Fatal("expected duplicate registration to fail")
	}
	if err := r.Register(&fakePlugin{name: ""}); err == nil {
		t.Fatal("expected empty name to fail")
	}
}

func TestRegistryListIsSorted(t *testing.T) {
	r := NewRegistry()
	for _, name := range []string{"wol", "idrac", "ipmi"} {
		if err := r.Register(&fakePlugin{name: name}); err != nil {
			t.Fatal(err)
		}
	}
	got := r.List()
	want := []string{"idrac", "ipmi", "wol"}
	for i, info := range got {
		if info.Name != want[i] {
			t.Fatalf("List()[%d] = %q, want %q", i, info.Name, want[i])
		}
	}
}

func TestRegistryExecuteChecksPluginAndAction(t *testing.T) {
	r := NewRegistry()
	p := &fakePlugin{name: "wol", actions: []string{ActionPowerOn}}
	if err := r.Register(p); err != nil {
		t.Fatal(err)
	}

	if _, err := r.Execute(context.Background(), "nope", ActionPowerOn, nil); !errors.Is(err, ErrUnknownPlugin) {
		t.Fatalf("unknown plugin: got %v", err)
	}
	if _, err := r.Execute(context.Background(), "wol", ActionPowerOff, nil); !errors.Is(err, ErrUnsupportedAction) {
		t.Fatalf("unsupported action: got %v", err)
	}
	result, err := r.Execute(context.Background(), "wol", ActionPowerOn, nil)
	if err != nil {
		t.Fatalf("execute: %v", err)
	}
	if result["done"] != ActionPowerOn || len(p.calls) != 1 {
		t.Fatalf("unexpected result %v / calls %v", result, p.calls)
	}
}
