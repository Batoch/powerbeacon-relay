// Command powerbeacon-agent is the PowerBeacon relay.
//
// It runs on a machine inside the network whose devices it powers on, and only
// ever opens outbound connections: it enrolls once with a one-time token, then
// keeps a WebSocket open to the backend and executes the backend's requests
// with its plugins. No inbound port is needed.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	"github.com/Batoch/powerbeacon-relay/agent/internal/agent"
	"github.com/Batoch/powerbeacon-relay/agent/internal/client"
	"github.com/Batoch/powerbeacon-relay/agent/internal/network"
	"github.com/Batoch/powerbeacon-relay/agent/internal/plugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/plugins/redfishplugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/plugins/wolplugin"
	"github.com/Batoch/powerbeacon-relay/agent/internal/state"
)

// Version is the agent version (overridden at build time with -ldflags -X).
var Version = "2.0.0"

// exitNotEnrolled tells the service manager not to restart the agent in a loop:
// it needs a (new) enrollment token before it can work again.
const exitNotEnrolled = 2

var (
	backendURL  = flag.String("backend", getEnv("BACKEND_URL", ""), "Backend URL, e.g. https://powerbeacon.example.com")
	enrollToken = flag.String("enroll-token", getEnv("AGENT_ENROLLMENT_TOKEN", ""), "One-time enrollment token (only needed to enroll or re-enroll)")
	stateFile   = flag.String("state-file", getEnv("AGENT_STATE_FILE", state.DefaultPath()), "File holding the agent credentials")
	enrollOnly  = flag.Bool("enroll-only", false, "Enroll with -enroll-token, save the credentials and exit (used by installers)")
	showVersion = flag.Bool("version", false, "Print version and exit")

	// Accepted so existing service definitions keep parsing; the agent no longer listens.
	_ = flag.String("port", "", "Deprecated: ignored, the agent no longer listens on a port")
	_ = flag.String("bind", "", "Deprecated: ignored")
	_ = flag.String("advertise-ip", "", "Deprecated: ignored")
)

func main() {
	flag.Parse()
	if *showVersion {
		fmt.Printf("PowerBeacon Agent v%s\n", Version)
		return
	}
	log.Printf("PowerBeacon Agent v%s starting...", Version)

	if *backendURL == "" {
		log.Fatal("The backend URL is required (-backend or BACKEND_URL)")
	}
	backend, err := client.NormalizeBackendURL(*backendURL)
	if err != nil {
		log.Fatal(err)
	}

	plugins := plugin.NewRegistry()
	mustRegister(plugins, wolplugin.New())
	mustRegister(plugins, redfishplugin.New())
	for _, info := range plugins.List() {
		log.Printf("Plugin %s v%s: %v", info.Name, info.Version, info.Actions)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	creds, err := loadOrEnroll(ctx, backend)
	if err != nil {
		if ctx.Err() != nil {
			return
		}
		log.Printf("Cannot start: %v", err)
		os.Exit(exitNotEnrolled)
	}
	if *enrollOnly {
		log.Printf("Agent %s is enrolled", creds.AgentID)
		return
	}

	dispatcher := agent.NewDispatcher(plugins)
	err = client.Run(ctx, client.Config{
		BackendURL: backend,
		Token:      creds.Token,
		Hello: func() client.Hello {
			return client.Hello{
				Hostname:   hostname(),
				OS:         runtime.GOOS,
				Version:    Version,
				Plugins:    plugins.List(),
				Interfaces: interfaces(),
			}
		},
		Handler: dispatcher.Handle,
	})
	if errors.Is(err, client.ErrUnauthorized) {
		log.Printf("The backend rejected this agent's credentials (agent deleted or re-enrolled). " +
			"Create an enrollment token in the web UI and restart the agent with -enroll-token.")
		os.Exit(exitNotEnrolled)
	}
	log.Println("PowerBeacon Agent stopped")
}

// loadOrEnroll returns the stored credentials, enrolling first when a new
// enrollment token is configured (fresh install or re-enrollment).
func loadOrEnroll(ctx context.Context, backend string) (state.State, error) {
	saved, err := state.Load(*stateFile)
	if err != nil && !errors.Is(err, state.ErrNotFound) {
		return saved, err
	}
	haveState := err == nil

	if *enrollOnly && *enrollToken == "" {
		return saved, errors.New("-enroll-only needs -enroll-token")
	}
	tokenIsNew := *enrollToken != "" &&
		(!haveState || saved.EnrollmentTokenSHA256 != state.HashEnrollmentToken(*enrollToken))
	if !tokenIsNew {
		if !haveState {
			return saved, fmt.Errorf("agent is not enrolled: create an enrollment token in the web UI and pass it with -enroll-token")
		}
		if saved.BackendURL != "" && saved.BackendURL != backend {
			log.Printf("Warning: credentials in %s were issued by %s, not %s", *stateFile, saved.BackendURL, backend)
		}
		log.Printf("Using credentials of agent %s from %s", saved.AgentID, *stateFile)
		return saved, nil
	}

	creds, err := enrollWithRetry(ctx, backend)
	if err != nil {
		if haveState && !*enrollOnly && errors.Is(err, client.ErrUnauthorized) {
			log.Printf("Enrollment token rejected (%v); keeping the existing credentials", err)
			return saved, nil
		}
		return saved, err
	}
	enrolled := state.State{
		AgentID:               creds.AgentID,
		Token:                 creds.Token,
		BackendURL:            backend,
		EnrollmentTokenSHA256: state.HashEnrollmentToken(*enrollToken),
	}
	if err := state.Save(*stateFile, enrolled); err != nil {
		return enrolled, fmt.Errorf("enrolled as agent %s but could not save credentials: %w", creds.AgentID, err)
	}
	log.Printf("Enrolled as agent %s; credentials saved to %s", creds.AgentID, *stateFile)
	return enrolled, nil
}

func enrollWithRetry(ctx context.Context, backend string) (client.Credentials, error) {
	req := client.EnrollRequest{
		EnrollmentToken: *enrollToken,
		Hostname:        hostname(),
		OS:              runtime.GOOS,
		Version:         Version,
	}
	backoff := 2 * time.Second
	for attempt := 1; ; attempt++ {
		creds, err := client.Enroll(ctx, nil, backend, req)
		if err == nil || errors.Is(err, client.ErrUnauthorized) {
			return creds, err
		}
		// An installer wants a quick, clear failure rather than endless retries.
		if *enrollOnly && attempt >= 3 {
			return creds, err
		}
		log.Printf("Enrollment failed: %v. Retrying in %v", err, backoff)
		select {
		case <-ctx.Done():
			return creds, ctx.Err()
		case <-time.After(backoff):
		}
		backoff = min(backoff*2, time.Minute)
	}
}

func mustRegister(r *plugin.Registry, p plugin.Plugin) {
	if err := r.Register(p); err != nil {
		log.Fatalf("register plugin: %v", err)
	}
}

func hostname() string {
	name, err := network.GetHostname()
	if err != nil || name == "" {
		return "unknown"
	}
	return name
}

func interfaces() []network.InterfaceInfo {
	list, err := network.GetNetworkInterfaces()
	if err != nil {
		log.Printf("Warning: could not list network interfaces: %v", err)
		return nil
	}
	return list
}

func getEnv(key, defaultValue string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return defaultValue
}
