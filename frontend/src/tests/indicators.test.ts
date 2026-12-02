import { describe, it, expect } from "vitest";
import { UTCTimestamp } from "lightweight-charts";
import { ChartCandleItem } from "@/lib/chart-utils";
import {
  calculateSMA,
  calculateEMA,
  calculateBollingerBands,
  calculateATR,
} from "@/lib/indicators";

describe("Technical Indicators Calculation Engine", () => {
  const mockCandles: ChartCandleItem[] = Array.from({ length: 30 }, (_, i) => ({
    time: (1700000000 + i * 300) as UTCTimestamp,
    open: 2650 + i * 2,
    high: 2655 + i * 2,
    low: 2645 + i * 2,
    close: 2652 + i * 2,
  }));

  it("calculates SMA correctly with exact values and time alignment", () => {
    const sma5 = calculateSMA(mockCandles, 5);
    expect(sma5.length).toBe(mockCandles.length - 4);
    expect(sma5[0].time).toBe(mockCandles[4].time);

    // Sum of first 5 closes: 2652 + 2654 + 2656 + 2658 + 2660 = 13280 / 5 = 2656
    expect(sma5[0].value).toBe(2656);

    // Test with period larger than data
    expect(calculateSMA(mockCandles, 50)).toEqual([]);
  });

  it("calculates EMA correctly with smoothing multiplier", () => {
    const ema5 = calculateEMA(mockCandles, 5);
    expect(ema5.length).toBe(mockCandles.length - 4);
    expect(ema5[0].time).toBe(mockCandles[4].time);
    // Initial EMA is SMA: 2656
    expect(ema5[0].value).toBe(2656);

    // Next EMA: close is 2662, multiplier is 2/(5+1) = 1/3
    // (2662 - 2656) * (1/3) + 2656 = 2658
    expect(ema5[1].value).toBe(2658);
  });

  it("calculates Bollinger Bands with upper, middle and lower bands", () => {
    const bb = calculateBollingerBands(mockCandles, 20, 2);
    expect(bb.upper.length).toBe(mockCandles.length - 19);
    expect(bb.middle.length).toBe(mockCandles.length - 19);
    expect(bb.lower.length).toBe(mockCandles.length - 19);

    const first = 0;
    expect(bb.upper[first].value).toBeGreaterThan(bb.middle[first].value);
    expect(bb.middle[first].value).toBeGreaterThan(bb.lower[first].value);
  });

  it("calculates ATR with true range and Wilder smoothing", () => {
    const atr14 = calculateATR(mockCandles, 14);
    expect(atr14.length).toBe(mockCandles.length - 14);
    // Each candle has high - low = 10, prevClose to high/low also within 10
    expect(atr14[0].value).toBeCloseTo(10, 1);
  });

  it("gracefully handles empty or edge cases", () => {
    expect(calculateSMA([], 10)).toEqual([]);
    expect(calculateEMA([], 10)).toEqual([]);
    expect(calculateBollingerBands([], 10)).toEqual({ upper: [], middle: [], lower: [] });
    expect(calculateATR([], 10)).toEqual([]);
  });
});
