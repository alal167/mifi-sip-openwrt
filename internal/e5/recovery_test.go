package e5

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"testing/synctest"
	"time"
)

func TestRedialWhileOwnedOutgoingStateIsUnknown(t *testing.T) {
	for _, scenario := range []string{"released", "terminated", "timeout", "cancel", "active", "incoming", "other-slot", "same-timestamp", "unavailable", "owner-changed", "journal-replaced", "startup"} {
		t.Run(scenario, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithCancel(context.Background())
				defer cancel()
				owner := "fixture"
				journal := &CallJournal{Path: filepath.Join(t.TempDir(), "owned.json"), Identity: func(context.Context) (string, error) { return owner, nil }}
				if err := journal.Claim(ctx, "42", "12345", 1); err != nil {
					t.Fatal(err)
				}
				var commands []string
				backend := Backend{Journal: journal, StatusPath: fixture(t), Run: func(_ context.Context, args ...string) ([]byte, error) {
					commands = append(commands, args[len(args)-1])
					return []byte("/org/freedesktop/ModemManager1/Call/43"), nil
				}}
				slot := 1
				call := Call{ID: "42", Number: "12345", Direction: "outgoing", State: "unknown", Card: &slot}
				initial := float64(time.Now().Unix())
				publish := func(snapshot Snapshot) {
					raw, err := json.Marshal(snapshot)
					if err != nil || os.WriteFile(backend.StatusPath, raw, 0600) != nil {
						t.Fatal("fixture write failed")
					}
				}
				publish(Snapshot{ObserverReady: true, Available: true, Updated: initial, Calls: []Call{call}})
				if scenario == "startup" {
					if backend.Recover(ctx) == nil || len(commands) != 0 {
						t.Fatal("startup acted on an unknown call")
					}
					return
				}
				result := make(chan error, 1)
				go func() {
					_, err := backend.Dial(ctx, "54321", 0)
					result <- err
				}()
				synctest.Wait()
				if len(commands) != 0 || len(result) != 0 {
					t.Fatal("did not wait for release")
				}
				next := Snapshot{ObserverReady: true, Available: true, Updated: initial + 0.1}
				switch scenario {
				case "cancel":
					cancel()
				case "timeout":
					next.Calls = []Call{call}
				case "terminated", "active":
					call.State = scenario
					next.Calls = []Call{call}
				case "incoming":
					next.Calls = []Call{{ID: "44", Direction: "incoming", State: "ringing-in"}}
				case "other-slot":
					slot = 0
					next.Calls = []Call{call}
				case "same-timestamp":
					next.Updated = initial
				case "unavailable":
					next.Available = false
				case "owner-changed":
					owner = "replacement"
				case "journal-replaced":
					if err := journal.Claim(ctx, "42", "55555", 0); err != nil {
						t.Fatal(err)
					}
				}
				publish(next)
				err := <-result
				if scenario == "released" || scenario == "terminated" {
					if err != nil || len(commands) != 2 || commands[0] != "--voice-create-call=number=54321,sim-slot=1" || commands[1] != "--start" {
						t.Fatal(err, commands)
					}
				} else if _, statErr := os.Stat(journal.Path); err == nil || len(commands) != 0 || statErr != nil {
					t.Fatal("unexpected modem command or lost journal", err, commands, statErr)
				}
			})
		})
	}
}

func TestCallRecoveryChecksOwnerSIMNumberAndExactID(t *testing.T) {
	for _, test := range []struct {
		name       string
		owner      string
		sim        int
		number     string
		wantAction bool
		wantError  bool
	}{
		{"owned", "boot|bus|mm", 1, "12345", true, false}, {"modem-restarted", "other", 1, "12345", false, false}, {"wrong-sim", "boot|bus|mm", 0, "12345", false, true}, {"reused-id", "boot|bus|mm", 1, "54321", false, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			dir := t.TempDir()
			j := &CallJournal{Path: filepath.Join(dir, "owned.json"), Identity: func(context.Context) (string, error) { return "boot|bus|mm", nil }}
			if err := j.Claim(context.Background(), "42", "12345", 1); err != nil {
				t.Fatal(err)
			}
			j.Identity = func(context.Context) (string, error) { return test.owner, nil }
			path := filepath.Join(dir, "status.json")
			data, _ := json.Marshal(Snapshot{ObserverReady: true, Updated: float64(time.Now().UnixNano()) / 1e9, Calls: []Call{{ID: "42", Card: &test.sim, Number: test.number, State: "active"}}})
			os.WriteFile(path, data, 0600)
			acted := false
			b := Backend{StatusPath: path, Journal: j, Run: func(_ context.Context, args ...string) ([]byte, error) {
				acted = true
				if len(args) != 4 || args[2] != "42" || args[3] != "--hangup" {
					t.Fatal(args)
				}
				return nil, nil
			}}
			err := b.Recover(context.Background())
			if (err != nil) != test.wantError || acted != test.wantAction {
				t.Fatal(acted, err)
			}
		})
	}
}
func TestClaimMustPersistBeforeModemStart(t *testing.T) {
	ctx := context.Background()
	j := &CallJournal{Path: filepath.Join(t.TempDir(), "owned.json"), Identity: func(context.Context) (string, error) { return "owner", nil }}
	count := 0
	b := Backend{StatusPath: fixture(t), Journal: j, Run: func(_ context.Context, args ...string) ([]byte, error) {
		count++
		if count == 1 {
			return []byte("/org/freedesktop/ModemManager1/Call/7"), nil
		}
		if _, err := os.Stat(j.Path); err != nil {
			t.Fatal("modem started before journal was saved")
		}
		return nil, nil
	}}
	if id, err := b.Dial(ctx, "12345", 0); err != nil || id != "7" {
		t.Fatal(id, err)
	}
}
