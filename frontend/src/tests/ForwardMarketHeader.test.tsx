import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { ForwardFeedHealth, QuoteData } from "@/lib/types";

describe("Phase 9 ForwardMarketHeader Provenance & Feed Health Badges", () => {
  const mockQuote: QuoteData = {
    symbol: "XAUUSD",
    timestamp: "2026-02-10T14:00:00Z",
    bid: 2650.10,
    ask: 2650.35,
    spread: 0.25,
    last_price: 2650.20,
    session: "London / New York Overlap",
  };

  it("renders LIVE SOURCE badge when provenance is LIVE_SOURCE and feed is healthy", () => {
    const feedHealth: ForwardFeedHealth = {
      state: "HEALTHY",
      source_id: "mt5_bridge_primary",
      feed_session_id: "session_123",
      is_connected: true,
      data_age_seconds: 0.5,
      receipt_latency_ms: 45.2,
      clock_skew_ms: 12.0,
      current_sequence: 101,
      sequence_gaps: 0,
      reconnect_count: 0,
      invalid_quote_count: 0,
      dropped_duplicates_count: 0,
      out_of_order_count: 0,
      spread_status: "NORMAL",
      surge_active: false,
      spike_anomaly_active: false,
      provenance: "LIVE_SOURCE",
    };

    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={feedHealth}
        provenance="LIVE_SOURCE"
      />
    );

    expect(screen.getByText("LIVE SOURCE")).toBeInTheDocument();
    expect(screen.getByText("45ms")).toBeInTheDocument();
  });

  it("renders STALE FEED badge when feed health state is STALE", () => {
    const feedHealth: ForwardFeedHealth = {
      state: "STALE",
      source_id: "mt5_bridge_primary",
      feed_session_id: "session_123",
      is_connected: true,
      data_age_seconds: 35.0,
      receipt_latency_ms: 55.0,
      clock_skew_ms: 10.0,
      current_sequence: 102,
      sequence_gaps: 0,
      reconnect_count: 0,
      invalid_quote_count: 0,
      dropped_duplicates_count: 0,
      out_of_order_count: 0,
      spread_status: "NORMAL",
      surge_active: false,
      spike_anomaly_active: false,
      provenance: "LIVE_SOURCE",
    };

    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={feedHealth}
        provenance="LIVE_SOURCE"
      />
    );

    expect(screen.getByText("STALE FEED")).toBeInTheDocument();
  });

  it("renders DISCONNECTED badge when feed health state is DISCONNECTED", () => {
    const feedHealth: ForwardFeedHealth = {
      state: "DISCONNECTED",
      source_id: "mt5_bridge_primary",
      feed_session_id: "session_123",
      is_connected: false,
      data_age_seconds: 120.0,
      receipt_latency_ms: 0.0,
      clock_skew_ms: 0.0,
      current_sequence: 102,
      sequence_gaps: 0,
      reconnect_count: 1,
      invalid_quote_count: 0,
      dropped_duplicates_count: 0,
      out_of_order_count: 0,
      spread_status: "NORMAL",
      surge_active: false,
      spike_anomaly_active: false,
      provenance: "LOCAL_SIMULATION",
    };

    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={feedHealth}
        provenance="LOCAL_SIMULATION"
      />
    );

    expect(screen.getByText("DISCONNECTED")).toBeInTheDocument();
  });

  it("renders DISPLAY ONLY and HISTORICAL badges appropriately", () => {
    const { rerender } = render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        provenance="DISPLAY_ONLY"
      />
    );
    expect(screen.getByText("DISPLAY ONLY")).toBeInTheDocument();

    rerender(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        provenance="HISTORICAL"
      />
    );
    expect(screen.getByText("HISTORICAL")).toBeInTheDocument();
  });

  it("renders quote unavailable and fetching states accurately", () => {
    const { rerender } = render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={undefined}
        isLoadingQuote={false}
      />
    );
    expect(screen.getByText("Quote unavailable")).toBeInTheDocument();

    rerender(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={undefined}
        isLoadingQuote={true}
      />
    );
    expect(screen.getByText("Fetching market quote...")).toBeInTheDocument();
  });

  it("renders Live Bid/Ask Unavailable when feed is DISCONNECTED even if quote object is present", () => {
    const disconnectedFeed: ForwardFeedHealth = {
      state: "DISCONNECTED",
      source_id: "mt5_bridge_primary",
      feed_session_id: "session_123",
      is_connected: false,
      data_age_seconds: 999.0,
      receipt_latency_ms: 0.0,
      clock_skew_ms: 0.0,
      current_sequence: 10,
      sequence_gaps: 0,
      reconnect_count: 1,
      invalid_quote_count: 0,
      dropped_duplicates_count: 0,
      out_of_order_count: 0,
      spread_status: "NORMAL",
      surge_active: false,
      spike_anomaly_active: false,
      provenance: "LOCAL_SIMULATION",
    };

    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={disconnectedFeed}
        provenance="LOCAL_SIMULATION"
      />
    );

    expect(screen.getByText("Live Bid/Ask Unavailable")).toBeInTheDocument();
    expect(screen.getByText("FEED OFFLINE")).toBeInTheDocument();
    expect(screen.queryByText("2,650.10")).not.toBeInTheDocument();
  });

  it("renders simulated and demo bid/ask labels when non-live feeds are connected", () => {
    const connectedSimFeed: ForwardFeedHealth = {
      state: "HEALTHY",
      source_id: "sim_source",
      feed_session_id: "session_sim_1",
      is_connected: true,
      data_age_seconds: 0.2,
      receipt_latency_ms: 5.0,
      clock_skew_ms: 0.0,
      current_sequence: 20,
      sequence_gaps: 0,
      reconnect_count: 0,
      invalid_quote_count: 0,
      dropped_duplicates_count: 0,
      out_of_order_count: 0,
      spread_status: "NORMAL",
      surge_active: false,
      spike_anomaly_active: false,
      provenance: "LOCAL_SIMULATION",
    };

    const { rerender } = render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={connectedSimFeed}
        provenance="LOCAL_SIMULATION"
      />
    );

    expect(screen.getByText("SIM BID")).toBeInTheDocument();
    expect(screen.getByText("SIM ASK")).toBeInTheDocument();

    rerender(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={vi.fn()}
        quote={mockQuote}
        feedHealth={connectedSimFeed}
        provenance="DISPLAY_ONLY"
      />
    );

    expect(screen.getByText("DEMO BID")).toBeInTheDocument();
    expect(screen.getByText("DEMO ASK")).toBeInTheDocument();
  });
});
