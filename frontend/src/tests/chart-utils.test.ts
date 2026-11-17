import { describe, it, expect, vi } from "vitest";
import {
  mapCandlesToChart,
  validateCandleRecord,
  parseCandleTime,
  formatPrice,
  formatUSD,
} from "@/lib/chart-utils";
import { CandleData } from "@/lib/types";

describe("Chart Utils & Data Validation", () => {
  it("formats prices and USD amounts correctly", () => {
    expect(formatPrice(3857.42)).toBe("3,857.42");
    expect(formatUSD(3857.42)).toBe("$3,857.42");
    expect(formatPrice(NaN)).toBe("0.00");
  });

  it("parses ISO timestamps to Unix epoch seconds", () => {
    const iso = "2026-11-17T12:00:00Z";
    const sec = parseCandleTime(iso);
    expect(sec).toBe(1794916800);
  });

  describe("validateCandleRecord", () => {
    const validCandle: CandleData = {
      symbol: "XAUUSD",
      timeframe: "M5",
      timestamp: "2026-11-17T12:00:00Z",
      open: 3850.0,
      high: 3860.0,
      low: 3845.0,
      close: 3855.0,
      volume: 100,
    };

    it("accepts valid OHLC candle", () => {
      expect(validateCandleRecord(validCandle)).toBeNull();
    });

    it("rejects non-finite OHLC values", () => {
      expect(validateCandleRecord({ ...validCandle, open: NaN })).toContain("Non-finite");
      expect(validateCandleRecord({ ...validCandle, high: Infinity })).toContain("Non-finite");
    });

    it("rejects non-positive OHLC values", () => {
      expect(validateCandleRecord({ ...validCandle, close: 0 })).toContain("Non-positive");
      expect(validateCandleRecord({ ...validCandle, low: -10 })).toContain("Non-positive");
    });

    it("rejects High lower than max(Open, Close)", () => {
      // Open=3850, Close=3855, but High=3852 (lower than Close)
      expect(validateCandleRecord({ ...validCandle, high: 3852.0 })).toContain("High (3852) is less than max");
    });

    it("rejects Low higher than min(Open, Close)", () => {
      // Open=3850, Close=3855, but Low=3852 (higher than Open)
      expect(validateCandleRecord({ ...validCandle, low: 3852.0 })).toContain("Low (3852) is greater than min");
    });

    it("rejects High < Low", () => {
      expect(validateCandleRecord({ ...validCandle, high: 3840.0, low: 3860.0 })).not.toBeNull();
    });

    it("rejects invalid timestamp", () => {
      expect(validateCandleRecord({ ...validCandle, timestamp: "invalid-date" })).toContain("Invalid timestamp");
    });
  });

  describe("mapCandlesToChart", () => {
    it("filters out invalid candles and logs warnings", () => {
      const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

      const candles: CandleData[] = [
        {
          symbol: "XAUUSD",
          timeframe: "M5",
          timestamp: "2026-11-17T12:00:00Z",
          open: 3850.0,
          high: 3860.0,
          low: 3845.0,
          close: 3855.0,
          volume: 100,
        },
        {
          symbol: "XAUUSD",
          timeframe: "M5",
          timestamp: "2026-11-17T12:05:00Z",
          open: NaN,
          high: 3860.0,
          low: 3845.0,
          close: 3855.0,
          volume: 50,
        },
      ];

      const { candlesticks, volumes } = mapCandlesToChart(candles);
      expect(candlesticks.length).toBe(1);
      expect(volumes.length).toBe(1);
      expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining("[ChartDataValidation] Rejected invalid candle"));

      warnSpy.mockRestore();
    });

    it("deduplicates identical timestamps deterministically by retaining latest observation", () => {
      const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

      const candles: CandleData[] = [
        {
          symbol: "XAUUSD",
          timeframe: "M5",
          timestamp: "2026-11-17T12:00:00Z",
          open: 3850.0,
          high: 3860.0,
          low: 3845.0,
          close: 3855.0,
          volume: 100,
        },
        // Duplicate timestamp with updated close
        {
          symbol: "XAUUSD",
          timeframe: "M5",
          timestamp: "2026-11-17T12:00:00Z",
          open: 3850.0,
          high: 3865.0,
          low: 3845.0,
          close: 3862.0,
          volume: 120,
        },
        {
          symbol: "XAUUSD",
          timeframe: "M5",
          timestamp: "2026-11-17T12:05:00Z",
          open: 3862.0,
          high: 3870.0,
          low: 3860.0,
          close: 3868.0,
          volume: 90,
        },
      ];

      const { candlesticks, volumes } = mapCandlesToChart(candles);
      // Only 2 unique timestamps
      expect(candlesticks.length).toBe(2);
      expect(volumes.length).toBe(2);

      // Latest observation retained for first interval
      expect(candlesticks[0].high).toBe(3865.0);
      expect(candlesticks[0].close).toBe(3862.0);
      expect(volumes[0].value).toBe(120);

      // Strictly ascending order
      expect(candlesticks[1].time).toBeGreaterThan(candlesticks[0].time);
      expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining("[ChartDataDeduplication] Duplicate timestamp conflict"));

      warnSpy.mockRestore();
    });

    it("returns empty arrays when given empty input", () => {
      const { candlesticks, volumes } = mapCandlesToChart([]);
      expect(candlesticks).toEqual([]);
      expect(volumes).toEqual([]);
    });
  });
});
