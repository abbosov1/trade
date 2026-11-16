"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { RealtimeEventEnvelope } from "../lib/types";
import { fetchWsTicket } from "../lib/api";

export type WebSocketStatus = "CONNECTING" | "CONNECTED" | "RECONNECTING" | "DISCONNECTED" | "STALE" | "ERROR";

interface UseWebSocketOptions {
  token?: string;
  initialTopics?: string[];
  autoConnect?: boolean;
  onEvent?: (event: RealtimeEventEnvelope) => void;
  onSequenceGap?: (streamId: string, expectedSeq: number, receivedSeq: number) => void;
}

export function useWebSocket({
  token,
  initialTopics = ["market", "signals", "lifecycle", "risk", "news"],
  autoConnect = true,
  onEvent,
  onSequenceGap,
}: UseWebSocketOptions = {}) {
  const [status, setStatus] = useState<WebSocketStatus>("DISCONNECTED");
  const [lastEvent, setLastEvent] = useState<RealtimeEventEnvelope | null>(null);
  const [lastMessageTimestamp, setLastMessageTimestamp] = useState<string | null>(null);
  const [eventCount, setEventCount] = useState<number>(0);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const pingIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const topicsRef = useRef<string[]>(initialTopics);
  const onEventRef = useRef(onEvent);
  const onSequenceGapRef = useRef(onSequenceGap);
  const reconnectAttemptsRef = useRef<number>(0);

  // Deduplication and stream sequence tracking
  const seenEventIdsRef = useRef<Set<string>>(new Set());
  const streamSequencesRef = useRef<Record<string, number>>({});

  onEventRef.current = onEvent;
  onSequenceGapRef.current = onSequenceGap;

  const connect = useCallback(async () => {
    if (typeof window === "undefined") return;
    if (wsRef.current && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)) {
      return;
    }

    setStatus((prev) => (prev === "DISCONNECTED" ? "CONNECTING" : "RECONNECTING"));

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host;
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "";

    let wsUrl: string;
    const wsUrlEnv = process.env.NEXT_PUBLIC_WS_URL;
    if (wsUrlEnv) {
      wsUrl = wsUrlEnv;
    } else if (apiUrl.startsWith("http://") || apiUrl.startsWith("https://")) {
      const url = new URL(apiUrl);
      const wsProto = url.protocol === "https:" ? "wss:" : "ws:";
      wsUrl = `${wsProto}//${url.host}/api/v1/ws`;
    } else if (typeof window !== "undefined" && window.location.port === "3000") {
      // In local dev, Next.js runs on 3000 and FastAPI runs on 8000
      const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
      wsUrl = `${wsProto}//${window.location.hostname}:8000/api/v1/ws`;
    } else {
      wsUrl = `${protocol}//${host}/api/v1/ws`;
    }

    // Secure authentication: Request single-use 60s ticket rather than exposing long-lived JWT in URL
    if (token) {
      try {
        const ticketData = await fetchWsTicket(token);
        if (ticketData?.ticket) {
          wsUrl += `?ticket=${encodeURIComponent(ticketData.ticket)}`;
        }
      } catch (err) {
        console.warn("Failed to acquire single-use WebSocket ticket:", err);
      }
    }

    try {
      const socket = new WebSocket(wsUrl);
      wsRef.current = socket;

      socket.onopen = () => {
        setStatus("CONNECTED");
        reconnectAttemptsRef.current = 0;

        // Subscribe to configured topics
        if (topicsRef.current.length > 0) {
          socket.send(JSON.stringify({
            action: "subscribe",
            topics: topicsRef.current,
          }));
        }

        // Setup ping interval (15s)
        if (pingIntervalRef.current) clearInterval(pingIntervalRef.current);
        pingIntervalRef.current = setInterval(() => {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ action: "ping" }));
          }
        }, 15000);
      };

      socket.onmessage = (msgEvent) => {
        try {
          const raw = JSON.parse(msgEvent.data);
          if (raw.event_type === "heartbeat.pong" || raw.event_type === "connection.ack" || raw.event_type === "subscription.ack") {
            setLastMessageTimestamp(new Date().toISOString());
            return;
          }

          if (raw.source === "LOCAL_SIMULATION" && raw.event_type) {
            const envelope = raw as RealtimeEventEnvelope;

            // Deduplication by unique event_id
            if (envelope.event_id && seenEventIdsRef.current.has(envelope.event_id)) {
              return; // Silently drop duplicate event
            }
            if (envelope.event_id) {
              seenEventIdsRef.current.add(envelope.event_id);
              // Bounded seen set size
              if (seenEventIdsRef.current.size > 2000) {
                const arr = Array.from(seenEventIdsRef.current);
                seenEventIdsRef.current = new Set(arr.slice(arr.length - 1000));
              }
            }

            // Stream sequence tracking and stale/out-of-order rejection
            const streamId = envelope.stream_id || "global";
            const lastSeq = streamSequencesRef.current[streamId] || 0;

            if (lastSeq > 0 && envelope.sequence <= lastSeq) {
              console.warn(
                `Dropping stale/out-of-order event on stream '${streamId}': expected > ${lastSeq}, received ${envelope.sequence}`
              );
              return;
            }

            if (lastSeq > 0 && envelope.sequence > lastSeq + 1) {
              console.warn(
                `WebSocket sequence gap detected on stream '${streamId}': expected ${lastSeq + 1}, received ${envelope.sequence}`
              );
              if (onSequenceGapRef.current) {
                onSequenceGapRef.current(streamId, lastSeq + 1, envelope.sequence);
              }
            }
            streamSequencesRef.current[streamId] = envelope.sequence;

            setLastEvent(envelope);
            setLastMessageTimestamp(new Date().toISOString());
            setEventCount((prev) => prev + 1);

            if (onEventRef.current) {
              onEventRef.current(envelope);
            }
          }
        } catch {
          // ignore non-json messages
        }
      };

      socket.onerror = () => {
        setStatus("ERROR");
      };

      socket.onclose = () => {
        setStatus("DISCONNECTED");
        if (pingIntervalRef.current) {
          clearInterval(pingIntervalRef.current);
          pingIntervalRef.current = null;
        }

        // Bounded exponential backoff reconnection: 1s, 2s, 4s, 8s, max 10s
        if (autoConnect) {
          reconnectAttemptsRef.current += 1;
          const delay = Math.min(1000 * Math.pow(2, reconnectAttemptsRef.current - 1), 10000);
          setStatus("RECONNECTING");
          reconnectTimeoutRef.current = setTimeout(() => {
            connect();
          }, delay);
        }
      };
    } catch {
      setStatus("ERROR");
    }
  }, [token, autoConnect]);

  const disconnect = useCallback(() => {
    if (reconnectTimeoutRef.current) clearTimeout(reconnectTimeoutRef.current);
    if (pingIntervalRef.current) clearInterval(pingIntervalRef.current);
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    setStatus("DISCONNECTED");
  }, []);

  const subscribe = useCallback((newTopics: string[]) => {
    topicsRef.current = newTopics;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({
        action: "subscribe",
        topics: newTopics,
      }));
    }
  }, []);

  useEffect(() => {
    if (autoConnect) {
      connect();
    }
    return () => {
      disconnect();
    };
  }, [autoConnect, connect, disconnect]);

  return {
    status,
    lastEvent,
    lastMessageTimestamp,
    eventCount,
    subscribe,
    reconnect: connect,
    disconnect,
  };
}
