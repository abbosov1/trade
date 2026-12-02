export type Timeframe = "M1" | "M5" | "M15" | "M30" | "H1" | "H4" | "D1";

export type ChartType = "candlestick" | "line" | "area";

export type CanonicalFeedStatus =
  | "LIVE_EXNESS"
  | "STALE"
  | "DISPLAY_ONLY"
  | "WAITING_FOR_DATA";

export interface IndicatorSettings {
  sma20: boolean;
  sma50: boolean;
  sma200: boolean;
  ema9: boolean;
  ema21: boolean;
  bollingerBands: boolean;
  atr: boolean;
}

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
  is_synthetic?: boolean;
  provenance?: string;
  disclaimer?: string | null;
  blackout_state: string;
  is_trading_blocked: boolean;
  blackout_reason?: string | null;
  is_spread_surge_active: boolean;
  current_spread: number;
  baseline_spread: number;
  expansion_ratio: number;
  upcoming_events: UpcomingEconomicEventItem[];
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in_minutes: number;
}

export interface AuthUserData {
  id: string;
  email: string;
  role: string;
  is_active: boolean;
  default_balance: number;
  default_risk_pct: number;
  created_at: string;
}

export type NewsBlackoutStatus = NewsStatusData;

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

export type DrawingType =
  | "horizontal_line"
  | "vertical_line"
  | "trendline"
  | "ray"
  | "rectangle"
  | "fibonacci"
  | "price_range"
  | "time_range"
  | "text_note";

export type DrawingToolMode = "select" | DrawingType;

export type IndicatorLineStyle = "solid" | "dashed" | "dotted";

export interface DrawingStyle {
  color?: string;
  lineWidth?: number;
  lineStyle?: IndicatorLineStyle;
  fillOpacity?: number;
  [key: string]: unknown;
}

export interface DrawingItem {
  id: string;
  type: DrawingType;
  coordinates: Record<string, unknown>;
  style?: DrawingStyle;
  text?: string | null;
  locked?: boolean;
  visible?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
}

export type IndicatorType = "SMA" | "EMA" | "BB" | "ATR";

export interface IndicatorConfig {
  id: string;
  type: IndicatorType;
  label: string;
  period: number;
  stdDev?: number;
  color: string;
  lineWidth: number;
  lineStyle: IndicatorLineStyle;
  enabled: boolean;
  visible: boolean;
  pane: "overlay" | "separate";
}

export type WorkspaceLayoutPreset = "standard" | "focus" | "analysis";

export interface ChartPreferences {
  chartType: ChartType;
  showGrid: boolean;
  showLastPriceLine: boolean;
  showVolume: boolean;
  indicators: IndicatorConfig[];
  defaultDrawingColor: string;
  defaultDrawingWidth: number;
  defaultDrawingStyle: IndicatorLineStyle;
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
  | "DISPLAY_ONLY"
  | "UNAVAILABLE";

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

// -------------------------------------------------------------
// Phase 15.3: Persistent Daily Risk Monitor & Paper Execution
// -------------------------------------------------------------

export interface EquityCurvePoint {
  timestamp_utc: string;
  equity: number;
  net_pnl: number;
  settlement_id: string | null;
}

export interface DrawdownCurvePoint {
  timestamp_utc: string;
  drawdown_usd: number;
  drawdown_pct: number;
}

export interface DailyPnlPoint {
  date_utc: string;
  realized_pnl_usd: number;
  trade_count: number;
}

export interface DailyRiskMonitorData {
  execution_mode: "LOCAL_SIMULATION_ONLY" | string;
  live_trading_enabled: boolean;
  trading_mode: string;
  account_id: string;
  portfolio_id: string;
  symbol: string;
  trading_day: {
    trading_day_key: string;
    boundary_hour_utc: number;
    boundary_minute_utc: number;
    day_start_utc: string;
    evaluated_at_utc: string;
  };
  equity_metrics: {
    starting_equity: number;
    settled_balance: number;
    current_equity: number;
    peak_equity: number;
    realized_pnl: number;
    daily_realized_pnl: number;
    unrealized_pnl: number;
    daily_loss_usd: number;
    daily_loss_pct: number;
    daily_realized_loss_usd: number;
    daily_realized_loss_pct: number;
    remaining_daily_risk_allowance_usd: number;
    current_drawdown_usd: number;
    current_drawdown_pct: number;
  };
  risk_limits: {
    max_per_trade_risk_pct: number;
    max_daily_realized_loss_pct: number;
    max_daily_drawdown_pct: number;
    open_risk_usd: number;
    open_risk_pct: number;
    max_open_risk_pct: number;
    open_positions_count: number;
    max_concurrent_positions: number;
    gross_exposure_oz: number;
    net_exposure_oz: number;
    max_instrument_exposure_oz: number;
    margin_used_usd: number;
    margin_utilization_pct: number;
    max_margin_utilization_pct: number;
  };
  circuit_breaker: {
    active: boolean;
    risk_status: "NORMAL" | "WARNING" | "HALTED" | string;
    breached_limit_type?: string | null;
    breach_reason?: string | null;
    tripped_at_utc?: string | null;
    active_triggers: Array<{
      id: string;
      trigger_type: string;
      severity: string;
      reason: string;
      triggered_at_utc?: string | null;
    }>;
    auto_resume_on_restart: boolean;
  };
  instrument_spec: {
    symbol: string;
    contract_size: number;
    contract_unit: string;
    tick_size: number;
    tick_value_usd: number;
    pip_size: number;
    min_volume: number;
    max_volume: number;
    volume_step: number;
    margin_ratio: number;
    min_stop_distance_usd: number;
    fingerprint: string;
  };
  cost_model: {
    name: string;
    version: string;
    commission_per_ounce_usd: number;
    commission_per_lot_usd: number;
    slippage_per_ounce_usd: number;
    typical_spread_usd: number;
    overnight_financing_modeled: boolean;
    financing_limitation_note: string;
    quote_available: boolean;
    quote_source: string;
  };
  charts: {
    equity_curve: EquityCurvePoint[];
    drawdown_curve: DrawdownCurvePoint[];
    daily_pnl_series: DailyPnlPoint[];
    total_settlements: number;
  };
}

export interface CircuitBreakerResetResponse {
  reset: boolean;
  trading_day_key: string;
  authorized_by: string;
  reason: string;
  reanchored_equity: number;
  resolved_triggers_count: number;
  reset_at_utc: string;
}

export interface TradingDayBoundaryResponse {
  trading_day_key: string;
  boundary_hour_utc: number;
  boundary_minute_utc: number;
  day_start_utc: string;
}

export interface DispatchPaperOrderPayload {
  symbol: string;
  side: "BUY" | "SELL";
  order_type?: "MARKET" | "LIMIT";
  requested_volume: number;
  entry_price_target: number;
  stop_loss_price: number;
  take_profit_price?: number | null;
  reserved_stop_risk: number;
  reserved_margin: number;
  auto_fill_market?: boolean;
  bid?: number | null;
  ask?: number | null;
  quote_source?: string;
}

export interface ModifyPositionPayload {
  stop_loss_price?: number | null;
  take_profit_price?: number | null;
}

export interface ClosePositionPayload {
  bid: number;
  ask: number;
  volume_to_close?: number | null;
  is_gap?: boolean;
  gap_opening_quote?: number | null;
}

export interface ClosePositionResponse {
  settlement_id: string;
  position_id: string;
  closing_price: number;
  closed_volume: number;
  gross_realized_pnl: number;
  net_realized_pnl: number;
  commission_paid: number;
  ledger_event_id: string;
  settled_at: string;
  execution_mode: string;
  overnight_financing_modeled: boolean;
}

export interface EmergencyFlattenPayload {
  idempotency_key: string;
  reason: string;
  confirm_flatten: boolean;
  bid?: number | null;
  ask?: number | null;
  quote_source?: string | null;
}

export interface EmergencyFlattenResponse {
  audit_id: string;
  idempotency_key: string;
  is_duplicate: boolean;
  execution_mode: string;
  positions_closed_count: number;
  orders_cancelled_count: number;
  total_closed_volume_lots: number;
  total_gross_pnl_usd: number;
  total_commission_usd: number;
  total_slippage_usd: number;
  total_net_pnl_usd: number;
  bid_quote: number;
  ask_quote: number;
  quote_source: string;
  closed_positions: Array<{
    position_id: string;
    symbol: string;
    side: string;
    closed_volume: number;
    closing_price: number;
    gross_pnl_usd: number;
    commission_usd: number;
    slippage_usd: number;
    net_pnl_usd: number;
    settlement_id: string;
  }>;
  executed_at_utc: string;
  overnight_financing_modeled: boolean;
}

export interface TradeSettlementData {
  settlement_id: string;
  position_id: string;
  closed_volume: number;
  closing_price: number;
  gross_realized_pnl: number;
  commission_paid: number;
  financing_swap: number;
  net_realized_pnl: number;
  ledger_event_id: string;
  settled_at_utc: string;
  execution_mode: string;
  overnight_financing_modeled: boolean;
}

export interface PaperFlattenAuditData {
  audit_id: string;
  idempotency_key: string;
  reason: string;
  execution_mode: string;
  positions_closed_count: number;
  orders_cancelled_count: number;
  total_closed_volume_lots: number;
  total_net_pnl_usd: number;
  quote_source: string;
  executed_at_utc: string;
}

// -------------------------------------------------------------
// Phase 15.4.3: Institutional Quantitative Experiment Management
// -------------------------------------------------------------

export type ExperimentStatus =
  | "DRAFT"
  | "READY"
  | "BLOCKED"
  | "COMPLETED"
  | "FAILED"
  | "ARCHIVED";

export interface DatasetCatalogEntryData {
  dataset_id: string;
  dataset_revision: number;
  dataset_version: string;
  dataset_sha256: string;
  instrument: string;
  timeframe: string;
  sample_start_utc: string;
  sample_end_utc: string;
  data_quality_status: string;
  eligibility_status: string;
  confirmatory_evaluation_eligible: boolean;
  eligible_bars_retained: number;
  manifest_source_path: string;
  is_synthetic: boolean;
  provenance_notes: string;
}

export interface CostModelProfileData {
  cost_model_id: string;
  cost_model_version: string;
  cost_model_fingerprint: string;
  commission_per_ounce_usd: number;
  slippage_per_ounce_usd: number;
  total_friction_per_ounce_usd: number;
  parameters: Record<string, unknown>;
}

export interface ExperimentResultData {
  id: string;
  experiment_id: string;
  gross_pnl_usd: number | null;
  net_pnl_usd: number | null;
  expectancy_usd: number | null;
  profit_factor: number | null;
  profit_factor_status: string | null;
  win_rate: number | null;
  max_drawdown_usd: number | null;
  max_drawdown_pct: number | null;
  sharpe_ratio: number | null;
  sortino_ratio: number | null;
  calmar_ratio: number | null;
  confidence_intervals_json: Record<string, unknown> | null;
  effective_sample_size: number | null;
  trade_count: number;
  total_transaction_costs_usd: number | null;
  financing_cost_completeness: string;
  validation_status: string;
  cost_model_fingerprint: string;
  statistical_model_fingerprint: string;
  execution_evidence_hash: string;
  recorded_at_utc: string;
}

export interface ExperimentRevisionData {
  id: string;
  experiment_id: string;
  revision_number: number;
  action: string;
  previous_status: string | null;
  new_status: string;
  config_fingerprint: string;
  configuration_snapshot: Record<string, unknown>;
  diff_summary: Record<string, { from: unknown; to: unknown }> | null;
  change_reason: string | null;
  actor: string;
  created_at_utc: string;
}

export interface ExperimentRecordData {
  id: string;
  experiment_code: string;
  name: string;
  description: string | null;
  status: ExperimentStatus;
  instrument: string;
  strategy_id: string;
  strategy_version: string;
  timeframe: string;
  dataset_id: string;
  dataset_revision: number;
  dataset_sha256: string;
  sample_start_utc: string;
  sample_end_utc: string;
  data_quality_status: string;
  eligibility_status: string;
  provenance_validation_status: string;
  provenance_checks_json: {
    is_valid?: boolean;
    validation_status?: string;
    checks?: Record<string, boolean>;
    errors?: string[];
    warnings?: string[];
  };
  entry_config: Record<string, unknown>;
  exit_config: Record<string, unknown>;
  risk_config: Record<string, unknown>;
  cost_model_id: string;
  cost_model_version: string;
  cost_model_fingerprint: string;
  stat_config: Record<string, unknown>;
  stat_config_fingerprint: string;
  annualization_config: Record<string, unknown>;
  random_seed: number | null;
  software_git_commit: string | null;
  software_git_branch: string | null;
  software_git_dirty: boolean;
  config_fingerprint: string;
  current_revision: number;
  parent_experiment_id: string | null;
  execution_evidence_json: Record<string, unknown> | null;
  is_locked: boolean;
  created_by: string;
  updated_by: string;
  created_at_utc: string;
  updated_at_utc: string;
  result: ExperimentResultData | null;
}

export interface ExperimentCreatePayload {
  name: string;
  description?: string;
  instrument: string;
  strategy_id: string;
  strategy_version: string;
  timeframe: string;
  dataset_id: string;
  dataset_revision: number;
  dataset_sha256: string;
  sample_start_utc: string;
  sample_end_utc: string;
  entry_config: Record<string, unknown>;
  exit_config: Record<string, unknown>;
  risk_config: Record<string, unknown>;
  cost_model_id: string;
  stat_config?: Record<string, unknown>;
  annualization_config?: Record<string, unknown>;
  random_seed?: number | null;
  initial_status?: "DRAFT" | "READY" | "BLOCKED";
  change_reason?: string;
}

export interface ExperimentCompareResponse {
  baseline_experiment_id: string;
  is_comparable: boolean;
  ranking_permitted: boolean;
  cost_models_differ: boolean;
  incomparability_reasons: string[];
  experiments: Array<{
    experiment_id: string;
    experiment_code: string;
    name: string;
    status: ExperimentStatus;
    config_fingerprint: string;
    provenance: Record<string, unknown>;
    cost_model: CostModelProfileData;
    statistical_config: Record<string, unknown>;
    annualization_config: Record<string, unknown>;
    diff_vs_baseline: Record<string, { from: unknown; to: unknown }>;
    verified_result: Omit<ExperimentResultData, "id" | "experiment_id" | "execution_evidence_hash" | "recorded_at_utc"> | null;
  }>;
}

// ---------------------------------------------------------------------------
// Phase 15.4.4 — Institutional Walk-Forward Validation & Leakage Prevention
// ---------------------------------------------------------------------------

export type SplitMethod = "EXPANDING_WINDOW" | "ROLLING_WINDOW" | "FIXED_DURATION";
export type EmbargoMode = "TIME_BASED" | "OBSERVATION_BASED" | "LABEL_HORIZON_AWARE";
export type LeakageSeverity = "CRITICAL" | "HIGH" | "WARNING";
export type ValidationPlanStatus = "DRAFT" | "READY" | "BLOCKED" | "COMPLETED" | "FAILED" | "ARCHIVED";

export interface PurgeConfigData {
  enabled: boolean;
  purge_on_label_overlap: boolean;
  purge_on_info_availability: boolean;
  safety_margin_seconds: number;
}

export interface EmbargoConfigData {
  mode: EmbargoMode;
  embargo_duration_seconds: number;
  embargo_observations: number | null;
  label_horizon_multiplier: number;
  justification: string;
}

export interface LeakageFindingData {
  check_code: string;
  severity: LeakageSeverity;
  message: string;
  affected_count: number;
  affected_indices: number[];
  fold_id: string | null;
}

export interface ValidationFoldSummary {
  fold_id: string;
  fold_index: number;
  split_method: string;
  train_interval_utc: [string, string];
  validation_interval_utc: [string, string];
  test_interval_utc: [string, string] | null;
  raw_train_count: number;
  train_count: number;
  validation_count: number;
  test_count: number;
  purged_count: number;
  embargoed_count: number;
  label_overlap_count: number;
  purged_interval_utc: [string, string] | null;
  embargoed_interval_utc: [string, string] | null;
  leakage_findings: LeakageFindingData[];
  is_leak_free: boolean;
  status: string;
  dataset_fingerprint: string;
  split_config_fingerprint: string;
}

export interface ValidationPlanPreviewPayload {
  dataset_id?: string;
  dataset_revision?: number;
  dataset_sha256?: string;
  sample_start_utc: string;
  sample_end_utc: string;
  observation_step_seconds: number;
  label_horizon_seconds: number;
  split_method: SplitMethod;
  train_window_seconds: number;
  validation_window_seconds: number;
  test_window_seconds: number;
  step_seconds?: number | null;
  train_val_gap_seconds: number;
  val_test_gap_seconds: number;
  max_folds?: number | null;
  shuffle?: boolean;
  purge_config: PurgeConfigData;
  embargo_config: EmbargoConfigData;
  random_seed?: number | null;
  preprocessor_scope?: "TRAIN_ONLY" | "FULL_DATASET";
  feature_columns?: string[] | null;
}

export interface ValidationPlanPreviewResponse {
  validation_id: string;
  experiment_id: string | null;
  dataset_id: string;
  dataset_revision: number;
  dataset_sha256: string;
  split_config: Record<string, unknown>;
  split_config_fingerprint: string;
  embargo_fingerprint: string;
  software_version: string;
  software_git_commit: string | null;
  overall_status: "READY" | "BLOCKED";
  is_leak_free: boolean;
  total_observations: number;
  folds: ValidationFoldSummary[];
  global_leakage_findings: LeakageFindingData[];
  methodology_disclosures: string[];
  created_at_utc: string;
}

export interface ValidationPlanCreatePayload {
  experiment_id: string;
  split_method: SplitMethod;
  train_window_seconds: number;
  validation_window_seconds: number;
  test_window_seconds: number;
  step_seconds?: number | null;
  train_val_gap_seconds: number;
  val_test_gap_seconds: number;
  max_folds?: number | null;
  shuffle?: boolean;
  observation_step_seconds: number;
  label_horizon_seconds: number;
  purge_config: PurgeConfigData;
  embargo_config: EmbargoConfigData;
  random_seed?: number | null;
  preprocessor_scope?: "TRAIN_ONLY" | "FULL_DATASET";
  feature_columns?: string[] | null;
}

export interface ValidationPlanData {
  id: string;
  experiment_id: string;
  dataset_id: string;
  dataset_revision: number;
  dataset_sha256: string;
  split_method: SplitMethod | string;
  train_window_seconds: number;
  validation_window_seconds: number;
  test_window_seconds: number;
  step_seconds: number | null;
  train_val_gap_seconds: number;
  val_test_gap_seconds: number;
  purge_config_json: PurgeConfigData & Record<string, unknown>;
  embargo_config_json: EmbargoConfigData & Record<string, unknown>;
  embargo_fingerprint: string;
  random_seed: number | null;
  software_version: string;
  software_git_commit: string | null;
  config_fingerprint: string;
  status: ValidationPlanStatus | string;
  is_leak_free: boolean;
  total_folds: number;
  folds_summary_json: ValidationFoldSummary[];
  leakage_findings_json: LeakageFindingData[];
  methodology_disclosures_json: string[];
  execution_evidence_json: Record<string, unknown> | null;
  created_by: string;
  created_at_utc: string;
  updated_at_utc: string;
}

// ---------------------------------------------------------------------------
// Phase 15.5 — Unified End-to-End Research Workflow Dossier
// ---------------------------------------------------------------------------

export interface WorkflowGateStage {
  stage: string;
  label: string;
  status: string;
  detail: string;
}

export interface ExperimentWorkflowDossierData {
  experiment: {
    id: string;
    experiment_code: string;
    name: string;
    status: ExperimentStatus;
    is_locked: boolean;
    current_revision: number;
    config_fingerprint: string;
    software_git_commit: string | null;
    software_git_branch: string | null;
    software_git_dirty: boolean;
    random_seed: number | null;
  };
  dataset_provenance: {
    dataset_id: string;
    dataset_revision: number;
    dataset_sha256: string;
    instrument: string;
    timeframe: string;
    sample_start_utc: string;
    sample_end_utc: string;
    data_quality_status: string;
    eligibility_status: string;
    provenance_validation_status: string;
    confirmatory_evaluation_eligible: boolean;
    checks: Record<string, boolean>;
  };
  validation_stage: {
    linked_plans_count: number;
    has_ready_leak_free_plan: boolean;
    has_blocked_plan: boolean;
    is_stale: boolean;
    latest_plan: {
      id: string;
      split_method: string;
      status: string;
      is_leak_free: boolean;
      total_folds: number;
      config_fingerprint: string;
      embargo_fingerprint: string;
      leakage_findings: LeakageFindingData[];
      folds_summary: ValidationFoldSummary[];
      methodology_disclosures: string[];
    } | null;
    methodology_disclosures: string[];
  };
  cost_model_stage: CostModelProfileData & {
    financing_is_configured: boolean;
    financing_disclosure: string;
  };
  statistical_stage: {
    stat_config: Record<string, unknown>;
    stat_config_fingerprint: string;
    annualization_config: Record<string, unknown>;
    uncertainty_disclosure: string;
  };
  results_stage: {
    has_verified_result: boolean;
    status?: string;
    disclosure?: string;
    gross_pnl_usd?: number | null;
    net_pnl_usd?: number | null;
    expectancy_usd?: number | null;
    profit_factor?: number | null;
    profit_factor_status?: string | null;
    win_rate?: number | null;
    max_drawdown_usd?: number | null;
    max_drawdown_pct?: number | null;
    sharpe_ratio?: number | null;
    sortino_ratio?: number | null;
    calmar_ratio?: number | null;
    confidence_intervals_json?: Record<string, unknown> | null;
    effective_sample_size?: number | null;
    trade_count?: number;
    total_transaction_costs_usd?: number | null;
    financing_cost_completeness?: string;
    validation_status?: string;
    execution_evidence_hash?: string;
  };
  workflow_gates: WorkflowGateStage[];
  can_mark_ready: boolean;
  can_complete: boolean;
  blocking_reasons: string[];
}

// ---------------------------------------------------------------------------
// Phase 16.0 — XAU/USD ML Research Infrastructure
// ---------------------------------------------------------------------------

export interface MLFeatureDefinitionData {
  feature_id: string;
  name: string;
  version: string;
  category: string;
  mathematical_definition: string;
  input_dependencies: string[];
  lookback_window_bars: number;
  timeframe: string;
  observation_timestamp_contract: string;
  information_availability_rule: string;
  warmup_bars: number;
  missing_data_policy: string;
  causal_validity_rules: string[];
  is_categorical: boolean;
  requires_genuine_volume: boolean;
}

export interface MLFeatureRegistryResponse {
  feature_count: number;
  feature_set_fingerprint: string;
  features: MLFeatureDefinitionData[];
}

export interface MLLabelArchitectureData {
  label_type: string;
  target_domain: string;
  interval_contract: string;
  purging_rule: string;
  description: string;
}

export interface MLAlgorithmsCatalogResponse {
  algorithms: Record<
    string,
    {
      family: string;
      supports_regression: boolean;
      supports_classification: boolean;
      default_hyperparameters: Record<string, unknown>;
    }
  >;
  imputers: string[];
  scalers: string[];
  feature_selectors: string[];
  training_authorized: boolean;
  policy_notice: string;
}

export interface MLFeatureAuditSyntheticResponse {
  fixture_label: string;
  num_bars: number;
  warmup_excluded_bars: number;
  max_warmup_required: number;
  feature_set_fingerprint: string;
  is_causal_and_leak_free: boolean;
  status: "CAUSAL_VERIFIED" | "BLOCKED_LEAKAGE_DETECTED";
  findings: LeakageFindingData[];
}

export interface MLModelSpecificationData {
  id: string;
  model_id: string;
  algorithm: string;
  model_version: string;
  experiment_id: string;
  validation_plan_id: string | null;
  dataset_id: string;
  dataset_revision: number;
  dataset_sha256: string;
  feature_columns_json: string[];
  feature_set_fingerprint: string;
  label_config_json: Record<string, unknown>;
  label_config_fingerprint: string;
  preprocessing_config_json: Record<string, unknown>;
  preprocessing_fingerprint: string;
  training_config_json: Record<string, unknown>;
  evaluation_config_json: Record<string, unknown>;
  cost_model_fingerprint: string;
  stat_config_fingerprint: string;
  validation_config_fingerprint: string | null;
  software_version: string;
  software_git_commit: string | null;
  random_seed: number;
  spec_fingerprint: string;
  artifact_status: "CONFIG_ONLY_UNTRAINED" | "TRAINING_BLOCKED" | "TRAINED_VERIFIED" | string;
  is_trained: boolean;
  artifact_checksum_sha256: string | null;
  artifact_uri: string | null;
  created_by: string;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface MLModelSpecCreatePayload {
  experiment_id: string;
  validation_plan_id?: string | null;
  model_id: string;
  algorithm: string;
  model_version: string;
  feature_columns: string[];
  label_config?: {
    label_id: string;
    label_type: string;
    horizon_bars: number;
    bar_duration_seconds: number;
    entry_latency_ms: number;
    tp_atr_multiplier: number;
    sl_atr_multiplier: number;
    cost_scenario_id: string;
  };
  preprocessing_config?: {
    config_id: string;
    numeric_imputer: string;
    categorical_imputer: string;
    scaler: string;
    feature_selection: string;
  };
  random_seed?: number;
}







