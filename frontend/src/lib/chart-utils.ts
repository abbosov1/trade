import { UTCTimestamp } from "lightweight-charts";
import { CandleData } from "./types";

export interface ChartCandleItem {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface ChartVolumeItem {
  time: UTCTimestamp;
  value: number;
  color: string;
}

export function parseCandleTime(isoString: string): UTCTimestamp {
  const date = new Date(isoString);
  const ms = date.getTime();
  if (isNaN(ms)) {
    throw new Error(`Invalid ISO timestamp string: ${isoString}`);
  }
  const seconds = Math.floor(ms / 1000);
  return seconds as UTCTimestamp;
}

export function formatPrice(price: number, digits = 2): string {
  if (!Number.isFinite(price)) return "0.00";
  return price.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function formatUSD(amount: number): string {
  return `$${formatPrice(amount, 2)}`;
}

/**
 * Validates candle OHLC geometry and finite values.
 * Returns null if valid, or a descriptive reason if invalid.
 */
export function validateCandleRecord(candle: CandleData): string | null {
  if (!candle) return "Candle is null or undefined";

  const { open, high, low, close } = candle;

  // 1. Finite numbers check
  if (
    !Number.isFinite(open) ||
    !Number.isFinite(high) ||
    !Number.isFinite(low) ||
    !Number.isFinite(close)
  ) {
    return `Non-finite OHLC values: O=${open}, H=${high}, L=${low}, C=${close}`;
  }

  // 2. Strictly positive prices
  if (open <= 0 || high <= 0 || low <= 0 || close <= 0) {
    return `Non-positive OHLC values: O=${open}, H=${high}, L=${low}, C=${close}`;
  }

  // 3. High >= max(Open, Close) and Low <= min(Open, Close)
  const maxOC = Math.max(open, close);
  const minOC = Math.min(open, close);

  if (high < maxOC - 1e-4) {
    return `High (${high}) is less than max(Open, Close) (${maxOC})`;
  }

  if (low > minOC + 1e-4) {
    return `Low (${low}) is greater than min(Open, Close) (${minOC})`;
  }

  if (high < low) {
    return `High (${high}) is lower than Low (${low})`;
  }

  // 4. Timestamp validity
  try {
    const t = parseCandleTime(candle.timestamp);
    if (t <= 0) return `Invalid timestamp second: ${t}`;
  } catch (err: any) {
    return `Invalid timestamp: ${err.message}`;
  }

  return null;
}

/**
 * Maps raw CandleData array to Lightweight Charts format.
 * Enforces non-negotiable OHLC invariants, strict monotonic ascending timestamps,
 * and deterministic duplicate timestamp resolution.
 */
export function mapCandlesToChart(candles: CandleData[]): {
  candlesticks: ChartCandleItem[];
  volumes: ChartVolumeItem[];
} {
  if (!candles || candles.length === 0) {
    return { candlesticks: [], volumes: [] };
  }

  // 1. Filter out invalid records with warnings
  const validCandles: CandleData[] = [];
  for (const c of candles) {
    const invalidReason = validateCandleRecord(c);
    if (invalidReason) {
      console.warn(`[ChartDataValidation] Rejected invalid candle at ${c?.timestamp}: ${invalidReason}`);
      continue;
    }
    validCandles.push(c);
  }

  // 2. Sort chronologically by UTC timestamp
  const sorted = [...validCandles].sort(
    (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
  );

  const candlesticks: ChartCandleItem[] = [];
  const volumes: ChartVolumeItem[] = [];

  // 3. Deduplicate and enforce strictly ascending monotonic order (t_i > t_{i-1})
  for (const c of sorted) {
    const time = parseCandleTime(c.timestamp);
    const isUp = c.close >= c.open;
    const vol = Number.isFinite(c.volume) && (c.volume || 0) > 0 ? (c.volume as number) : 1;

    const candleItem: ChartCandleItem = {
      time,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    };

    const volumeItem: ChartVolumeItem = {
      time,
      value: vol,
      color: isUp ? "rgba(16, 185, 129, 0.35)" : "rgba(239, 68, 68, 0.35)",
    };

    if (candlesticks.length > 0) {
      const lastIndex = candlesticks.length - 1;
      const lastTime = candlesticks[lastIndex].time;

      if (time === lastTime) {
        // Duplicate timestamp conflict: deterministically retain latest observation
        console.warn(
          `[ChartDataDeduplication] Duplicate timestamp conflict at ${c.timestamp} (${time}s). Retaining latest observation.`
        );
        candlesticks[lastIndex] = candleItem;
        volumes[lastIndex] = volumeItem;
        continue;
      } else if (time < lastTime) {
        // Out-of-order observation: drop to preserve strict monotonicity
        console.warn(
          `[ChartDataDeduplication] Out-of-order timestamp dropped: ${c.timestamp} (${time}s) < last (${lastTime}s).`
        );
        continue;
      }
    }

    candlesticks.push(candleItem);
    volumes.push(volumeItem);
  }

  return { candlesticks, volumes };
}
