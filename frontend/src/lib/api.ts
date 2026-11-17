import {
  AdminAuditLogData,
  AdminKillSwitchRequest,
  AdminKillSwitchResponse,
  AdminModelItem,
  AdminRiskPolicyData,
  AdminRiskPolicyUpdateRequest,
  AdminSystemHealthData,
  CandleData,
  DrawingCollectionResponse,
  DrawingItem,
  LifecycleState,
  NewsStatusData,
  QuoteData,
  RealtimeEventEnvelope,
  RegimeMTFData,
  RiskSizingPreviewRequest,
  RiskSizingPreviewResponse,
  SignalLifecycleData,
  SignalLifecycleEventData,
  Timeframe,
  TradeDecisionCandidate,
  PaperOrderData,
  SimulatedPositionData,
  FillTrancheData,
  ExecutionAnalyticsData,
  ReconciliationData,
  ForwardFeedHealth,
  ForwardQuoteData,
  ForwardBarData,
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
  limit = 100,
  includeDemo = false
): Promise<CandleData[]> {
  const url = `${API_BASE}/market/candles?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&limit=${limit}${includeDemo ? "&include_demo=true" : ""}`;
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

// -------------------------------------------------------------
// Phase 7: Signal Lifecycle & Admin Control Plane API
// -------------------------------------------------------------

export async function fetchLifecycles(
  state?: LifecycleState,
  symbol?: string,
  limit = 50,
  token?: string
): Promise<SignalLifecycleData[]> {
  const params = new URLSearchParams();
  if (state) params.set("state", state);
  if (symbol) params.set("symbol", symbol);
  if (limit) params.set("limit", String(limit));

  const url = `${API_BASE}/lifecycle?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<SignalLifecycleData[]>(res);
}

export async function fetchLifecycleById(
  id: string,
  token?: string
): Promise<SignalLifecycleData> {
  const url = `${API_BASE}/lifecycle/${encodeURIComponent(id)}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<SignalLifecycleData>(res);
}

export async function fetchLifecycleEvents(
  id: string,
  token?: string
): Promise<SignalLifecycleEventData[]> {
  const url = `${API_BASE}/lifecycle/${encodeURIComponent(id)}/events`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<SignalLifecycleEventData[]>(res);
}

export async function fetchAdminSystemHealth(
  token?: string
): Promise<AdminSystemHealthData> {
  const url = `${API_BASE}/admin/system-health`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<AdminSystemHealthData>(res);
}

export async function postAdminKillSwitch(
  payload: AdminKillSwitchRequest,
  token?: string
): Promise<AdminKillSwitchResponse> {
  const url = `${API_BASE}/admin/killswitch`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<AdminKillSwitchResponse>(res);
}

export async function fetchAdminRiskPolicy(
  token?: string
): Promise<AdminRiskPolicyData> {
  const url = `${API_BASE}/admin/risk-policy`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<AdminRiskPolicyData>(res);
}

export async function updateAdminRiskPolicy(
  payload: AdminRiskPolicyUpdateRequest,
  token?: string
): Promise<AdminRiskPolicyData> {
  const url = `${API_BASE}/admin/risk-policy`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<AdminRiskPolicyData>(res);
}

export async function fetchAdminAuditLogs(
  limit = 50,
  action?: string,
  token?: string
): Promise<AdminAuditLogData[]> {
  const params = new URLSearchParams();
  if (limit) params.set("limit", String(limit));
  if (action) params.set("action", action);

  const url = `${API_BASE}/admin/audit-logs?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<AdminAuditLogData[]>(res);
}

export async function fetchAdminModels(
  token?: string
): Promise<{ models: AdminModelItem[]; count: number; active_inference_count: number }> {
  const url = `${API_BASE}/admin/models`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<{ models: AdminModelItem[]; count: number; active_inference_count: number }>(res);
}

export async function fetchWsTicket(
  token?: string
): Promise<{ ticket: string; expires_in_seconds: number; ticket_type: string }> {
  const url = `${API_BASE}/auth/ws-ticket`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { method: "POST", headers });
  return handleResponse<{ ticket: string; expires_in_seconds: number; ticket_type: string }>(res);
}

export async function fetchReplayEvents(
  streamId: string,
  sinceSequence = 0,
  limit = 100,
  token?: string
): Promise<{ stream_id: string; since_sequence: number; count: number; events: RealtimeEventEnvelope[] }> {
  const params = new URLSearchParams({
    stream_id: streamId,
    since_sequence: String(sinceSequence),
    limit: String(limit),
  });
  const url = `${API_BASE}/ws/replay?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<{ stream_id: string; since_sequence: number; count: number; events: RealtimeEventEnvelope[] }>(res);
}

// Phase 8: Execution API Endpoints
export async function fetchPaperOrders(
  symbol?: string,
  status?: string,
  limit = 50,
  token?: string
): Promise<PaperOrderData[]> {
  const params = new URLSearchParams();
  if (symbol) params.set("symbol", symbol);
  if (status) params.set("status", status);
  params.set("limit", String(limit));

  const url = `${API_BASE}/execution/orders?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<PaperOrderData[]>(res);
}

export async function fetchPaperPositions(
  symbol?: string,
  status = "OPEN",
  token?: string
): Promise<SimulatedPositionData[]> {
  const params = new URLSearchParams();
  if (symbol) params.set("symbol", symbol);
  if (status) params.set("status", status);

  const url = `${API_BASE}/execution/positions?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<SimulatedPositionData[]>(res);
}

export async function fetchOrderFills(
  orderId: string,
  token?: string
): Promise<FillTrancheData[]> {
  const url = `${API_BASE}/execution/orders/${orderId}/fills`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<FillTrancheData[]>(res);
}

export async function fetchExecutionAnalytics(
  token?: string
): Promise<ExecutionAnalyticsData> {
  const url = `${API_BASE}/execution/analytics`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { headers });
  return handleResponse<ExecutionAnalyticsData>(res);
}

export async function triggerReconciliation(
  tripHalt = true,
  token?: string
): Promise<ReconciliationData> {
  const url = `${API_BASE}/execution/reconcile?trip_halt_on_error=${tripHalt}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { method: "POST", headers });
  return handleResponse<ReconciliationData>(res);
}

export async function cancelPaperOrder(
  orderId: string,
  reason = "CANCELLED",
  token?: string
): Promise<PaperOrderData> {
  const url = `${API_BASE}/execution/orders/${orderId}/cancel?reason=${encodeURIComponent(reason)}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url, { method: "POST", headers });
  return handleResponse<PaperOrderData>(res);
}

export async function fetchForwardFeedHealth(): Promise<ForwardFeedHealth> {
  const url = `${API_BASE}/market/forward/health`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<ForwardFeedHealth>(res);
}

export async function fetchForwardQuote(symbol = "XAUUSD"): Promise<ForwardQuoteData> {
  const url = `${API_BASE}/market/forward/quote?symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<ForwardQuoteData>(res);
}

export async function fetchForwardBars(timeframe = "M1", symbol = "XAUUSD"): Promise<ForwardBarData[]> {
  const url = `${API_BASE}/market/forward/bars?timeframe=${encodeURIComponent(timeframe)}&symbol=${encodeURIComponent(symbol)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  return handleResponse<ForwardBarData[]>(res);
}


