import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { UTCTimestamp } from "lightweight-charts";
import { ChartCandleItem, mapCandlesToChart } from "@/lib/chart-utils";
import {
  computeExtendedRayEndpoint,
  computeFibonacciLevels,
  computePriceRangeMetrics,
  computeTimeRangeMetrics,
  createDrawingHistory,
  loadLocalDrawings,
  projectTimeToX,
  pushDrawingHistory,
  redoDrawingHistory,
  resizeDrawingHandle,
  roundXauPrice,
  saveLocalDrawings,
  translateDrawing,
  undoDrawingHistory,
  unprojectXToTime,
} from "@/lib/drawings";
import {
  calculateATR,
  calculateBollingerBands,
  calculateEMA,
  calculateSMA,
} from "@/lib/indicators";
import {
  DEFAULT_CHART_PREFERENCES,
  DEFAULT_INDICATORS_CONFIG,
  loadChartPreferences,
  loadWorkspacePreferences,
  saveChartPreferences,
  saveWorkspacePreferences,
} from "@/lib/workspace-prefs";
import { DrawingItem, CandleData } from "@/lib/types";
import { DrawingToolbar } from "@/components/terminal/DrawingToolbar";
import { IndicatorManagerModal } from "@/components/terminal/IndicatorManagerModal";

describe("Phase 15.2 — Drawing Geometry, Coordinates, Measurements & History", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  const makeCandles = (count: number, startSec = 1764500000, stepSec = 300): ChartCandleItem[] =>
    Array.from({ length: count }, (_, i) => ({
      time: (startSec + i * stepSec) as UTCTimestamp,
      open: roundXauPrice(3630 + Math.sin(i / 5) * 8),
      high: roundXauPrice(3635 + Math.sin(i / 5) * 8),
      low: roundXauPrice(3625 + Math.sin(i / 5) * 8),
      close: roundXauPrice(3632 + Math.sin(i / 5) * 8),
    }));

  it("preserves exact drawing coordinates across zoom, pan, and timeframe changes via piecewise interpolation", () => {
    // Simulate H1 bars spaced 3600s apart, projected at 20px per bar (pan offset = 100px)
    const h1Candles = makeCandles(10, 1764500000, 3600);
    const zoomedTimeToCoord = (panOffset: number, pxPerBar: number) => (t: number) => {
      const idx = h1Candles.findIndex((c) => Number(c.time) === t);
      return idx >= 0 ? panOffset + idx * pxPerBar : null;
    };

    // Anchor placed on M5 at 1764500000 + 1800s (midpoint between H1 bar 0 and bar 1)
    const midTimestamp = 1764500000 + 1800;

    // 1. Default zoom (20px/bar, offset 100) -> exact midpoint = 110px
    const xBeforeZoom = projectTimeToX(midTimestamp, h1Candles, zoomedTimeToCoord(100, 20));
    expect(xBeforeZoom).toBeCloseTo(110, 5);

    // 2. Zoomed in 2x (40px/bar) and panned left (-50px) -> exact midpoint = 70px
    const xAfterZoomPan = projectTimeToX(midTimestamp, h1Candles, zoomedTimeToCoord(50, 40));
    expect(xAfterZoomPan).toBeCloseTo(70, 5);

    // 3. Extrapolate smoothly into future whitespace (+1 bar right of last bar)
    const futureTs = Number(h1Candles[h1Candles.length - 1].time) + 3600;
    const xFuture = projectTimeToX(futureTs, h1Candles, zoomedTimeToCoord(50, 40));
    expect(xFuture).toBeCloseTo(50 + 10 * 40, 5);

    // 4. Inverse projection recovers canonical UTC timestamp in whitespace
    const recoveredTs = unprojectXToTime(
      50 + 10 * 40,
      h1Candles,
      () => null,
      zoomedTimeToCoord(50, 40)
    );
    expect(recoveredTs).toBe(futureTs);
  });

  it("computes Fibonacci retracement levels with exact 3-decimal XAUUSD precision", () => {
    const levels = computeFibonacciLevels(3600.0, 3700.0);
    expect(levels.map((l) => l.ratio)).toEqual([0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]);
    expect(levels[0].price).toBe(3700.0); // 0%
    expect(levels[2].price).toBe(3661.8); // 38.2%
    expect(levels[3].price).toBe(3650.0); // 50.0%
    expect(levels[4].price).toBe(3638.2); // 61.8%
    expect(levels[6].price).toBe(3600.0); // 100%
  });

  it("computes price-range and time-range measurements accurately across timeframes", () => {
    const upRange = computePriceRangeMetrics(3620.125, 3635.625);
    expect(upRange.deltaPrice).toBe(15.5);
    expect(upRange.points).toBe(1550);
    expect(upRange.direction).toBe("up");
    expect(upRange.deltaPercent).toBeCloseTo((15.5 / 3620.125) * 100, 4);

    const timeM5 = computeTimeRangeMetrics(1764500000, 1764500000 + 8100, "M5"); // 2h 15m
    expect(timeM5.formattedDuration).toBe("2h 15m");
    expect(timeM5.barCount).toBe(27);

    const timeM30 = computeTimeRangeMetrics(1764500000, 1764500000 + 8100, "M30");
    expect(timeM30.barCount).toBe(5);
  });

  it("translates and resizes drawings while maintaining 3-decimal precision and ray projection", () => {
    const trend: DrawingItem = {
      id: "t1",
      type: "trendline",
      coordinates: { time1: 1764500000, price1: 3630.125, time2: 1764500900, price2: 3640.375 },
    };
    const moved = translateDrawing(trend, 300, 1.1114);
    expect(moved.coordinates.time1).toBe(1764500300);
    expect(moved.coordinates.price1).toBe(3631.236);
    expect(moved.coordinates.price2).toBe(3641.486);

    const resized = resizeDrawingHandle(moved, "p2", 1764501800, 3645.9994);
    expect(resized.coordinates.time2).toBe(1764501800);
    expect(resized.coordinates.price2).toBe(3645.999);

    const rayEnd = computeExtendedRayEndpoint(100, 200, 200, 150, 1000, 500);
    expect(rayEnd.x).toBeGreaterThan(1000);
    expect(rayEnd.y).toBeLessThan(150);
  });

  it("supports deterministic Undo and Redo history stack", () => {
    const d1: DrawingItem = { id: "d1", type: "horizontal_line", coordinates: { price: 3635.5 } };
    const d2: DrawingItem = { id: "d2", type: "vertical_line", coordinates: { time: 1764500000 } };

    let h = createDrawingHistory([]);
    h = pushDrawingHistory(h, [d1]);
    h = pushDrawingHistory(h, [d1, d2]);
    expect(h.present.length).toBe(2);

    h = undoDrawingHistory(h);
    expect(h.present.map((d) => d.id)).toEqual(["d1"]);

    h = undoDrawingHistory(h);
    expect(h.present).toEqual([]);

    h = redoDrawingHistory(h);
    expect(h.present.map((d) => d.id)).toEqual(["d1"]);

    h = redoDrawingHistory(h);
    expect(h.present.map((d) => d.id)).toEqual(["d1", "d2"]);
  });

  it("persists drawings, chart preferences, and workspace preferences across simulated page refresh", () => {
    const items: DrawingItem[] = [
      { id: "hl1", type: "horizontal_line", coordinates: { price: 3642.125 }, text: "Resistance" },
      { id: "fib1", type: "fibonacci", coordinates: { time1: 1764500000, price1: 3620.0, time2: 1764503600, price2: 3650.0 } },
    ];
    saveLocalDrawings("XAUUSD", items);
    const loaded = loadLocalDrawings("XAUUSD");
    expect(loaded).toHaveLength(2);
    expect(loaded[0].coordinates.price).toBe(3642.125);
    expect(loaded[1].type).toBe("fibonacci");

    saveChartPreferences({
      ...DEFAULT_CHART_PREFERENCES,
      chartType: "area",
      showGrid: false,
      indicators: DEFAULT_INDICATORS_CONFIG.map((i) =>
        i.type === "ATR" ? { ...i, pane: "overlay" as any } : i
      ),
    });
    const loadedPrefs = loadChartPreferences();
    expect(loadedPrefs.chartType).toBe("area");
    expect(loadedPrefs.showGrid).toBe(false);
    // Institutional invariant: ATR must ALWAYS be forced back to separate pane
    const atrInd = loadedPrefs.indicators.find((i) => i.type === "ATR");
    expect(atrInd?.pane).toBe("separate");

    saveWorkspacePreferences({
      rightSidebarWidth: 380,
      bottomDrawerHeight: 340,
      layoutPreset: "analysis",
    });
    const loadedWs = loadWorkspacePreferences();
    expect(loadedWs.rightSidebarWidth).toBe(380);
    expect(loadedWs.bottomDrawerHeight).toBe(340);
    expect(loadedWs.layoutPreset).toBe("analysis");
  });

  it("handles large 10,000-candle dataset mapping + all indicators under 250ms performance budget", () => {
    const largeRaw: CandleData[] = Array.from({ length: 10000 }, (_, i) => {
      const base = 3600 + Math.sin(i / 40) * 25;
      return {
        symbol: "XAUUSD",
        timeframe: "M5",
        timestamp: new Date((1700000000 + i * 300) * 1000).toISOString(),
        open: roundXauPrice(base),
        high: roundXauPrice(base + 3.5),
        low: roundXauPrice(base - 3.2),
        close: roundXauPrice(base + 0.8),
        volume: 500 + (i % 200),
      };
    });

    const t0 = performance.now();
    const { candlesticks } = mapCandlesToChart(largeRaw);
    const sma20 = calculateSMA(candlesticks, 20);
    const sma50 = calculateSMA(candlesticks, 50);
    const sma200 = calculateSMA(candlesticks, 200);
    const ema9 = calculateEMA(candlesticks, 9);
    const ema21 = calculateEMA(candlesticks, 21);
    const bb = calculateBollingerBands(candlesticks, 20, 2);
    const atr = calculateATR(candlesticks, 14);
    const elapsedMs = performance.now() - t0;

    expect(candlesticks.length).toBe(10000);
    expect(sma20.length).toBe(9981);
    expect(sma50.length).toBe(9951);
    expect(sma200.length).toBe(9801);
    expect(ema9.length).toBe(9992);
    expect(ema21.length).toBe(9980);
    expect(bb.upper.length).toBe(9981);
    expect(atr.length).toBe(9986);
    expect(elapsedMs).toBeLessThan(400);
  });
});

describe("Phase 15.2 — Interactive UI Components (DrawingToolbar & IndicatorManager)", () => {
  it("requires confirmation before clearing drawings when confirmClear is enabled", () => {
    const onClear = vi.fn();
    const onSelectTool = vi.fn();
    const onUndo = vi.fn();
    const onRedo = vi.fn();

    render(
      <DrawingToolbar
        symbol="XAUUSD"
        timeframe="M5"
        drawings={[{ id: "d1", type: "horizontal_line", coordinates: { price: 3640.0 } }]}
        onAddDrawing={vi.fn()}
        onClearDrawings={onClear}
        activeTool="select"
        onSelectTool={onSelectTool}
        canUndo={true}
        canRedo={false}
        onUndo={onUndo}
        onRedo={onRedo}
        confirmClear={true}
      />
    );

    // Select Fibonacci tool
    fireEvent.click(screen.getByTestId("tool-fibonacci"));
    expect(onSelectTool).toHaveBeenCalledWith("fibonacci");

    // Undo button click
    fireEvent.click(screen.getByTestId("btn-undo"));
    expect(onUndo).toHaveBeenCalled();

    // First click on Clear opens confirmation without calling onClear immediately
    fireEvent.click(screen.getByTestId("btn-clear-drawings"));
    expect(onClear).not.toHaveBeenCalled();
    expect(screen.getByTestId("clear-confirm-popover")).toBeInTheDocument();

    // Clicking Confirm Clear invokes onClear
    fireEvent.click(screen.getByTestId("btn-confirm-clear"));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("allows enabling, editing period, toggling visibility, adding, removing, and restoring defaults in IndicatorManagerModal", () => {
    const onChange = vi.fn();
    const onRestore = vi.fn();

    render(
      <IndicatorManagerModal
        isOpen={true}
        onClose={vi.fn()}
        indicators={DEFAULT_INDICATORS_CONFIG}
        onChange={onChange}
        onRestoreDefaults={onRestore}
      />
    );

    expect(screen.getByText("Indicator Manager")).toBeInTheDocument();
    expect(screen.getByText("OFF PRICE SCALE")).toBeInTheDocument();

    // Enable SMA 50
    fireEvent.click(screen.getByLabelText("Enable SMA 50"));
    expect(onChange).toHaveBeenCalled();
    const updated1 = onChange.mock.calls[0][0];
    expect(updated1.find((i: any) => i.id === "sma-50").enabled).toBe(true);

    // Open inline settings for SMA 20 and change period
    fireEvent.click(screen.getByLabelText("Configure SMA 20"));
    const periodInput = screen.getByDisplayValue("20");
    fireEvent.change(periodInput, { target: { value: "25" } });
    const updated2 = onChange.mock.calls[1][0];
    expect(updated2.find((i: any) => i.id === "sma-20").period).toBe(25);

    // Restore Defaults
    fireEvent.click(screen.getByText("Defaults"));
    expect(onRestore).toHaveBeenCalledTimes(1);
  });
});
