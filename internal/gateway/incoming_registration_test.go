package gateway

import (
	"context"
	"fmt"
	"net"
	"strings"
	"testing"
	"time"

	"github.com/kanoqwq/e5-sip-gateway/internal/e5"
	"github.com/kanoqwq/e5-sip-gateway/internal/media"
	"github.com/kanoqwq/e5-sip-gateway/internal/sip"
)

type incomingPacket struct {
	message             *sip.Message
	endpoint, transport string
}

func incomingPackets(t *testing.T, gateway *Server) chan incomingPacket {
	t.Helper()
	packets := make(chan incomingPacket, 128)
	gateway.Send = func(raw []byte, endpoint, transport string) {
		message, err := sip.ParseMessage(raw)
		if err == nil {
			packets <- incomingPacket{message, endpoint, transport}
		}
	}
	return packets
}

func incomingMessage(t *testing.T, packets chan incomingPacket, method string) incomingPacket {
	t.Helper()
	select {
	case packet := <-packets:
		if packet.message.Method != method {
			t.Fatalf("wanted %s, got %s", method, packet.message.Method)
		}
		return packet
	case <-time.After(2 * time.Second):
		t.Fatalf("missing %s", method)
		return incomingPacket{}
	}
}

func registerIncomingClient(t *testing.T, gateway *Server, endpoint, transport string) *sip.Message {
	t.Helper()
	registration := parsed(t, request("REGISTER", 1, ""))
	registration.Set("Call-ID", "register-"+randomID())
	registration.Set("Via", fmt.Sprintf("SIP/2.0/%s %s;branch=z9hG4bK-%s;rport", strings.ToUpper(transport), endpoint, randomID()))
	registration.Set("Contact", "<sip:phone@"+endpoint+";transport="+transport+">")
	challenge := parsed(t, gateway.Handle(registration.Bytes(), endpoint, transport))
	if challenge.Status != 401 {
		t.Fatal("expected challenge", challenge.Status)
	}
	nonce := sip.DigestFields(challenge.Get("WWW-Authenticate"))["nonce"]
	registration.Set("Authorization", strings.TrimSpace(strings.TrimPrefix(authorization(nonce, "phone", "e5.local", registration.RequestURI, "00000001"), "Authorization:")))
	if response := parsed(t, gateway.Handle(registration.Bytes(), endpoint, transport)); response.Status != 200 {
		t.Fatal("registration failed", response.Status)
	}
	return registration
}

func ringingSnapshot() e5.Snapshot {
	slot := 1
	return e5.Snapshot{ObserverReady: true, Calls: []e5.Call{{ID: "71", Direction: "incoming", State: "ringing-in", Card: &slot, Number: "12345"}}}
}

func incomingAnswer(invitation *sip.Message) *sip.Message {
	answer := invitation.Response(200, "OK")
	answer.Set("To", invitation.Get("To")+";tag=client")
	answer.Set("Contact", "<"+invitation.RequestURI+">")
	answer.Set("Content-Type", "application/sdp")
	answer.Body = media.SDP("127.0.0.1", 29002, 101)
	return answer
}

func TestIncomingRegistrationReinvitesChangedEndpoint(t *testing.T) {
	for _, transport := range []string{"udp", "tcp"} {
		for _, provisional := range []bool{false, true} {
			t.Run(fmt.Sprintf("%s/ringing=%t", transport, provisional), func(t *testing.T) {
				gateway, calls, stream, _ := callServer(t)
				packets := incomingPackets(t, gateway)
				gateway.ObserveCalls(ringingSnapshot())
				previous := incomingMessage(t, packets, "INVITE")
				if provisional {
					ringing := previous.message.Response(180, "Ringing")
					ringing.Set("To", previous.message.Get("To")+";tag=old-client")
					gateway.Handle(ringing.Bytes(), previous.endpoint, previous.transport)
				}
				endpoint := "127.0.0.1:29001"
				registration := registerIncomingClient(t, gateway, endpoint, transport)
				cancellation := incomingMessage(t, packets, "CANCEL")
				current := incomingMessage(t, packets, "INVITE")
				if cancellation.endpoint != previous.endpoint || cancellation.message.Get("Call-ID") != previous.message.Get("Call-ID") || cancellation.message.Get("Via") != previous.message.Get("Via") {
					t.Fatal("old transaction was not cancelled at its original endpoint")
				}
				if current.endpoint != endpoint || current.transport != transport || current.message.RequestURI != "sip:phone@"+endpoint+";transport="+transport {
					t.Fatal("new invitation did not follow registration")
				}
				if current.message.Get("Call-ID") == previous.message.Get("Call-ID") || sip.Tag(current.message.Get("From")) == sip.Tag(previous.message.Get("From")) || current.message.Get("Via") == previous.message.Get("Via") || string(current.message.Body) != string(previous.message.Body) {
					t.Fatal("new transaction identity or preserved media offer is wrong")
				}
				gateway.mu.Lock()
				invitation := gateway.call.invite
				gateway.mu.Unlock()
				registerIncomingClient(t, gateway, endpoint, transport)
				gateway.Handle(registration.Bytes(), endpoint, transport)
				gateway.mu.Lock()
				unchanged := gateway.call.invite == invitation && len(gateway.ended) == 1
				gateway.mu.Unlock()
				if !unchanged {
					t.Fatal("unchanged registration restarted the invitation")
				}
				if transport == "udp" {
					retry := incomingMessage(t, packets, "INVITE")
					if retry.endpoint != current.endpoint || retry.message.Get("Call-ID") != current.message.Get("Call-ID") {
						t.Fatal("old invitation continued retransmitting")
					}
				}
				gateway.Handle(incomingAnswer(previous.message).Bytes(), previous.endpoint, previous.transport)
				ack := incomingMessage(t, packets, "ACK")
				bye := incomingMessage(t, packets, "BYE")
				if ack.endpoint != previous.endpoint || bye.endpoint != previous.endpoint || bye.message.Get("Call-ID") != previous.message.Get("Call-ID") {
					t.Fatal("late old answer was not isolated")
				}
				calls.mu.Lock()
				if len(calls.actions) != 0 {
					t.Error("old answer altered the cellular call")
				}
				calls.mu.Unlock()
				stream.mu.Lock()
				if stream.closed != 0 {
					t.Error("registration closed the media stream")
				}
				stream.mu.Unlock()
				gateway.Handle(incomingAnswer(current.message).Bytes(), endpoint, transport)
				incomingMessage(t, packets, "ACK")
				until(t, func() bool { calls.mu.Lock(); defer calls.mu.Unlock(); return len(calls.actions) == 1 })
				until(t, func() bool { gateway.mu.Lock(); defer gateway.mu.Unlock(); return !gateway.call.starting })
				active := ringingSnapshot()
				active.Calls[0].State = "active"
				active.AudioActive = true
				gateway.ObserveCalls(active)
				until(t, func() bool { stream.mu.Lock(); defer stream.mu.Unlock(); return stream.started == 1 })
				registerIncomingClient(t, gateway, "127.0.0.1:29003", "udp")
				gateway.mu.Lock()
				preserved := gateway.call.endpoint == endpoint && gateway.call.invite == invitation
				gateway.mu.Unlock()
				if !preserved {
					t.Fatal("registration redirected an answered call")
				}
				gateway.ObserveCalls(e5.Snapshot{ObserverReady: true})
				incomingMessage(t, packets, "BYE")
			})
		}
	}
}

func TestIncomingRegistrationOffersPreviouslyUnregisteredCall(t *testing.T) {
	for _, expired := range []bool{false, true} {
		t.Run(fmt.Sprintf("expired=%t", expired), func(t *testing.T) {
			gateway, _, _, _ := callServer(t)
			packets := incomingPackets(t, gateway)
			gateway.mu.Lock()
			if expired {
				registration := gateway.bindings["phone"]
				registration.Expires = time.Now().Add(-time.Second)
				gateway.bindings["phone"] = registration
			} else {
				delete(gateway.bindings, "phone")
			}
			gateway.mu.Unlock()
			gateway.ObserveCalls(ringingSnapshot())
			if gateway.CallStatus() != nil {
				t.Fatal("unregistered client was offered a call")
			}
			registerIncomingClient(t, gateway, "127.0.0.1:29001", "udp")
			invitation := incomingMessage(t, packets, "INVITE")
			if invitation.endpoint != "127.0.0.1:29001" || gateway.CallStatus()["cell_id"] != "71" {
				t.Fatal("registration did not offer the pending cellular call")
			}
		})
	}
}

type gatedIncomingMedia struct {
	started, release chan struct{}
	stream           *fakeStream
}

func (provider gatedIncomingMedia) Ready() error { return nil }
func (provider gatedIncomingMedia) Reserve(ctx context.Context, slot int, peer net.IP) (media.Stream, error) {
	close(provider.started)
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-provider.release:
		return provider.stream, nil
	}
}

func TestIncomingRegistrationDuringMediaReservation(t *testing.T) {
	gateway, _, stream, _ := callServer(t)
	packets := incomingPackets(t, gateway)
	provider := gatedIncomingMedia{make(chan struct{}), make(chan struct{}), stream}
	gateway.Media = provider
	gateway.ObserveCalls(ringingSnapshot())
	select {
	case <-provider.started:
	case <-time.After(2 * time.Second):
		t.Fatal("media reservation did not start")
	}
	registerIncomingClient(t, gateway, "127.0.0.1:29001", "udp")
	close(provider.release)
	invitation := incomingMessage(t, packets, "INVITE")
	if invitation.endpoint != "127.0.0.1:29001" || invitation.message.RequestURI != "sip:phone@127.0.0.1:29001;transport=udp" {
		t.Fatal("initial invitation used stale registration during media reservation")
	}
}

func TestIncomingRegistrationDoesNotReviveEndedCall(t *testing.T) {
	gateway, _, _, _ := callServer(t)
	packets := incomingPackets(t, gateway)
	gateway.ObserveCalls(ringingSnapshot())
	incomingMessage(t, packets, "INVITE")
	gateway.ObserveCalls(e5.Snapshot{ObserverReady: true})
	incomingMessage(t, packets, "CANCEL")
	registerIncomingClient(t, gateway, "127.0.0.1:29001", "udp")
	if gateway.CallStatus() != nil {
		t.Fatal("registration revived an ended cellular call")
	}
}
