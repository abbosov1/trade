import { ChartCandleItem } from "./chart-utils";
import { DrawingItem, DrawingType, Timeframe } from "./types";

export const FIBONACCI_RATIOS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0] as const;

export const TIMEFRAME_SECONDS: Record<Timeframe, number> = {
  M1: 60,
  M5: 300,
  M15: 900,
  M30: 1800,
  H1: 3600,
  H4: 14400,
  D1: 86400,
};

export function roundXauPrice(price: number): number {
  if (!Number.isFinite(price)) return 0;
  return Math.round(price * 1000) / 1000;
}

export function normalizeTimestampSec(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isFinite(raw)) {
    return raw > 1e12 ? Math.floor(raw / 1000) : Math.floor(raw);
  }
  if (typeof raw === "string" && raw.trim().length > 0) {
    const asNum = Number(raw);
    if (Number.isFinite(asNum)) {
      return asNum > 1e12 ? Math.floor(asNum / 1000) : Math.floor(asNum);
    }
    const ms = Date.parse(raw);
    if (Number.isFinite(ms)) return Math.floor(ms / 1000);
  }
  return null;
}

export interface FibonacciLevel {
  ratio: number;
  label: string;
  price: number;
}

export function computeFibonacciLevels(price1: number, price2: number): FibonacciLevel[] {
  const diff = price2 - price1;
  return FIBONACCI_RATIOS.map((ratio) => ({
    ratio,
    label: `${(ratio * 100).toFixed(1)}%`,
    // Standard TradingView convention: 0% at p2 (end/swing), 100% at p1 (origin)
    price: roundXauPrice(price2 - diff * ratio),
  }));
}

export interface PriceRangeMetrics {
  deltaPrice: number;
  deltaPercent: number;
  points: number;
  direction: "up" | "down" | "flat";
}

export function computePriceRangeMetrics(price1: number, price2: number): PriceRangeMetrics {
  const deltaPrice = roundXauPrice(price2 - price1);
  const deltaPercent = price1 > 0 ? (deltaPrice / price1) * 100 : 0;
  const points = Math.round(deltaPrice * 100); // 0.01 USD = 1 gold pip/point
  const direction = deltaPrice > 0 ? "up" : deltaPrice < 0 ? "down" : "flat";
  return { deltaPrice, deltaPercent, points, direction };
}

export interface TimeRangeMetrics {
  deltaSeconds: number;
  formattedDuration: string;
  barCount: number;
}

export function computeTimeRangeMetrics(
  time1Sec: number,
  time2Sec: number,
  timeframe: Timeframe
): TimeRangeMetrics {
  const deltaSeconds = Math.abs(Math.round(time2Sec - time1Sec));
  const tfSec = TIMEFRAME_SECONDS[timeframe] || 300;
  const barCount = Math.max(0, Math.round(deltaSeconds / tfSec));

  const days = Math.floor(deltaSeconds / 86400);
  const hours = Math.floor((deltaSeconds % 86400) / 3600);
  const mins = Math.floor((deltaSeconds % 3600) / 60);

  let formattedDuration = "0m";
  if (days > 0) {
    formattedDuration = `${days}d ${hours}h`;
  } else if (hours > 0) {
    formattedDuration = mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
  } else {
    formattedDuration = `${mins}m`;
  }

  return { deltaSeconds, formattedDuration, barCount };
}

/**
 * Projects a canonical UTC timestamp (seconds) to chart canvas X coordinate.
 * Survives zoom, pan, and timeframe changes by interpolating between bracketing bars
 * or extrapolating smoothly beyond visible candle boundaries.
 */
export function projectTimeToX(
  timeSec: number,
  candles: ChartCandleItem[],
  timeToCoordinate: (t: number) => number | null
): number | null {
  if (!Number.isFinite(timeSec)) return null;

  // 1. Direct exact hit from chart API
  const direct = timeToCoordinate(timeSec);
  if (direct !== null && Number.isFinite(direct)) {
    return direct;
  }

  if (!candles || candles.length < 2) return null;

  const firstTime = Number(candles[0].time);
  const lastTime = Number(candles[candles.length - 1].time);

  // 2. Left extrapolation
  if (timeSec < firstTime) {
    const x0 = timeToCoordinate(firstTime);
    const x1 = timeToCoordinate(Number(candles[1].time));
    const dt = Number(candles[1].time) - firstTime;
    if (x0 !== null && x1 !== null && dt > 0) {
      const pxPerSec = (x1 - x0) / dt;
      return x0 + (timeSec - firstTime) * pxPerSec;
    }
    return null;
  }

  // 3. Right extrapolation
  if (timeSec > lastTime) {
    const prevIdx = candles.length - 2;
    const tPrev = Number(candles[prevIdx].time);
    const xPrev = timeToCoordinate(tPrev);
    const xLast = timeToCoordinate(lastTime);
    const dt = lastTime - tPrev;
    if (xPrev !== null && xLast !== null && dt > 0) {
      const pxPerSec = (xLast - xPrev) / dt;
      return xLast + (timeSec - lastTime) * pxPerSec;
    }
    return null;
  }

  // 4. Binary search bracketing candles for exact piecewise interpolation
  let lo = 0;
  let hi = candles.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (Number(candles[mid].time) <= timeSec) {
      lo = mid;
    } else {
      hi = mid;
    }
  }

  const tLo = Number(candles[lo].time);
  const tHi = Number(candles[hi].time);
  const xLo = timeToCoordinate(tLo);
  const xHi = timeToCoordinate(tHi);

  if (xLo !== null && xHi !== null && tHi > tLo) {
    const frac = (timeSec - tLo) / (tHi - tLo);
    return xLo + frac * (xHi - xLo);
  }

  return xLo ?? xHi;
}

/**
 * Inverse projection: converts canvas X pixel coordinate to canonical UTC unix seconds.
 * Supports clicking in right-side whitespace or between bars smoothly.
 */
export function unprojectXToTime(
  x: number,
  candles: ChartCandleItem[],
  coordinateToTime: (px: number) => number | null,
  timeToCoordinate: (t: number) => number | null
): number | null {
  if (!Number.isFinite(x)) return null;

  const direct = coordinateToTime(x);
  if (direct !== null && Number.isFinite(Number(direct))) {
    return Math.round(Number(direct));
  }

  if (!candles || candles.length < 2) return null;

  // Fallback linear extrapolation from the last two bars (handles future whitespace right of last bar)
  const lastIdx = candles.length - 1;
  const tLast = Number(candles[lastIdx].time);
  const tPrev = Number(candles[lastIdx - 1].time);
  const xLast = timeToCoordinate(tLast);
  const xPrev = timeToCoordinate(tPrev);

  if (xLast !== null && xPrev !== null && Math.abs(xLast - xPrev) > 0.001) {
    const secPerPx = (tLast - tPrev) / (xLast - xPrev);
    return Math.round(tLast + (x - xLast) * secPerPx);
  }

  return tLast;
}

/**
 * Computes the endpoint of an extended ray starting at (x1, y1) through (x2, y2)
 * clipped cleanly to the SVG viewport bounds.
 */
export function computeExtendedRayEndpoint(
  x1: number,
  y1: number,
  x2: number,
  y2: number,
  width: number,
  height: number
): { x: number; y: number } {
  const dx = x2 - x1;
  const dy = y2 - y1;
  if (Math.abs(dx) < 0.0001 && Math.abs(dy) < 0.0001) {
    return { x: width, y: y1 };
  }

  const maxDist = Math.hypot(width, height) * 2.5;
  const len = Math.hypot(dx, dy);
  const ux = dx / len;
  const uy = dy / len;

  return {
    x: x1 + ux * maxDist,
    y: y1 + uy * maxDist,
  };
}

/**
 * Translates a drawing by (deltaTimeSec, deltaPrice) preserving canonical UTC & 3-decimal precision.
 */
export function translateDrawing(
  drawing: DrawingItem,
  deltaTimeSec: number,
  deltaPrice: number
): DrawingItem {
  const c = { ...drawing.coordinates };

  if (drawing.type === "horizontal_line") {
    const p = Number(c.price);
    if (Number.isFinite(p)) c.price = roundXauPrice(p + deltaPrice);
  } else if (drawing.type === "vertical_line") {
    const t = normalizeTimestampSec(c.time);
    if (t !== null) c.time = Math.round(t + deltaTimeSec);
  } else if (drawing.type === "text_note") {
    const t = normalizeTimestampSec(c.time);
    const p = Number(c.price);
    if (t !== null) c.time = Math.round(t + deltaTimeSec);
    if (Number.isFinite(p)) c.price = roundXauPrice(p + deltaPrice);
  } else {
    // 2-point drawings: trendline, ray, rectangle, fibonacci, price_range, time_range
    const t1 = normalizeTimestampSec(c.time1);
    const t2 = normalizeTimestampSec(c.time2);
    const p1 = Number(c.price1);
    const p2 = Number(c.price2);
    if (t1 !== null) c.time1 = Math.round(t1 + deltaTimeSec);
    if (t2 !== null) c.time2 = Math.round(t2 + deltaTimeSec);
    if (Number.isFinite(p1)) c.price1 = roundXauPrice(p1 + deltaPrice);
    if (Number.isFinite(p2)) c.price2 = roundXauPrice(p2 + deltaPrice);
  }

  return {
    ...drawing,
    coordinates: c,
    updated_at: new Date().toISOString(),
  };
}

/**
 * Resizes or repositions an anchor handle ('p1' or 'p2') on a drawing.
 */
export function resizeDrawingHandle(
  drawing: DrawingItem,
  handle: "p1" | "p2",
  newTimeSec: number,
  newPrice: number
): DrawingItem {
  const c = { ...drawing.coordinates };
  const roundedPrice = roundXauPrice(newPrice);
  const roundedTime = Math.round(newTimeSec);

  if (drawing.type === "horizontal_line") {
    c.price = roundedPrice;
  } else if (drawing.type === "vertical_line") {
    c.time = roundedTime;
  } else if (drawing.type === "text_note") {
    c.time = roundedTime;
    c.price = roundedPrice;
  } else if (handle === "p1") {
    c.time1 = roundedTime;
    c.price1 = roundedPrice;
  } else {
    c.time2 = roundedTime;
    c.price2 = roundedPrice;
  }

  return {
    ...drawing,
    coordinates: c,
    updated_at: new Date().toISOString(),
  };
}

export function isSingleClickTool(type: DrawingType): boolean {
  return type === "horizontal_line" || type === "vertical_line" || type === "text_note";
}

// -------------------------------------------------------------
// Immutable Undo / Redo History Engine
// -------------------------------------------------------------

export interface DrawingHistoryState {
  past: DrawingItem[][];
  present: DrawingItem[];
  future: DrawingItem[][];
}

const MAX_HISTORY_DEPTH = 50;

export function createDrawingHistory(initial: DrawingItem[] = []): DrawingHistoryState {
  return { past: [], present: initial, future: [] };
}

export function pushDrawingHistory(
  state: DrawingHistoryState,
  nextPresent: DrawingItem[]
): DrawingHistoryState {
  const past = [...state.past, state.present].slice(-MAX_HISTORY_DEPTH);
  return {
    past,
    present: nextPresent,
    future: [],
  };
}

export function undoDrawingHistory(state: DrawingHistoryState): DrawingHistoryState {
  if (state.past.length === 0) return state;
  const previous = state.past[state.past.length - 1];
  const newPast = state.past.slice(0, -1);
  return {
    past: newPast,
    present: previous,
    future: [state.present, ...state.future].slice(0, MAX_HISTORY_DEPTH),
  };
}

export function redoDrawingHistory(state: DrawingHistoryState): DrawingHistoryState {
  if (state.future.length === 0) return state;
  const next = state.future[0];
  const newFuture = state.future.slice(1);
  return {
    past: [...state.past, state.present].slice(-MAX_HISTORY_DEPTH),
    present: next,
    future: newFuture,
  };
}

// -------------------------------------------------------------
// LocalStorage Symbol-Scoped Drawing Persistence
// -------------------------------------------------------------

const DRAWINGS_STORAGE_PREFIX = "quant_drawings_v2:";

export function loadLocalDrawings(symbol: string): DrawingItem[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(`${DRAWINGS_STORAGE_PREFIX}${symbol.toUpperCase()}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveLocalDrawings(symbol: string, drawings: DrawingItem[]): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      `${DRAWINGS_STORAGE_PREFIX}${symbol.toUpperCase()}`,
      JSON.stringify(drawings)
    );
  } catch {
    // ignore storage quota errors
  }
}
