import {
  CandleData,
  DrawingCollectionResponse,
  DrawingItem,
  NewsStatusData,
  QuoteData,
  RegimeMTFData,
  RiskSizingPreviewRequest,
  RiskSizingPreviewResponse,
  Timeframe,
  TradeDecisionCandidate,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api/v1";

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let errorDetail = `HTTP ${res.status}: ${res.statusText}`;
    try {
      const errJson = await res.json();
      if (errJson.detail) {
        errorDetail = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
      }
    } catch {
      // ignore json parse error
    }
    throw new Error(errorDetail);
  }
  return res.json() as Promise<T>;
}

export async function fetchCandles(
  symbol = "XAUUSD",
  timeframe: Timeframe = "M5",
  limit = 100
): Promise<CandleData[]> {
  const url = `${API_BASE}/market/candles?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&limit=${limit}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<CandleData[]>(res);
}

export async function fetchQuote(symbol = "XAUUSD"): Promise<QuoteData> {
  const url = `${API_BASE}/market/quote?symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<QuoteData>(res);
}

export async function fetchDecisionCandidate(symbol = "XAUUSD"): Promise<TradeDecisionCandidate> {
  const url = `${API_BASE}/signals/decision-candidate?symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<TradeDecisionCandidate>(res);
}

export async function fetchRegimeMTF(symbol = "XAUUSD"): Promise<RegimeMTFData> {
  const url = `${API_BASE}/signals/regime-mtf?symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<RegimeMTFData>(res);
}

export async function fetchNewsStatus(symbol = "XAUUSD"): Promise<NewsStatusData> {
  const url = `${API_BASE}/market/news-status?symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<NewsStatusData>(res);
}

export async function previewRiskSizing(
  payload: RiskSizingPreviewRequest,
  token?: string
): Promise<RiskSizingPreviewResponse> {
  const url = `${API_BASE}/risk/preview`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<RiskSizingPreviewResponse>(res);
}

export async function fetchDrawings(
  symbol = "XAUUSD",
  timeframe: Timeframe = "M5",
  token?: string
): Promise<DrawingCollectionResponse> {
  const url = `${API_BASE}/drawings?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(url, { headers });
  return handleResponse<DrawingCollectionResponse>(res);
}

export async function saveDrawings(
  symbol: string,
  timeframe: Timeframe,
  drawings: DrawingItem[],
  token?: string
): Promise<DrawingCollectionResponse> {
  const url = `${API_BASE}/drawings`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({ symbol, timeframe, drawings }),
  });
  return handleResponse<DrawingCollectionResponse>(res);
}

export async function clearDrawings(
  symbol: string,
  timeframe: Timeframe,
  token?: string
): Promise<void> {
  const url = `${API_BASE}/drawings?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}`;
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(url, { method: "DELETE", headers });
  if (!res.ok) {
    throw new Error(`Failed to clear drawings: ${res.statusText}`);
  }
}
