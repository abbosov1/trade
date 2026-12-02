import {
  AdminAuditLogData,
  AdminKillSwitchRequest,
  AdminKillSwitchResponse,
  AdminModelItem,
  AdminRiskPolicyData,
  AdminRiskPolicyUpdateRequest,
  AdminSystemHealthData,
  AuthTokenResponse,
  AuthUserData,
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
  DailyRiskMonitorData,
  CircuitBreakerResetResponse,
  TradingDayBoundaryResponse,
  DispatchPaperOrderPayload,
  ModifyPositionPayload,
  ClosePositionPayload,
  ClosePositionResponse,
  EmergencyFlattenPayload,
  EmergencyFlattenResponse,
  TradeSettlementData,
  PaperFlattenAuditData,
  DatasetCatalogEntryData,
  CostModelProfileData,
  ExperimentRecordData,
  ExperimentRevisionData,
  ExperimentCreatePayload,
  ExperimentCompareResponse,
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

// -------------------------------------------------------------
// Phase 15.3: Risk Management Engine & Paper Execution API
// -------------------------------------------------------------

function getOptionalStoredToken(explicitToken?: string): string | undefined {
  if (explicitToken) return explicitToken;
  if (typeof window !== "undefined") {
    return window.localStorage.getItem("auth_token") || undefined;
  }
  return undefined;
}

export async function fetchDailyRiskMonitor(
  boundaryHourUtc = 0,
  boundaryMinuteUtc = 0,
  token?: string
): Promise<DailyRiskMonitorData> {
  const params = new URLSearchParams({
    boundary_hour_utc: String(boundaryHourUtc),
    boundary_minute_utc: String(boundaryMinuteUtc),
  });
  const url = `${API_BASE}/risk/monitor?${params.toString()}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, { headers });
  return handleResponse<DailyRiskMonitorData>(res);
}

export async function resetCircuitBreaker(
  reason: string,
  confirmReset: boolean,
  token?: string
): Promise<CircuitBreakerResetResponse> {
  const url = `${API_BASE}/risk/circuit-breaker/reset`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({ reason, confirm_reset: confirmReset }),
  });
  return handleResponse<CircuitBreakerResetResponse>(res);
}

export async function updateTradingDayBoundary(
  boundaryHourUtc: number,
  boundaryMinuteUtc = 0,
  token?: string
): Promise<TradingDayBoundaryResponse> {
  const url = `${API_BASE}/risk/day-boundary`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "PUT",
    headers,
    body: JSON.stringify({
      boundary_hour_utc: boundaryHourUtc,
      boundary_minute_utc: boundaryMinuteUtc,
    }),
  });
  return handleResponse<TradingDayBoundaryResponse>(res);
}

export async function dispatchPaperOrder(
  payload: DispatchPaperOrderPayload,
  token?: string
): Promise<PaperOrderData> {
  const url = `${API_BASE}/execution/orders`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<PaperOrderData>(res);
}

export async function modifyPaperPosition(
  positionId: string,
  payload: ModifyPositionPayload,
  token?: string
): Promise<SimulatedPositionData> {
  const url = `${API_BASE}/execution/positions/${encodeURIComponent(positionId)}`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "PATCH",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<SimulatedPositionData>(res);
}

export async function closePaperPosition(
  positionId: string,
  payload: ClosePositionPayload,
  token?: string
): Promise<ClosePositionResponse> {
  const url = `${API_BASE}/execution/positions/${encodeURIComponent(positionId)}/close`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<ClosePositionResponse>(res);
}

export async function emergencyFlattenAllPaper(
  payload: EmergencyFlattenPayload,
  token?: string
): Promise<EmergencyFlattenResponse> {
  const url = `${API_BASE}/execution/flatten-all`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<EmergencyFlattenResponse>(res);
}

export async function fetchTradeSettlements(
  limit = 50,
  token?: string
): Promise<TradeSettlementData[]> {
  const url = `${API_BASE}/execution/settlements?limit=${limit}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, { headers });
  return handleResponse<TradeSettlementData[]>(res);
}

export async function fetchFlattenAudits(
  limit = 20,
  token?: string
): Promise<PaperFlattenAuditData[]> {
  const url = `${API_BASE}/execution/flatten-audits?limit=${limit}`;
  const headers: Record<string, string> = { Accept: "application/json" };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(url, { headers });
  return handleResponse<PaperFlattenAuditData[]>(res);
}

// -------------------------------------------------------------
// Phase 15.4.3: Institutional Quantitative Experiment Management
// -------------------------------------------------------------

export async function fetchAllowlistedDatasets(): Promise<DatasetCatalogEntryData[]> {
  const res = await fetch(`${API_BASE}/experiments/catalog/datasets`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<DatasetCatalogEntryData[]>(res);
}

export async function fetchApprovedCostModels(): Promise<CostModelProfileData[]> {
  const res = await fetch(`${API_BASE}/experiments/catalog/cost-models`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<CostModelProfileData[]>(res);
}

export async function fetchExperiments(
  statusFilter?: string,
  limit = 100
): Promise<ExperimentRecordData[]> {
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  if (statusFilter && statusFilter !== "ALL") {
    params.set("status", statusFilter);
  }
  const res = await fetch(`${API_BASE}/experiments?${params.toString()}`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<ExperimentRecordData[]>(res);
}

export async function fetchExperimentDetail(
  experimentId: string
): Promise<ExperimentRecordData> {
  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}`,
    { headers: { Accept: "application/json" } }
  );
  return handleResponse<ExperimentRecordData>(res);
}

export async function fetchExperimentHistory(
  experimentId: string
): Promise<ExperimentRevisionData[]> {
  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}/history`,
    { headers: { Accept: "application/json" } }
  );
  return handleResponse<ExperimentRevisionData[]>(res);
}

export async function createExperiment(
  payload: ExperimentCreatePayload,
  token?: string
): Promise<ExperimentRecordData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(`${API_BASE}/experiments`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<ExperimentRecordData>(res);
}

export async function updateExperiment(
  experimentId: string,
  payload: Partial<ExperimentCreatePayload>,
  token?: string
): Promise<ExperimentRecordData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}`,
    {
      method: "PATCH",
      headers,
      body: JSON.stringify(payload),
    }
  );
  return handleResponse<ExperimentRecordData>(res);
}

export async function cloneExperiment(
  experimentId: string,
  newName?: string,
  token?: string
): Promise<ExperimentRecordData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}/clone`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ new_name: newName || undefined }),
    }
  );
  return handleResponse<ExperimentRecordData>(res);
}

export async function transitionExperimentStatus(
  experimentId: string,
  targetStatus: string,
  reason?: string,
  token?: string
): Promise<ExperimentRecordData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}/transition`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ target_status: targetStatus, reason }),
    }
  );
  return handleResponse<ExperimentRecordData>(res);
}

export async function archiveExperiment(
  experimentId: string,
  reason?: string,
  token?: string
): Promise<ExperimentRecordData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}/archive`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ reason: reason || "Archived from Research Desk" }),
    }
  );
  return handleResponse<ExperimentRecordData>(res);
}

export async function compareExperiments(
  experimentIds: string[]
): Promise<ExperimentCompareResponse> {
  const res = await fetch(`${API_BASE}/experiments/compare`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ experiment_ids: experimentIds }),
  });
  return handleResponse<ExperimentCompareResponse>(res);
}

// ---------------------------------------------------------------------------
// Phase 15.4.4 — Institutional Walk-Forward Validation & Leakage Prevention
// ---------------------------------------------------------------------------

import type {
  ExperimentWorkflowDossierData,
  MLAlgorithmsCatalogResponse,
  MLFeatureAuditSyntheticResponse,
  MLFeatureRegistryResponse,
  MLLabelArchitectureData,
  MLModelSpecCreatePayload,
  MLModelSpecificationData,
  ValidationPlanCreatePayload,
  ValidationPlanData,
  ValidationPlanPreviewPayload,
  ValidationPlanPreviewResponse,
} from "./types";

export async function fetchExperimentWorkflowDossier(
  experimentId: string
): Promise<ExperimentWorkflowDossierData> {
  const res = await fetch(
    `${API_BASE}/experiments/${encodeURIComponent(experimentId)}/workflow`,
    { headers: { Accept: "application/json" } }
  );
  return handleResponse<ExperimentWorkflowDossierData>(res);
}

export async function fetchValidationPlans(
  experimentId?: string,
  status?: string,
  limit = 100
): Promise<ValidationPlanData[]> {
  const params = new URLSearchParams();
  if (experimentId) params.set("experiment_id", experimentId);
  if (status) params.set("status", status);
  params.set("limit", String(limit));
  const res = await fetch(`${API_BASE}/validation/plans?${params.toString()}`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<ValidationPlanData[]>(res);
}

export async function fetchValidationPlanDetail(
  planId: string
): Promise<ValidationPlanData> {
  const res = await fetch(
    `${API_BASE}/validation/plans/${encodeURIComponent(planId)}`,
    { headers: { Accept: "application/json" } }
  );
  return handleResponse<ValidationPlanData>(res);
}

export async function previewSyntheticValidationPlan(
  payload: ValidationPlanPreviewPayload
): Promise<ValidationPlanPreviewResponse> {
  const res = await fetch(`${API_BASE}/validation/plans/preview-synthetic`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });
  return handleResponse<ValidationPlanPreviewResponse>(res);
}

export async function createValidationPlan(
  payload: ValidationPlanCreatePayload,
  token?: string
): Promise<ValidationPlanData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(`${API_BASE}/validation/plans`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<ValidationPlanData>(res);
}

export async function completeValidationPlan(
  planId: string,
  executionEvidence: Record<string, unknown>,
  notes?: string,
  token?: string
): Promise<ValidationPlanData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(
    `${API_BASE}/validation/plans/${encodeURIComponent(planId)}/complete`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ execution_evidence: executionEvidence, notes }),
    }
  );
  return handleResponse<ValidationPlanData>(res);
}

// ---------------------------------------------------------------------------
// Phase 16.0 — XAU/USD ML Research Infrastructure
// ---------------------------------------------------------------------------

export async function fetchMLFeatures(
  category?: string
): Promise<MLFeatureRegistryResponse> {
  const qs = category ? `?category=${encodeURIComponent(category)}` : "";
  const res = await fetch(`${API_BASE}/ml-research/features${qs}`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<MLFeatureRegistryResponse>(res);
}

export async function fetchMLLabelArchitectures(): Promise<{
  supported_architectures: MLLabelArchitectureData[];
}> {
  const res = await fetch(`${API_BASE}/ml-research/labels`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<{ supported_architectures: MLLabelArchitectureData[] }>(res);
}

export async function fetchMLAlgorithmsCatalog(): Promise<MLAlgorithmsCatalogResponse> {
  const res = await fetch(`${API_BASE}/ml-research/algorithms`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<MLAlgorithmsCatalogResponse>(res);
}

export async function auditSyntheticMLFeatureCausality(payload: {
  num_bars?: number;
  feature_columns?: string[];
  inject_non_causal_lookahead?: boolean;
}): Promise<MLFeatureAuditSyntheticResponse> {
  const res = await fetch(`${API_BASE}/ml-research/features/audit-synthetic`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });
  return handleResponse<MLFeatureAuditSyntheticResponse>(res);
}

export async function fetchMLModelSpecifications(
  experimentId?: string,
  limit = 100
): Promise<MLModelSpecificationData[]> {
  const params = new URLSearchParams();
  if (experimentId) params.set("experiment_id", experimentId);
  params.set("limit", String(limit));
  const res = await fetch(`${API_BASE}/ml-research/models?${params.toString()}`, {
    headers: { Accept: "application/json" },
  });
  return handleResponse<MLModelSpecificationData[]>(res);
}

export async function createMLModelSpecification(
  payload: MLModelSpecCreatePayload,
  token?: string
): Promise<MLModelSpecificationData> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(`${API_BASE}/ml-research/models`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  return handleResponse<MLModelSpecificationData>(res);
}

// -------------------------------------------------------------
// Phase 16.2.4.2: User-Facing Session Authentication Client
// -------------------------------------------------------------

export async function loginWithCredentials(
  email: string,
  password: string
): Promise<AuthTokenResponse> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ email, password }),
  });
  return handleResponse<AuthTokenResponse>(res);
}

export async function registerAccount(
  email: string,
  password: string
): Promise<AuthUserData> {
  const res = await fetch(`${API_BASE}/auth/register`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify({ email, password }),
  });
  return handleResponse<AuthUserData>(res);
}

export async function fetchCurrentUser(token?: string): Promise<AuthUserData> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const resolved = getOptionalStoredToken(token);
  if (resolved) headers["Authorization"] = `Bearer ${resolved}`;

  const res = await fetch(`${API_BASE}/auth/me`, { headers });
  return handleResponse<AuthUserData>(res);
}




