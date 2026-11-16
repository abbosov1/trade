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
  const seconds = Math.floor(date.getTime() / 1000);
  return seconds as UTCTimestamp;
}

export function formatPrice(price: number, digits = 2): string {
  return price.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function formatUSD(amount: number): string {
  return `$${formatPrice(amount, 2)}`;
}

export function mapCandlesToChart(candles: CandleData[]): {
  candlesticks: ChartCandleItem[];
  volumes: ChartVolumeItem[];
} {
  const candlesticks: ChartCandleItem[] = [];
  const volumes: ChartVolumeItem[] = [];

  // Sort ascending by timestamp to satisfy Lightweight Charts strict monotonic requirement
  const sorted = [...candles].sort(
    (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
  );

  for (const c of sorted) {
    const time = parseCandleTime(c.timestamp);
    candlesticks.push({
      time,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    });

    const isUp = c.close >= c.open;
    volumes.push({
      time,
      value: c.volume || 1,
      color: isUp ? "rgba(16, 185, 129, 0.35)" : "rgba(239, 68, 68, 0.35)",
    });
  }

  return { candlesticks, volumes };
}
