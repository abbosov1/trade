import { UTCTimestamp } from "lightweight-charts";
import { ChartCandleItem } from "./chart-utils";

export interface LinePoint {
  time: UTCTimestamp;
  value: number;
}

export interface BollingerBandsResult {
  upper: LinePoint[];
  middle: LinePoint[];
  lower: LinePoint[];
}

/**
 * Calculates Simple Moving Average (SMA) for an array of chart candles.
 * @param data Array of chart candle items sorted chronologically.
 * @param period Lookback window size (e.g. 20, 50, 200).
 */
export function calculateSMA(data: ChartCandleItem[], period: number): LinePoint[] {
  if (!data || data.length < period || period <= 0) return [];

  const result: LinePoint[] = [];
  let sum = 0;

  for (let i = 0; i < data.length; i++) {
    sum += data[i].close;
    if (i >= period) {
      sum -= data[i - period].close;
    }
    if (i >= period - 1) {
      const avg = sum / period;
      result.push({
        time: data[i].time,
        value: Number(avg.toFixed(3)),
      });
    }
  }

  return result;
}

/**
 * Calculates Exponential Moving Average (EMA) for an array of chart candles.
 * @param data Array of chart candle items sorted chronologically.
 * @param period Lookback window size (e.g. 9, 21).
 */
export function calculateEMA(data: ChartCandleItem[], period: number): LinePoint[] {
  if (!data || data.length < period || period <= 0) return [];

  const result: LinePoint[] = [];
  const multiplier = 2 / (period + 1);

  // Initialize with SMA of first 'period' elements
  let sum = 0;
  for (let i = 0; i < period; i++) {
    sum += data[i].close;
  }
  let prevEMA = sum / period;
  result.push({
    time: data[period - 1].time,
    value: Number(prevEMA.toFixed(3)),
  });

  // Calculate subsequent EMA values
  for (let i = period; i < data.length; i++) {
    const currentPrice = data[i].close;
    const currentEMA = (currentPrice - prevEMA) * multiplier + prevEMA;
    result.push({
      time: data[i].time,
      value: Number(currentEMA.toFixed(3)),
    });
    prevEMA = currentEMA;
  }

  return result;
}

/**
 * Calculates Bollinger Bands (Upper, Middle, Lower).
 * Standard parameters: period = 20, multiplier = 2.0.
 */
export function calculateBollingerBands(
  data: ChartCandleItem[],
  period: number = 20,
  multiplier: number = 2.0
): BollingerBandsResult {
  const empty: BollingerBandsResult = { upper: [], middle: [], lower: [] };
  if (!data || data.length < period || period <= 0) return empty;

  const upper: LinePoint[] = [];
  const middle: LinePoint[] = [];
  const lower: LinePoint[] = [];

  for (let i = period - 1; i < data.length; i++) {
    // Window slice
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) {
      sum += data[j].close;
    }
    const sma = sum / period;

    // Variance & StdDev
    let varianceSum = 0;
    for (let j = i - period + 1; j <= i; j++) {
      const diff = data[j].close - sma;
      varianceSum += diff * diff;
    }
    const stdDev = Math.sqrt(varianceSum / period);

    const time = data[i].time;
    const upperVal = sma + multiplier * stdDev;
    const lowerVal = sma - multiplier * stdDev;

    upper.push({ time, value: Number(upperVal.toFixed(3)) });
    middle.push({ time, value: Number(sma.toFixed(3)) });
    lower.push({ time, value: Number(lowerVal.toFixed(3)) });
  }

  return { upper, middle, lower };
}

/**
 * Calculates Average True Range (ATR) with Wilder's smoothing.
 * @param data Array of chart candle items sorted chronologically.
 * @param period Lookback window size (standard: 14).
 */
export function calculateATR(data: ChartCandleItem[], period: number = 14): LinePoint[] {
  if (!data || data.length <= period || period <= 0) return [];

  const trs: number[] = [];

  // Calculate True Range (TR) for each candle starting at index 1
  for (let i = 1; i < data.length; i++) {
    const high = data[i].high;
    const low = data[i].low;
    const prevClose = data[i - 1].close;

    const tr = Math.max(
      high - low,
      Math.abs(high - prevClose),
      Math.abs(low - prevClose)
    );
    trs.push(tr);
  }

  if (trs.length < period) return [];

  const result: LinePoint[] = [];

  // Initial ATR is simple average of first 'period' TRs
  let sumTR = 0;
  for (let i = 0; i < period; i++) {
    sumTR += trs[i];
  }
  let currentATR = sumTR / period;

  // The first ATR corresponds to data[period] candle
  result.push({
    time: data[period].time,
    value: Number(currentATR.toFixed(3)),
  });

  // Wilder's smoothing: ATR_t = (ATR_{t-1} * (period - 1) + TR_t) / period
  for (let i = period; i < trs.length; i++) {
    currentATR = (currentATR * (period - 1) + trs[i]) / period;
    result.push({
      time: data[i + 1].time,
      value: Number(currentATR.toFixed(3)),
    });
  }

  return result;
}
