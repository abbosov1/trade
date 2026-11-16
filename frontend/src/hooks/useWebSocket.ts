"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { RealtimeEventEnvelope } from "../lib/types";

export type WebSocketStatus = "CONNECTING" | "CONNECTED" | "DISCONNECTED" | "ERROR";

interface UseWebSocketOptions {
  token?: string;
  initialTopics?: string[];
  autoConnect?: boolean;
  onEvent?: (event: RealtimeEventEnvelope) => void;
}

export function useWebSocket({
  token,
  initialTopics = ["market", "signals", "lifecycle", "risk", "news"],
  autoConnect = true,
  onEvent,
}: UseWebSocketOptions = {}) {
  const [status, setStatus] = useState<WebSocketStatus>("DISCONNECTED");
  const [lastEvent, setLastEvent] = useState<RealtimeEventEnvelope | null>(null);
  const [eventCount, setEventCount] = useState<number>(0);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const pingIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const topicsRef = useRef<string[]>(initialTopics);
  const onEventRef = useRef(onEvent);

  onEventRef.current = onEvent;

  const connect = useCallback(() => {
    if (typeof window === "undefined") return;
    if (wsRef.current && (wsRef.current.readyState === WebSocket.OPEN || wsRef.current.readyState === WebSocket.CONNECTING)) {
      return;
    }

    setStatus("CONNECTING");

    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const host = window.location.host;
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "";
    
    let wsUrl: string;
    if (apiUrl.startsWith("http://") || apiUrl.startsWith("https://")) {
      const url = new URL(apiUrl);
      const wsProto = url.protocol === "https:" ? "wss:" : "ws:";
      wsUrl = `${wsProto}//${url.host}/api/v1/ws`;
    } else {
      wsUrl = `${protocol}//${host}/api/v1/ws`;
    }

    if (token) {
      wsUrl += `?token=${encodeURIComponent(token)}`;
    }

    try {
      const socket = new WebSocket(wsUrl);
      wsRef.current = socket;

      socket.onopen = () => {
        setStatus("CONNECTED");
        // Subscribe to configured topics
        if (topicsRef.current.length > 0) {
          socket.send(JSON.stringify({
            action: "subscribe",
            topics: topicsRef.current,
          }));
        }

        // Setup ping interval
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
          if (raw.type === "pong" || raw.event_type === "connection:established") {
            return;
          }
          if (raw.source === "LOCAL_SIMULATION" && raw.event_type) {
            const envelope = raw as RealtimeEventEnvelope;
            setLastEvent(envelope);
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
        // Auto-reconnect after 3s
        if (autoConnect) {
          reconnectTimeoutRef.current = setTimeout(() => {
            connect();
          }, 3000);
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
    eventCount,
    subscribe,
    reconnect: connect,
    disconnect,
  };
}
