package redfishplugin

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
)

// fakeBMC is a minimal Redfish service with one or more systems.
type fakeBMC struct {
	t          *testing.T
	mu         sync.Mutex
	systems    map[string]string // id -> PowerState
	allowed    []string          // ResetType allowable values on the system
	actionInfo []string          // when set, allowable values come from an ActionInfo resource
	resets     []string          // ResetType values received
	redirect   bool              // answer the system GET with a redirect
}

func newFakeBMC(t *testing.T, systems map[string]string) (*fakeBMC, *httptest.Server) {
	b := &fakeBMC{t: t, systems: systems, allowed: []string{"On", "ForceOff", "GracefulShutdown", "GracefulRestart", "ForceRestart"}}
	srv := httptest.NewTLSServer(b)
	t.Cleanup(srv.Close)
	return b, srv
}

func (b *fakeBMC) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if user, pass, ok := r.BasicAuth(); !ok || user != "root" || pass != "calvin" {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	path := strings.TrimSuffix(r.URL.Path, "/")

	if path == systemsPath && r.Method == http.MethodGet {
		members := []map[string]string{}
		for id := range b.systems {
			members = append(members, map[string]string{"@odata.id": systemsPath + "/" + id})
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"Members": members})
		return
	}

	for id, state := range b.systems {
		sysPath := systemsPath + "/" + id
		switch {
		case path == sysPath && r.Method == http.MethodGet:
			if b.redirect {
				http.Redirect(w, r, "https://elsewhere.example/redfish/v1/Systems/"+id, http.StatusFound)
				return
			}
			reset := map[string]any{"target": sysPath + "/Actions/ComputerSystem.Reset"}
			if b.actionInfo != nil {
				reset["@Redfish.ActionInfo"] = sysPath + "/ResetActionInfo"
			} else {
				reset["ResetType@Redfish.AllowableValues"] = b.allowed
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"@odata.id":    sysPath,
				"Id":           id,
				"PowerState":   state,
				"Manufacturer": "Dell Inc.",
				"Model":        "PowerEdge R640",
				"Status":       map[string]string{"Health": "OK"},
				"Actions":      map[string]any{"#ComputerSystem.Reset": reset},
			})
			return
		case path == sysPath+"/ResetActionInfo" && r.Method == http.MethodGet:
			_ = json.NewEncoder(w).Encode(map[string]any{
				"Parameters": []map[string]any{{"Name": "ResetType", "AllowableValues": b.actionInfo}},
			})
			return
		case path == sysPath+"/Actions/ComputerSystem.Reset" && r.Method == http.MethodPost:
			var body struct{ ResetType string }
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			if body.ResetType == "On" && state == stateOn {
				w.WriteHeader(http.StatusConflict)
				_, _ = fmt.Fprint(w, `{"error":{"code":"Base.1.8.GeneralError","message":"A general error has occurred.","@Message.ExtendedInfo":[{"Message":"Server is already powered ON."}]}}`)
				return
			}
			b.resets = append(b.resets, body.ResetType)
			w.WriteHeader(http.StatusNoContent)
			return
		}
	}
	w.WriteHeader(http.StatusNotFound)
}

func testPlugin(srv *httptest.Server) *Plugin {
	return &Plugin{newTransport: func(Config) http.RoundTripper { return srv.Client().Transport }}
}

func config(srv *httptest.Server, extra string) json.RawMessage {
	return json.RawMessage(fmt.Sprintf(`{"host":%q,"username":"root","password":"calvin"%s}`, srv.URL, extra))
}

func TestPowerOnSendsResetOn(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"System.Embedded.1": stateOff})
	res, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOn, config(srv, ""))
	if err != nil {
		t.Fatal(err)
	}
	if len(bmc.resets) != 1 || bmc.resets[0] != "On" {
		t.Fatalf("resets = %v", bmc.resets)
	}
	if res["changed"] != true || res["system_id"] != "System.Embedded.1" || res["power_state_before"] != stateOff {
		t.Fatalf("result = %v", res)
	}
}

func TestPowerOnIsNoOpWhenAlreadyOn(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"System.Embedded.1": stateOn})
	res, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOn, config(srv, ""))
	if err != nil {
		t.Fatal(err)
	}
	if len(bmc.resets) != 0 || res["changed"] != false {
		t.Fatalf("resets = %v, result = %v", bmc.resets, res)
	}
}

func TestActionsMapToResetTypes(t *testing.T) {
	for action, want := range map[string]string{
		plugin.ActionPowerOff:      "GracefulShutdown",
		plugin.ActionPowerOffForce: "ForceOff",
		plugin.ActionReboot:        "GracefulRestart",
		plugin.ActionRebootForce:   "ForceRestart",
	} {
		bmc, srv := newFakeBMC(t, map[string]string{"1": stateOn})
		if _, err := testPlugin(srv).Execute(context.Background(), action, config(srv, "")); err != nil {
			t.Fatalf("%s: %v", action, err)
		}
		if len(bmc.resets) != 1 || bmc.resets[0] != want {
			t.Fatalf("%s: resets = %v, want %s", action, bmc.resets, want)
		}
	}
}

func TestRebootRefusesWhenOff(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"1": stateOff})
	if _, err := testPlugin(srv).Execute(context.Background(), plugin.ActionReboot, config(srv, "")); err == nil {
		t.Fatal("expected an error")
	}
	if len(bmc.resets) != 0 {
		t.Fatalf("resets = %v", bmc.resets)
	}
}

func TestStatus(t *testing.T) {
	_, srv := newFakeBMC(t, map[string]string{"System.Embedded.1": stateOn})
	res, err := testPlugin(srv).Execute(context.Background(), plugin.ActionStatus, config(srv, ""))
	if err != nil {
		t.Fatal(err)
	}
	if res["power_state"] != stateOn || res["model"] != "PowerEdge R640" || res["health"] != "OK" {
		t.Fatalf("result = %v", res)
	}
}

func TestUnsupportedResetTypeIsRejectedBeforePosting(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	bmc.allowed = []string{"On", "ForceOff", "ForceRestart"} // older iDRAC: no GracefulRestart
	_, err := testPlugin(srv).Execute(context.Background(), plugin.ActionReboot, config(srv, ""))
	if !errors.Is(err, plugin.ErrUnsupportedAction) || !strings.Contains(err.Error(), "ForceRestart") {
		t.Fatalf("err = %v", err)
	}
	if len(bmc.resets) != 0 {
		t.Fatalf("resets = %v", bmc.resets)
	}
}

func TestAllowableValuesFromActionInfo(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	bmc.actionInfo = []string{"On", "ForceOff"}
	if _, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOff, config(srv, "")); !errors.Is(err, plugin.ErrUnsupportedAction) {
		t.Fatalf("expected ErrUnsupportedAction, got %v", err)
	}
	if _, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOffForce, config(srv, "")); err != nil {
		t.Fatal(err)
	}
	if len(bmc.resets) != 1 || bmc.resets[0] != "ForceOff" {
		t.Fatalf("resets = %v", bmc.resets)
	}
}

func TestSeveralSystemsNeedSystemID(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"A": stateOff, "B": stateOff})
	_, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOn, config(srv, ""))
	if !errors.Is(err, plugin.ErrInvalidConfig) {
		t.Fatalf("expected ErrInvalidConfig, got %v", err)
	}
	if _, err := testPlugin(srv).Execute(context.Background(), plugin.ActionPowerOn, config(srv, `,"system_id":"B"`)); err != nil {
		t.Fatal(err)
	}
	if len(bmc.resets) != 1 {
		t.Fatalf("resets = %v", bmc.resets)
	}
}

func TestBadCredentials(t *testing.T) {
	_, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	raw := json.RawMessage(fmt.Sprintf(`{"host":%q,"username":"root","password":"wrong-secret"}`, srv.URL))
	_, err := testPlugin(srv).Execute(context.Background(), plugin.ActionStatus, raw)
	if err == nil || !strings.Contains(err.Error(), "rejected the credentials") {
		t.Fatalf("err = %v", err)
	}
	if strings.Contains(err.Error(), "wrong-secret") {
		t.Fatal("the error leaks the password")
	}
}

func TestBMCErrorMessageIsReported(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	bmc.allowed = nil
	// Bypass the power-state shortcut to reach the BMC's own error.
	c := &bmcClient{base: mustBase(t, srv.URL), cfg: Config{Username: "root", Password: "calvin"}, http: srv.Client()}
	sys, err := c.system(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	err = c.reset(context.Background(), sys, "On")
	if err == nil || !strings.Contains(err.Error(), "already powered ON") {
		t.Fatalf("err = %v", err)
	}
}

func TestRedirectsAreNotFollowed(t *testing.T) {
	bmc, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	bmc.redirect = true
	_, err := testPlugin(srv).Execute(context.Background(), plugin.ActionStatus, config(srv, ""))
	if err == nil || !strings.Contains(err.Error(), "HTTP 302") {
		t.Fatalf("err = %v", err)
	}
}

func TestUntrustedCertificateIsRejectedByDefault(t *testing.T) {
	_, srv := newFakeBMC(t, map[string]string{"1": stateOn})
	if _, err := New().Execute(context.Background(), plugin.ActionStatus, config(srv, "")); err == nil {
		t.Fatal("expected a certificate error")
	}
	if _, err := New().Execute(context.Background(), plugin.ActionStatus, config(srv, `,"tls_skip_verify":true`)); err != nil {
		t.Fatal(err)
	}
}

func TestSlowBMCIsBoundedByTheActionTimeout(t *testing.T) {
	release := make(chan struct{})
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	t.Cleanup(srv.Close)
	t.Cleanup(func() { close(release) })

	previous := actionTimeout
	actionTimeout = 200 * time.Millisecond
	t.Cleanup(func() { actionTimeout = previous })

	start := time.Now()
	_, err := testPlugin(srv).Execute(context.Background(), plugin.ActionStatus, config(srv, ""))
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("err = %v, want a deadline error", err)
	}
	if elapsed := time.Since(start); elapsed > 5*time.Second {
		t.Fatalf("took %s, want about %s", elapsed, actionTimeout)
	}
}

func TestParseConfig(t *testing.T) {
	for host, want := range map[string]string{
		"10.0.0.5":                "https://10.0.0.5",
		"idrac.lan:8443":          "https://idrac.lan:8443",
		"https://idrac.lan/":      "https://idrac.lan",
		"http://bmc-emulator:800": "http://bmc-emulator:800",
		"[fd00::5]:443":           "https://[fd00::5]:443",
	} {
		_, base, err := ParseConfig(json.RawMessage(fmt.Sprintf(`{"host":%q,"username":"u","password":"p"}`, host)))
		if err != nil {
			t.Fatalf("%s: %v", host, err)
		}
		if base.String() != want {
			t.Errorf("%s: got %s, want %s", host, base, want)
		}
	}

	for name, raw := range map[string]string{
		"empty":         ``,
		"not json":      `nope`,
		"no host":       `{"username":"u","password":"p"}`,
		"no password":   `{"host":"bmc","username":"u"}`,
		"path":          `{"host":"https://bmc/redfish","username":"u","password":"p"}`,
		"userinfo":      `{"host":"https://a:b@bmc","username":"u","password":"p"}`,
		"scheme":        `{"host":"ftp://bmc","username":"u","password":"p"}`,
		"unknown field": `{"host":"bmc","username":"u","password":"p","extra":1}`,
		"bad system id": `{"host":"bmc","username":"u","password":"p","system_id":"../Managers"}`,
	} {
		if _, _, err := ParseConfig(json.RawMessage(raw)); !errors.Is(err, plugin.ErrInvalidConfig) {
			t.Errorf("%s: expected ErrInvalidConfig, got %v", name, err)
		}
	}
}

func TestUnknownActionIsRejected(t *testing.T) {
	if _, err := New().Execute(context.Background(), "explode", nil); !errors.Is(err, plugin.ErrUnsupportedAction) {
		t.Fatalf("err = %v", err)
	}
}

func TestSchemaIsValidJSON(t *testing.T) {
	var schema map[string]any
	if err := json.Unmarshal(New().Info().ConfigSchema, &schema); err != nil {
		t.Fatalf("schema: %v", err)
	}
}

func mustBase(t *testing.T, raw string) *url.URL {
	t.Helper()
	u, err := baseURL(raw)
	if err != nil {
		t.Fatal(err)
	}
	return u
}
