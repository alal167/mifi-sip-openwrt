package gateway

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/kanoqwq/e5-sip-gateway/internal/e5"
	"github.com/kanoqwq/e5-sip-gateway/internal/sip"
)

type incomingRejection struct {
	id   string
	slot int
}

type scopedRejectCalls struct {
	*fakeCalls
	rejections []incomingRejection
	gate       chan struct{}
	err        error
}

func (backend *scopedRejectCalls) RejectIncoming(ctx context.Context, id string, slot int) error {
	backend.mu.Lock()
	backend.rejections = append(backend.rejections, incomingRejection{id, slot})
	backend.mu.Unlock()
	if backend.gate != nil {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-backend.gate:
		}
	}
	return backend.err
}

func declineResponse(invitation *sip.Message, status int) *sip.Message {
	decline := invitation.Response(status, "Declined")
	decline.Set("To", invitation.Get("To")+";tag=declining-client")
	return decline
}

func TestIncomingDeclineUsesScopedRejectionWithoutReoffering(t *testing.T) {
	for _, status := range []int{486, 603} {
		for _, failed := range []bool{false, true} {
			t.Run(fmt.Sprintf("status=%d/failed=%t", status, failed), func(t *testing.T) {
				gateway, calls, stream, _ := callServer(t)
				backend := &scopedRejectCalls{fakeCalls: calls, gate: make(chan struct{})}
				if failed {
					backend.err = errors.New("fixture_rejection_failed")
				}
				gateway.Calls = backend
				packets := incomingPackets(t, gateway)
				snapshot := ringingSnapshot()
				gateway.ObserveCalls(snapshot)
				invitation := incomingMessage(t, packets, "INVITE")
				gateway.mu.Lock()
				original := gateway.call
				gateway.mu.Unlock()
				decline := declineResponse(invitation.message, status)
				gateway.Handle(decline.Bytes(), invitation.endpoint, invitation.transport)
				ack := incomingMessage(t, packets, "ACK")
				if ack.message.Get("Via") != invitation.message.Get("Via") || ack.message.Get("Call-ID") != invitation.message.Get("Call-ID") {
					t.Fatal("decline was not ACKed as the original transaction")
				}
				until(t, func() bool { backend.mu.Lock(); defer backend.mu.Unlock(); return len(backend.rejections) == 1 })
				for repeat := 0; repeat < 3; repeat++ {
					gateway.ObserveCalls(snapshot)
				}
				registerIncomingClient(t, gateway, "127.0.0.1:29001", "udp")
				if gateway.CallStatus() != nil {
					t.Fatal("declined call was reoffered during rejection")
				}
				close(backend.gate)
				select {
				case <-original.cleaned:
				case <-time.After(2 * time.Second):
					t.Fatal("rejection cleanup timed out")
				}
				gateway.ObserveCalls(snapshot)
				gateway.Handle(decline.Bytes(), invitation.endpoint, invitation.transport)
				incomingMessage(t, packets, "ACK")
				backend.mu.Lock()
				if len(backend.rejections) != 1 || backend.rejections[0] != (incomingRejection{"71", 1}) || len(backend.actions) != 0 {
					t.Error("decline bypassed scoped rejection or repeated cellular actions")
				}
				backend.mu.Unlock()
				stream.mu.Lock()
				if stream.closed != 1 || stream.started != 0 {
					t.Error("decline did not close unstarted media exactly once")
				}
				stream.mu.Unlock()
				gateway.mu.Lock()
				if gateway.call != nil {
					t.Error("declined call suppression was lost")
				}
				gateway.mu.Unlock()
				select {
				case packet := <-packets:
					t.Fatal("unexpected invitation after decline", packet.message.Method)
				default:
				}
				next := ringingSnapshot()
				next.Calls[0].ID = "72"
				gateway.ObserveCalls(next)
				incomingMessage(t, packets, "INVITE")
				if gateway.CallStatus()["cell_id"] != "72" {
					t.Fatal("decline blocked a different incoming call")
				}
			})
		}
	}
}

func TestIncomingDeclineDoesNotTreatServiceFailureAsRejection(t *testing.T) {
	gateway, calls, _, _ := callServer(t)
	backend := &scopedRejectCalls{fakeCalls: calls}
	gateway.Calls = backend
	packets := incomingPackets(t, gateway)
	snapshot := ringingSnapshot()
	gateway.ObserveCalls(snapshot)
	invitation := incomingMessage(t, packets, "INVITE")
	gateway.mu.Lock()
	original := gateway.call
	gateway.mu.Unlock()
	gateway.Handle(declineResponse(invitation.message, 503).Bytes(), invitation.endpoint, invitation.transport)
	incomingMessage(t, packets, "ACK")
	select {
	case <-original.cleaned:
	case <-time.After(2 * time.Second):
		t.Fatal("failed invitation was not cleaned up")
	}
	if len(backend.rejections) != 0 {
		t.Fatal("service failure rejected the cellular call")
	}
	gateway.ObserveCalls(snapshot)
	incomingMessage(t, packets, "INVITE")
}

func TestIncomingDeclineLateOldResponseDoesNotRejectNewInvitation(t *testing.T) {
	gateway, calls, _, _ := callServer(t)
	backend := &scopedRejectCalls{fakeCalls: calls}
	gateway.Calls = backend
	packets := incomingPackets(t, gateway)
	gateway.ObserveCalls(ringingSnapshot())
	previous := incomingMessage(t, packets, "INVITE")
	registerIncomingClient(t, gateway, "127.0.0.1:29001", "udp")
	incomingMessage(t, packets, "CANCEL")
	current := incomingMessage(t, packets, "INVITE")
	gateway.Handle(declineResponse(previous.message, 603).Bytes(), previous.endpoint, previous.transport)
	incomingMessage(t, packets, "ACK")
	gateway.mu.Lock()
	if gateway.call == nil || gateway.call.id != current.message.Get("Call-ID") {
		t.Error("old cancelled transaction rejected the current call")
	}
	gateway.mu.Unlock()
	backend.mu.Lock()
	defer backend.mu.Unlock()
	if len(backend.rejections) != 0 || len(backend.actions) != 0 {
		t.Fatal("old transaction altered cellular call")
	}
}

func TestIncomingDeclineSuppressionOnlyClearsOnAuthoritativeEnd(t *testing.T) {
	gateway, calls, _, _ := callServer(t)
	gateway.Calls = &scopedRejectCalls{fakeCalls: calls}
	packets := incomingPackets(t, gateway)
	snapshot := ringingSnapshot()
	gateway.ObserveCalls(snapshot)
	invitation := incomingMessage(t, packets, "INVITE")
	gateway.Handle(declineResponse(invitation.message, 603).Bytes(), invitation.endpoint, invitation.transport)
	incomingMessage(t, packets, "ACK")
	gateway.ObserveCalls(e5.Snapshot{})
	gateway.ObserveCalls(snapshot)
	if gateway.CallStatus() != nil {
		t.Fatal("unavailable observer cleared rejection suppression")
	}
	gateway.ObserveCalls(e5.Snapshot{ObserverReady: true})
	gateway.ObserveCalls(snapshot)
	incomingMessage(t, packets, "INVITE")
}
