export type Timeframe = "M1" | "M5" | "M15" | "H1" | "H4";

export type WebSocketStatus =
  | "CONNECTING"
  | "CONNECTED"
  | "RECONNECTING"
  | "DISCONNECTED"
  | "STALE"
  | "ERROR";

export interface CandleData {
  id?: number;
  symbol: string;
  timeframe: string;
  timestamp: string; // ISO 8601 UTC
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  bid?: number | null;
  ask?: number | null;
  spread?: number | null;
  data_source?: string;
  provenance?: DataProvenance | string;
  execution_eligible?: boolean;
}

export interface QuoteData {
  symbol: string;
  timestamp: string;
  bid: number;
  ask: number;
  spread: number;
  last_price: number;
  session: string;
  provenance?: DataProvenance | string;
  feed_state?: string;
  is_live?: boolean;
  is_available?: boolean;
}

export type DecisionStatus = "APPROVED" | "WAIT" | "REJECTED";
export type TradeDirection = "BUY" | "SELL" | "WAIT";

export interface TradeDecisionCandidate {
  decision_id: string;
  symbol: string;
  decision_timestamp: string;
  decision_status: DecisionStatus;
  direction?: TradeDirection | null;
  rejection_reasons: string[];
  model_probabilities: {
    p_buy?: number;
    p_sell?: number;
    p_wait?: number;
    [key: string]: number | undefined;
  };
  model_provenance: {
    model_version?: string;
    calibration_version?: string;
    feature_version?: string;
    row_id?: number;
    symbol?: string;
    [key: string]: unknown;
  };
  regime_info: {
    trend?: string;
    volatility?: string;
    quality?: string[];
    is_tradeable?: boolean;
    [key: string]: unknown;
  };
  mtf_confirmation: {
    result?: string;
    timeframes?: Record<string, string>;
    [key: string]: unknown;
  };
  news_restriction_status: {
    state?: string;
    is_trading_blocked?: boolean;
    reason?: string;
    [key: string]: unknown;
  };
  spread_surge_status: {
    is_surge_active?: boolean;
    current_spread?: number;
    baseline_spread?: number;
    expansion_ratio?: number;
    [key: string]: unknown;
  };
  barrier_details: {
    direction?: string;
    entry_reference_price?: number;
    take_profit_price?: number;
    stop_loss_price?: number;
    cost_adjusted_reward_to_risk?: number;
    [key: string]: unknown;
  };
  ev_calculation: {
    net_ev_usd_per_oz?: number;
    is_justified?: boolean;
    direction?: string;
    rejection_reason?: string;
    [key: string]: unknown;
  };
  position_sizing: {
    volume_lots?: number;
    effective_risk_fraction?: number;
    is_accepted?: boolean;
    rejection_reason?: string;
    [key: string]: unknown;
  };
  risk_engine_result: {
    is_halted?: boolean;
    drawdown_tier?: string;
    consecutive_losses?: number;
    headroom_sufficient?: boolean;
    [key: string]: unknown;
  };
  instrument_fingerprint: string;
  configuration_fingerprint: string;
  decision_fingerprint: string;
  reservation_reference?: string | null;
  order_reference?: string | null;
  is_approved: boolean;
}

export interface RegimeMTFData {
  symbol: string;
  timestamp: string;
  trend_state: "BULLISH" | "BEARISH" | "NEUTRAL" | "UNCERTAIN";
  volatility_state: "LOW" | "NORMAL" | "EXPANDING" | "EXTREME" | "UNKNOWN";
  market_quality: string[];
  is_tradeable: boolean;
  confirmation_result: "BUY" | "SELL" | "WAIT";
  timeframes: Record<
    string,
    {
      trend: string;
      bars_available: number;
      status: string;
      staleness_seconds?: number;
    }
  >;
  rejection_reasons: string[];
}

export interface UpcomingEconomicEventItem {
  event_id: string;
  event_name: string;
  canonical_event_code: string;
  currency: string;
  scheduled_at_utc: string;
  impact_severity: string;
  event_status: string;
}

export interface NewsStatusData {
  provider_name: string;
  provider_status: "HEALTHY" | "STALE" | "UNAVAILABLE" | "ERROR";
  calendar_freshness_seconds?: number | null;
  blackout_state: string;
  is_trading_blocked: boolean;
  blackout_reason?: string | null;
  is_spread_surge_active: boolean;
  current_spread: number;
  baseline_spread: number;
  expansion_ratio: number;
  upcoming_events: UpcomingEconomicEventItem[];
}

export interface RiskSizingPreviewRequest {
  symbol: string;
  entry_price: number;
  sl_price: number;
  account_equity?: number;
  risk_pct?: number;
}

export interface RiskSizingPreviewResponse {
  is_preview: boolean;
  symbol: string;
  account_equity: number;
  available_margin: number;
  risk_budget_usd: number;
  portfolio_heat_fraction: number;
  stop_distance_usd: number;
  stop_distance_pips: number;
  monetary_risk_per_ounce_usd: number;
  monetary_risk_per_lot_usd: number;
  position_ounces: number;
  recommended_lots: number;
  rounded_lots: number;
  estimated_monetary_loss_at_sl: number;
  required_margin_usd: number;
  instrument_fingerprint: string;
  is_valid: boolean;
  rejection_reason?: string | null;
}

export type DrawingType = "horizontal_line" | "trendline" | "text_note";

export interface DrawingItem {
  id: string;
  type: DrawingType;
  coordinates: Record<string, unknown>;
  style?: Record<string, unknown>;
  text?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface DrawingCollectionResponse {
  id: string;
  user_id: string;
  symbol: string;
  timeframe: string;
  drawings: DrawingItem[];
  created_at: string;
  updated_at: string;
}

// -------------------------------------------------------------
// Phase 7: Signal Lifecycle & Admin Control Plane Types
// -------------------------------------------------------------

export type LifecycleState =
  | "PENDING"
  | "ACTIVE"
  | "HIT_TP"
  | "HIT_SL"
  | "EXPIRED"
  | "CANCELLED";

export type ResolutionMethod =
  | "EXACT_QUOTE"
  | "BAR_CONSERVATIVE_STOP_FIRST"
  | "VERTICAL_HORIZON_EXPIRY"
  | "PRE_BLACKOUT_SWEEP";

export interface SignalLifecycleData {
  id: string;
  decision_id: string;
  symbol: string;
  direction: TradeDirection;
  lifecycle_state: LifecycleState;
  entry_reference_price: number;
  take_profit_price: number;
  stop_loss_price: number;
  volume_lots: number;
  activated_at?: string | null;
  activation_price?: number | null;
  resolved_at?: string | null;
  exit_price?: number | null;
  simulated_pnl_usd?: number | null;
  resolution_method?: ResolutionMethod | null;
  barrier_fingerprint?: string | null;
  risk_policy_fingerprint?: string | null;
  is_simulation: boolean;
  created_at: string;
  updated_at: string;
}

export interface SignalLifecycleEventData {
  id: string;
  lifecycle_id: string;
  from_state: LifecycleState;
  to_state: LifecycleState;
  observation_timestamp: string;
  market_price: number;
  trigger_reason: string;
  resolution_method: string;
  metadata?: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminSystemHealthData {
  status: "healthy" | "degraded";
  timestamp: string;
  zero_budget_enforcement: {
    allow_paid_data: boolean;
    allow_paid_apis: boolean;
    allow_paid_cloud_services: boolean;
    trading_mode: string;
    live_trading_enabled: boolean;
    compliance_status: string;
  };
  database: Record<string, unknown>;
  broadcaster: {
    status: string;
    protocol: string;
    endpoint: string;
    provenance: string;
  };
  risk_engine: {
    status: string;
    is_halted: boolean;
    state_machine: string;
    global_kill_switch: boolean;
    policy_fingerprint: string;
  };
  news_calendar: Record<string, unknown>;
  lifecycle_worker: Record<string, unknown>;
}

export interface AdminKillSwitchRequest {
  action: "HALT" | "CLEAR";
  reason: string;
  account_id?: string;
  portfolio_id?: string;
}

export interface AdminKillSwitchResponse {
  global_kill_switch_active: boolean;
  platform_halted: boolean;
  action: string;
  reason: string;
  actor: string;
  timestamp: string;
}

export interface AdminRiskPolicyData {
  version: string;
  configuration_fingerprint: string;
  policy_name: string;
  is_production_approved: boolean;
  parameters: Record<string, unknown>;
  allowlisted_parameters: string[];
  bounds: Record<string, { min?: number; max?: number; description?: string }>;
  last_updated_at: string;
  approved_by_admin?: string | null;
}

export interface AdminRiskPolicyUpdateRequest {
  max_per_trade_risk_fraction?: number;
  max_portfolio_heat_fraction?: number;
  max_consecutive_losses?: number;
  max_quote_staleness_seconds?: number;
  reason: string;
}

export interface AdminAuditLogData {
  id: string;
  user_id?: string | null;
  actor_email: string;
  action: string;
  target_resource: string;
  before_state?: Record<string, unknown> | null;
  after_state?: Record<string, unknown> | null;
  reason: string;
  ip_address?: string | null;
  created_at: string;
}

export interface AdminModelItem {
  model_name: string;
  version: string;
  architecture: string;
  status: string;
  brier_score?: number | null;
  expected_calibration_error?: number | null;
  auc_roc?: number | null;
  approved_for_inference: boolean;
}

export interface RealtimeEventEnvelope<T = unknown> {
  schema_version: string;
  event_id: string;
  event_type: string;
  stream_id: string;
  sequence: number;
  occurred_at: string;
  published_at: string;
  source: "LOCAL_SIMULATION";
  source_type: string;
  correlation_id?: string | null;
  payload: T;
}

// Phase 8: Execution, Positions & Reconciliation Types
export interface PaperOrderData {
  id: string;
  account_id: string;
  portfolio_id: string;
  signal_id?: string | null;
  correlation_id?: string | null;
  symbol: string;
  side: "BUY" | "SELL";
  order_type: string;
  status: "PENDING_RESERVATION" | "RESERVED" | "SUBMITTED" | "PARTIALLY_FILLED" | "FILLED" | "CANCELLED" | "EXPIRED" | "REJECTED";
  requested_volume: number;
  filled_volume: number;
  remaining_volume: number;
  entry_price_target: number;
  stop_loss_price: number;
  take_profit_price?: number | null;
  execution_mode: string;
  simulated_latency_ms?: number | null;
  eligible_execution_at?: string | null;
  execution_policy_version?: string | null;
  submitted_at?: string | null;
  closed_at?: string | null;
  created_at: string;
}

export interface SimulatedPositionData {
  id: string;
  account_id: string;
  portfolio_id: string;
  symbol: string;
  side: "BUY" | "SELL";
  open_volume: number;
  remaining_volume: number;
  volume_weighted_entry_price: number;
  current_stop_loss: number;
  current_take_profit?: number | null;
  total_committed_risk: number;
  status: "OPEN" | "PARTIALLY_CLOSED" | "CLOSED";
  opened_at: string;
  closed_at?: string | null;
}

export interface FillTrancheData {
  id: string;
  order_id: string;
  position_id: string;
  tranche_index: number;
  fill_volume: number;
  fill_price: number;
  approved_tranche_risk: number;
  committed_tranche_risk: number;
  commission_paid: number;
  filled_at: string;
}

export interface ExecutionAnalyticsData {
  account_id: string;
  portfolio_id: string;
  total_orders: number;
  filled_orders: number;
  partially_filled_orders: number;
  cancelled_orders: number;
  rejected_orders: number;
  fill_ratio: number;
  total_requested_lots: number;
  total_filled_lots: number;
  settled_trades_count: number;
  winning_trades: number;
  losing_trades: number;
  win_rate: number;
  gross_realized_pnl: number;
  total_commissions: number;
  net_realized_pnl: number;
  max_drawdown_usd: number;
  average_simulated_latency_ms: number;
  risk_adjusted_performance: unknown;
  execution_mode: string;
}

export interface ReconciliationData {
  account_id: string;
  portfolio_id: string;
  is_reconciled: boolean;
  checked_at: string;
  discrepancies: Array<Record<string, unknown>>;
  orders_checked: number;
  fills_checked: number;
  positions_checked: number;
  settlements_checked: number;
  ledger_events_checked: number;
}

export type DataProvenance =
  | "LIVE_SOURCE"
  | "LOCAL_SIMULATION"
  | "HISTORICAL"
  | "DISPLAY_ONLY";

export type FeedHealthState =
  | "HEALTHY"
  | "DEGRADED"
  | "STALE"
  | "DISCONNECTED"
  | "UNAVAILABLE"
  | "INVALID";

export interface ForwardFeedHealth {
  state: FeedHealthState;
  source_id: string;
  feed_session_id: string;
  is_connected: boolean;
  data_age_seconds: number;
  receipt_latency_ms: number;
  clock_skew_ms: number;
  current_sequence: number;
  sequence_gaps: number;
  reconnect_count: number;
  invalid_quote_count: number;
  dropped_duplicates_count: number;
  out_of_order_count: number;
  spread_status: string;
  surge_active: boolean;
  spike_anomaly_active: boolean;
  provenance: DataProvenance;
  details?: string | null;
}

export interface ForwardQuoteData {
  instrument: string;
  symbol: string;
  bid: number;
  ask: number;
  spread: number;
  mid_price: number;
  provider_timestamp: string;
  receipt_timestamp: string;
  provider_sequence?: number | null;
  source_id: string;
  source_type: string;
  feed_session_id: string;
  provenance: DataProvenance;
  execution_eligible: boolean;
  data_quality_status: string;
}

export interface ForwardBarData {
  symbol: string;
  timeframe: string;
  interval_start: string;
  interval_end: string;
  bid_open: number;
  bid_high: number;
  bid_low: number;
  bid_close: number;
  ask_open: number;
  ask_high: number;
  ask_low: number;
  ask_close: number;
  open: number;
  high: number;
  low: number;
  close: number;
  tick_count: number;
  tick_volume: number;
  provenance: DataProvenance;
  is_finalized: boolean;
  finalized_at?: string | null;
}


