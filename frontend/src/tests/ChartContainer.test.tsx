import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { ChartContainer } from "@/components/terminal/ChartContainer";
import { TimezoneProvider } from "@/context/TimezoneContext";
import { CandleData, TradeDecisionCandidate } from "@/lib/types";

// Mock lightweight-charts
const mockCandleSeries = {
  setData: vi.fn(),
  createPriceLine: vi.fn((opts) => opts),
  removePriceLine: vi.fn(),
};

const mockVolumeSeries = {
  setData: vi.fn(),
  priceScale: () => ({
    applyOptions: vi.fn(),
  }),
};

const mockChartInstance = {
  addCandlestickSeries: vi.fn(() => mockCandleSeries),
  addHistogramSeries: vi.fn(() => mockVolumeSeries),
  subscribeCrosshairMove: vi.fn(),
  applyOptions: vi.fn(),
  remove: vi.fn(),
};

vi.mock("lightweight-charts", () => ({
  createChart: vi.fn(() => mockChartInstance),
  ColorType: { Solid: "solid" },
  LineStyle: { Solid: 0, Dashed: 2 },
}));

describe("ChartContainer Rendering & Lifecycle Hardening", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  const sampleCandles: CandleData[] = [
    {
      symbol: "XAUUSD",
      timeframe: "M5",
      timestamp: "2026-11-17T12:00:00Z",
      open: 3850.0,
      high: 3860.0,
      low: 3845.0,
      close: 3855.0,
      volume: 100,
      provenance: "HISTORICAL_GENUINE",
      data_source: "EXNESS_REST",
    },
    {
      symbol: "XAUUSD",
      timeframe: "M5",
      timestamp: "2026-11-17T12:05:00Z",
      open: 3855.0,
      high: 3865.0,
      low: 3850.0,
      close: 3860.0,
      volume: 120,
      provenance: "HISTORICAL_GENUINE",
      data_source: "EXNESS_REST",
    },
  ];

  it("renders WAITING FOR GENUINE MARKET DATA when no candles exist and not loading", () => {
    render(
      <TimezoneProvider>
        <ChartContainer
          candles={[]}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    expect(screen.getByText("WAITING FOR GENUINE MARKET DATA")).toBeInTheDocument();
    expect(screen.getByText("AWAITING GENUINE FEED")).toBeInTheDocument();
    expect(screen.getByText(/Synthetic demonstration candles are disabled in genuine mode/i)).toBeInTheDocument();
  });

  it("populates initial candle data immediately upon chart creation without unmounted blank state", () => {
    render(
      <TimezoneProvider>
        <ChartContainer
          candles={sampleCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    // Initial setData must be called on series creation
    expect(mockCandleSeries.setData).toHaveBeenCalled();
    const passedCandlesticks = mockCandleSeries.setData.mock.calls[0][0];
    expect(passedCandlesticks.length).toBe(2);
    expect(passedCandlesticks[0].open).toBe(3850.0);
    expect(passedCandlesticks[1].close).toBe(3860.0);

    // Chart badge must display HISTORICAL EXNESS
    expect(screen.getByText("HISTORICAL EXNESS")).toBeInTheDocument();
  });

  it("identifies and labels LIVE EXNESS BARS correctly", () => {
    const liveCandles: CandleData[] = [
      {
        ...sampleCandles[0],
        provenance: "LIVE_SOURCE",
        data_source: "EXNESS_RESAMPLER",
      },
    ];

    render(
      <TimezoneProvider>
        <ChartContainer
          candles={liveCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    expect(screen.getByText("LIVE EXNESS BARS")).toBeInTheDocument();
  });

  it("identifies and labels DISPLAY_ONLY — DEMO explicitly when in demo mode", () => {
    const demoCandles: CandleData[] = [
      {
        ...sampleCandles[0],
        provenance: "DISPLAY_ONLY",
        data_source: "DISPLAY_ONLY",
      },
    ];

    render(
      <TimezoneProvider>
        <ChartContainer
          candles={demoCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    expect(screen.getByText("DISPLAY_ONLY — DEMO")).toBeInTheDocument();
  });

  it("retains previous candles while new timeframe data is loading without blank flashing", () => {
    const { rerender } = render(
      <TimezoneProvider>
        <ChartContainer
          candles={sampleCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    expect(mockCandleSeries.setData).toHaveBeenCalledTimes(2); // 1 initial in create + 1 in candles effect

    // Re-render with isLoading=true and empty candles (transitional state during fetch)
    rerender(
      <TimezoneProvider>
        <ChartContainer
          candles={[]}
          isLoading={true}
          timeframe="H1"
          symbol="XAUUSD"
        />
      </TimezoneProvider>
    );

    // Should NOT call setData([]) while isLoading=true
    const emptySetCalls = mockCandleSeries.setData.mock.calls.filter(
      (call) => Array.isArray(call[0]) && call[0].length === 0
    );
    expect(emptySetCalls.length).toBe(0);
    expect(screen.getByText(/Loading XAUUSD candlesticks/i)).toBeInTheDocument();
  });

  const buildCandidate = (
    overrides: Partial<TradeDecisionCandidate>
  ): TradeDecisionCandidate => ({
    decision_id: "dec_default",
    symbol: "XAUUSD",
    decision_timestamp: "2026-11-17T12:05:00Z",
    decision_status: "APPROVED",
    direction: "BUY",
    rejection_reasons: [],
    model_probabilities: { p_buy: 0.85, p_sell: 0.05, p_wait: 0.1 },
    model_provenance: { model_version: "1.0.0" },
    regime_info: { trend: "BULLISH", is_tradeable: true },
    mtf_confirmation: { result: "BUY" },
    news_restriction_status: { state: "OUTSIDE_BLACKOUT", is_trading_blocked: false },
    spread_surge_status: { is_surge_active: false },
    barrier_details: {
      entry_reference_price: 3860.0,
      take_profit_price: 3880.0,
      stop_loss_price: 3840.0,
    },
    ev_calculation: { is_justified: true },
    position_sizing: { is_accepted: true },
    risk_engine_result: { is_halted: false },
    instrument_fingerprint: "inst_fp_test",
    configuration_fingerprint: "cfg_fp_test",
    decision_fingerprint: "dec_fp_test",
    is_approved: true,
    ...overrides,
  });

  it("suppresses distorted price barrier overlays (e.g. 2650 when market price is 3860)", () => {
    const distortedCandidate = buildCandidate({
      decision_id: "dec_test",
      barrier_details: {
        entry_reference_price: 2650.0, // Over 30% difference from 3860!
        take_profit_price: 2670.0,
        stop_loss_price: 2640.0,
      },
    });

    render(
      <TimezoneProvider>
        <ChartContainer
          candles={sampleCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
          decisionCandidate={distortedCandidate}
        />
      </TimezoneProvider>
    );

    // Because prices are at 2650 while gold is at 3860 (diff > 15%), price lines must NOT be created
    expect(mockCandleSeries.createPriceLine).not.toHaveBeenCalled();
  });

  it("renders valid price barrier overlays when close to current price", () => {
    const validCandidate = buildCandidate({
      decision_id: "dec_valid",
      barrier_details: {
        entry_reference_price: 3860.0,
        take_profit_price: 3880.0,
        stop_loss_price: 3840.0,
      },
    });

    render(
      <TimezoneProvider>
        <ChartContainer
          candles={sampleCandles}
          isLoading={false}
          timeframe="M5"
          symbol="XAUUSD"
          decisionCandidate={validCandidate}
        />
      </TimezoneProvider>
    );

    // All 3 barrier lines should be created with correct titles and prices
    expect(mockCandleSeries.createPriceLine).toHaveBeenCalledWith(
      expect.objectContaining({ price: 3860.0, title: "ENTRY REF" })
    );
    expect(mockCandleSeries.createPriceLine).toHaveBeenCalledWith(
      expect.objectContaining({ price: 3880.0, title: "TARGET (TP)" })
    );
    expect(mockCandleSeries.createPriceLine).toHaveBeenCalledWith(
      expect.objectContaining({ price: 3840.0, title: "RISK (SL)" })
    );
  });
});
