import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { useWebSocket } from "../hooks/useWebSocket";
import { RealtimeEventEnvelope } from "../lib/types";

// Mock WebSocket implementation for client-side event recovery testing
class MockWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  static instances: MockWebSocket[] = [];
  url: string;
  readyState: number = MockWebSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;
  sentMessages: string[] = [];

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sentMessages.push(data);
  }

  close() {
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) this.onclose();
  }

  // Test helper to simulate connection established
  triggerOpen() {
    this.readyState = MockWebSocket.OPEN;
    if (this.onopen) this.onopen();
  }

  // Test helper to simulate server message
  triggerMessage(data: any) {
    if (this.onmessage) {
      this.onmessage({ data: typeof data === "string" ? data : JSON.stringify(data) });
    }
  }

  // Test helper to simulate socket closure
  triggerClose() {
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) this.onclose();
  }
}

describe("useWebSocket Event Recovery & Resilience", () => {
  const originalWebSocket = global.WebSocket;

  beforeEach(() => {
    MockWebSocket.instances = [];
    // @ts-ignore
    global.WebSocket = MockWebSocket;
    vi.useFakeTimers();
  });

  afterEach(() => {
    global.WebSocket = originalWebSocket;
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("1. Deduplicates events by unique event_id", () => {
    const onEvent = vi.fn();
    const { result } = renderHook(() =>
      useWebSocket({ autoConnect: true, onEvent })
    );

    const ws = MockWebSocket.instances[0];
    act(() => {
      ws.triggerOpen();
    });

    const envelope: RealtimeEventEnvelope = {
      schema_version: "v1.0",
      event_id: "evt_unique_101",
      event_type: "lifecycle.transition",
      stream_id: "lifecycle:XAUUSD",
      sequence: 1,
      occurred_at: new Date().toISOString(),
      published_at: new Date().toISOString(),
      source: "LOCAL_SIMULATION",
      source_type: "SIMULATION_ENGINE",
      payload: { to_state: "ACTIVE" },
    };

    // First arrival
    act(() => {
      ws.triggerMessage(envelope);
    });
    expect(onEvent).toHaveBeenCalledTimes(1);
    expect(result.current.eventCount).toBe(1);

    // Duplicate arrival with identical event_id
    act(() => {
      ws.triggerMessage(envelope);
    });
    expect(onEvent).toHaveBeenCalledTimes(1); // Dropped
    expect(result.current.eventCount).toBe(1);
  });

  it("2. Rejects stale or out-of-order events on the same stream", () => {
    const onEvent = vi.fn();
    const { result } = renderHook(() =>
      useWebSocket({ autoConnect: true, onEvent })
    );

    const ws = MockWebSocket.instances[0];
    act(() => {
      ws.triggerOpen();
    });

    // Sequence 5 arrives first
    act(() => {
      ws.triggerMessage({
        schema_version: "v1.0",
        event_id: "evt_seq_5",
        event_type: "lifecycle.transition",
        stream_id: "lifecycle:XAUUSD",
        sequence: 5,
        occurred_at: new Date().toISOString(),
        published_at: new Date().toISOString(),
        source: "LOCAL_SIMULATION",
        source_type: "SIMULATION_ENGINE",
        payload: { step: 5 },
      });
    });
    expect(onEvent).toHaveBeenCalledTimes(1);
    expect(result.current.eventCount).toBe(1);

    // Stale sequence 3 arrives later
    act(() => {
      ws.triggerMessage({
        schema_version: "v1.0",
        event_id: "evt_seq_3",
        event_type: "lifecycle.transition",
        stream_id: "lifecycle:XAUUSD",
        sequence: 3,
        occurred_at: new Date().toISOString(),
        published_at: new Date().toISOString(),
        source: "LOCAL_SIMULATION",
        source_type: "SIMULATION_ENGINE",
        payload: { step: 3 },
      });
    });
    expect(onEvent).toHaveBeenCalledTimes(1); // Stale event dropped
    expect(result.current.eventCount).toBe(1);
  });

  it("3. Detects sequence gaps and triggers onSequenceGap handler", () => {
    const onSequenceGap = vi.fn();
    renderHook(() =>
      useWebSocket({ autoConnect: true, onSequenceGap })
    );

    const ws = MockWebSocket.instances[0];
    act(() => {
      ws.triggerOpen();
    });

    // Sequence 1
    act(() => {
      ws.triggerMessage({
        schema_version: "v1.0",
        event_id: "evt_gap_1",
        event_type: "market.quote",
        stream_id: "market:XAUUSD",
        sequence: 1,
        occurred_at: new Date().toISOString(),
        published_at: new Date().toISOString(),
        source: "LOCAL_SIMULATION",
        source_type: "SIMULATION_ENGINE",
        payload: {},
      });
    });
    expect(onSequenceGap).not.toHaveBeenCalled();

    // Sequence 4 arrives (gap: expected 2, received 4)
    act(() => {
      ws.triggerMessage({
        schema_version: "v1.0",
        event_id: "evt_gap_4",
        event_type: "market.quote",
        stream_id: "market:XAUUSD",
        sequence: 4,
        occurred_at: new Date().toISOString(),
        published_at: new Date().toISOString(),
        source: "LOCAL_SIMULATION",
        source_type: "SIMULATION_ENGINE",
        payload: {},
      });
    });
    expect(onSequenceGap).toHaveBeenCalledWith("market:XAUUSD", 2, 4);
  });

  it("4. Reconnection with bounded backoff transitions states", async () => {
    const { result } = renderHook(() =>
      useWebSocket({ autoConnect: true })
    );

    const ws = MockWebSocket.instances[0];
    act(() => {
      ws.triggerOpen();
    });
    expect(result.current.status).toBe("CONNECTED");

    // Socket unexpectedly closes
    act(() => {
      ws.triggerClose();
    });
    expect(result.current.status).toBe("RECONNECTING");

    // Fast-forward backoff timer asynchronously
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(MockWebSocket.instances.length).toBe(2);
  });

  it("5. Drops invalid or non-LOCAL_SIMULATION envelopes", () => {
    const onEvent = vi.fn();
    const { result } = renderHook(() =>
      useWebSocket({ autoConnect: true, onEvent })
    );

    const ws = MockWebSocket.instances[0];
    act(() => {
      ws.triggerOpen();
    });

    // Malformed non-JSON
    act(() => {
      ws.triggerMessage("INVALID_NON_JSON_STRING");
    });
    expect(onEvent).not.toHaveBeenCalled();

    // Missing LOCAL_SIMULATION provenance
    act(() => {
      ws.triggerMessage({
        event_type: "unauthorized.live.quote",
        source: "UNTRUSTED_EXTERNAL",
        sequence: 1,
        payload: {},
      });
    });
    expect(onEvent).not.toHaveBeenCalled();
    expect(result.current.eventCount).toBe(0);
  });
});
