import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { RiskManagementWorkspace } from "@/components/terminal/RiskManagementWorkspace";
import { PaperExecutionMonitor } from "@/components/terminal/PaperExecutionMonitor";
import * as api from "@/lib/api";
import {
  DailyRiskMonitorData,
  PaperOrderData,
  SimulatedPositionData,
  ExecutionAnalyticsData,
  TradeSettlementData,
} from "@/lib/types";

vi.mock("@/lib/api", () => ({
  fetchDailyRiskMonitor: vi.fn(),
  resetCircuitBreaker: vi.fn(),
  updateTradingDayBoundary: vi.fn(),
  previewRiskSizing: vi.fn(),
  fetchPaperOrders: vi.fn(),
  fetchPaperPositions: vi.fn(),
  fetchExecutionAnalytics: vi.fn(),
  triggerReconciliation: vi.fn(),
  cancelPaperOrder: vi.fn(),
  dispatchPaperOrder: vi.fn(),
  modifyPaperPosition: vi.fn(),
  closePaperPosition: vi.fn(),
  emergencyFlattenAllPaper: vi.fn(),
  fetchTradeSettlements: vi.fn(),
  fetchFlattenAudits: vi.fn(),
}));

function buildMockMonitor(overrides?: Partial<DailyRiskMonitorData>): DailyRiskMonitorData {
  return {
    execution_mode: "LOCAL_SIMULATION_ONLY",
    live_trading_enabled: false,
    trading_mode: "paper",
    account_id: "acc_test01",
    portfolio_id: "port_test01",
    symbol: "XAUUSD",
    trading_day: {
      trading_day_key: "2026-11-30",
      boundary_hour_utc: 0,
      boundary_minute_utc: 0,
      day_start_utc: "2026-11-30T00:00:00+00:00",
      evaluated_at_utc: "2026-11-30T14:30:00+00:00",
    },
    equity_metrics: {
      starting_equity: 100000,
      settled_balance: 100000,
      current_equity: 100000,
      peak_equity: 100000,
      realized_pnl: 0,
      daily_realized_pnl: 0,
      unrealized_pnl: 0,
      daily_loss_usd: 0,
      daily_loss_pct: 0,
      daily_realized_loss_usd: 0,
      daily_realized_loss_pct: 0,
      remaining_daily_risk_allowance_usd: 2000,
      current_drawdown_usd: 0,
      current_drawdown_pct: 0,
    },
    risk_limits: {
      max_per_trade_risk_pct: 0.01,
      max_daily_realized_loss_pct: 0.02,
      max_daily_drawdown_pct: 0.03,
      open_risk_usd: 0,
      open_risk_pct: 0,
      max_open_risk_pct: 0.04,
      open_positions_count: 0,
      max_concurrent_positions: 2,
      gross_exposure_oz: 0,
      net_exposure_oz: 0,
      max_instrument_exposure_oz: 500,
      margin_used_usd: 0,
      margin_utilization_pct: 0,
      max_margin_utilization_pct: 0.5,
    },
    circuit_breaker: {
      active: false,
      risk_status: "NORMAL",
      breached_limit_type: null,
      breach_reason: null,
      tripped_at_utc: null,
      active_triggers: [],
      auto_resume_on_restart: false,
    },
    instrument_spec: {
      symbol: "XAUUSD",
      contract_size: 100,
      contract_unit: "troy_oz",
      tick_size: 0.01,
      tick_value_usd: 1.0,
      pip_size: 0.1,
      min_volume: 0.01,
      max_volume: 50.0,
      volume_step: 0.01,
      margin_ratio: 0.05,
      min_stop_distance_usd: 1.0,
      fingerprint: "xauusd_spec_fp_001",
    },
    cost_model: {
      name: "conservative_spot_gold_v1",
      version: "1.0.0",
      commission_per_ounce_usd: 0.05,
      commission_per_lot_usd: 5.0,
      slippage_per_ounce_usd: 0.1,
      typical_spread_usd: 0.24,
      overnight_financing_modeled: false,
      financing_limitation_note:
        "Overnight swap / rollover financing rates are NOT modeled; paper P&L reflects executable Bid/Ask spread, configured commission, and slippage only.",
      quote_available: true,
      quote_source: "LIVE_SOURCE",
    },
    charts: {
      equity_curve: [
        {
          timestamp_utc: "2026-11-30T00:00:00+00:00",
          equity: 100000,
          net_pnl: 0,
          settlement_id: null,
        },
      ],
      drawdown_curve: [
        {
          timestamp_utc: "2026-11-30T00:00:00+00:00",
          drawdown_usd: 0,
          drawdown_pct: 0,
        },
      ],
      daily_pnl_series: [],
      total_settlements: 0,
    },
    ...overrides,
  };
}

describe("Phase 15.3 — RiskManagementWorkspace", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders zero-trade empty states, Asia/Tashkent timestamps, and financing limitation disclosure without fabricating charts", async () => {
    vi.mocked(api.fetchDailyRiskMonitor).mockResolvedValue(buildMockMonitor());

    render(<RiskManagementWorkspace currentPrice={2650.0} symbol="XAUUSD" />);

    expect(await screen.findByTestId("risk-management-workspace")).toBeInTheDocument();
    expect(screen.getByText(/LOCAL SIMULATION ONLY/i)).toBeInTheDocument();
    expect(screen.getByTestId("equity-curve-empty")).toBeInTheDocument();
    expect(screen.getByTestId("daily-pnl-empty")).toBeInTheDocument();
    expect(screen.getByTestId("drawdown-chart-empty")).toBeInTheDocument();
    expect(screen.getByTestId("financing-limitation-notice")).toHaveTextContent(
      /Overnight swap \/ rollover financing rates are NOT modeled/i
    );
    // Asia/Tashkent (UTC+05:00) formatting check for 00:00 UTC -> 05:00 UZT
    expect(screen.getByText(/2026-11-30 05:00 UZT/i)).toBeInTheDocument();
  });

  it("renders real SVG equity, daily P&L, and drawdown charts when settled trades exist", async () => {
    vi.mocked(api.fetchDailyRiskMonitor).mockResolvedValue(
      buildMockMonitor({
        charts: {
          equity_curve: [
            { timestamp_utc: "2026-11-30T00:00:00+00:00", equity: 100000, net_pnl: 0, settlement_id: null },
            { timestamp_utc: "2026-11-30T09:00:00+00:00", equity: 100450, net_pnl: 450, settlement_id: "stl-1" },
            { timestamp_utc: "2026-11-30T11:00:00+00:00", equity: 100120, net_pnl: -330, settlement_id: "stl-2" },
          ],
          drawdown_curve: [
            { timestamp_utc: "2026-11-30T00:00:00+00:00", drawdown_usd: 0, drawdown_pct: 0 },
            { timestamp_utc: "2026-11-30T09:00:00+00:00", drawdown_usd: 0, drawdown_pct: 0 },
            { timestamp_utc: "2026-11-30T11:00:00+00:00", drawdown_usd: 330, drawdown_pct: 0.0033 },
          ],
          daily_pnl_series: [
            { date_utc: "2026-11-30", realized_pnl_usd: 120, trade_count: 2 },
          ],
          total_settlements: 2,
        },
      })
    );

    render(<RiskManagementWorkspace currentPrice={2650.0} symbol="XAUUSD" />);

    expect(await screen.findByTestId("equity-curve-chart")).toBeInTheDocument();
    expect(screen.getByTestId("daily-pnl-chart")).toBeInTheDocument();
    expect(screen.getByTestId("drawdown-chart")).toBeInTheDocument();
  });

  it("displays tripped circuit breaker breach explanation and enforces explicit authorized reset", async () => {
    vi.mocked(api.fetchDailyRiskMonitor).mockResolvedValue(
      buildMockMonitor({
        circuit_breaker: {
          active: true,
          risk_status: "HALTED",
          breached_limit_type: "MAX_DAILY_REALIZED_LOSS_BREACHED",
          breach_reason: "Daily realized loss 2.40% ($2,400.00) reached/exceeded 2.00% limit.",
          tripped_at_utc: "2026-11-30T12:15:00+00:00",
          active_triggers: [],
          auto_resume_on_restart: false,
        },
      })
    );
    vi.mocked(api.resetCircuitBreaker).mockResolvedValue({
      reset: true,
      trading_day_key: "2026-11-30",
      authorized_by: "trader@example.com",
      reason: "Reviewed losses and approved resuming paper session",
      reanchored_equity: 97600,
      resolved_triggers_count: 1,
      reset_at_utc: "2026-11-30T12:20:00+00:00",
    });

    render(<RiskManagementWorkspace currentPrice={2650.0} symbol="XAUUSD" token="jwt_tok" />);

    expect(
      await screen.findByText(/PAPER RISK CIRCUIT BREAKER TRIPPED — NEW ENTRIES BLOCKED/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/MAX_DAILY_REALIZED_LOSS_BREACHED/i)).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("open-circuit-breaker-reset-btn"));
    expect(screen.getByTestId("circuit-breaker-reset-modal")).toBeInTheDocument();

    const reasonInput = screen.getByPlaceholderText(/Reviewed realized losses/i);
    fireEvent.change(reasonInput, {
      target: { value: "Reviewed losses and approved resuming paper session" },
    });
    const checkbox = screen.getByRole("checkbox");
    fireEvent.click(checkbox);

    fireEvent.click(screen.getByText("Confirm Authorized Reset"));

    await waitFor(() => {
      expect(api.resetCircuitBreaker).toHaveBeenCalledWith(
        "Reviewed losses and approved resuming paper session",
        true,
        "jwt_tok"
      );
    });
  });
});

describe("Phase 15.3 — PaperExecutionMonitor Enhancements", () => {
  const mockPositions: SimulatedPositionData[] = [
    {
      id: "pos-153",
      account_id: "acc-1",
      portfolio_id: "port-1",
      symbol: "XAUUSD",
      side: "BUY",
      open_volume: 0.2,
      remaining_volume: 0.2,
      volume_weighted_entry_price: 2650.0,
      current_stop_loss: 2642.0,
      current_take_profit: 2670.0,
      total_committed_risk: 167.8,
      status: "OPEN",
      opened_at: "2026-11-30T10:00:00+00:00",
    },
  ];

  const mockOrders: PaperOrderData[] = [];
  const mockAnalytics: ExecutionAnalyticsData = {
    account_id: "acc-1",
    portfolio_id: "port-1",
    total_orders: 1,
    filled_orders: 1,
    partially_filled_orders: 0,
    cancelled_orders: 0,
    rejected_orders: 0,
    fill_ratio: 1,
    total_requested_lots: 0.2,
    total_filled_lots: 0.2,
    settled_trades_count: 1,
    winning_trades: 1,
    losing_trades: 0,
    win_rate: 1,
    gross_realized_pnl: 150,
    total_commissions: 1.0,
    net_realized_pnl: 149,
    max_drawdown_usd: 0,
    average_simulated_latency_ms: 90,
    risk_adjusted_performance: "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS",
    execution_mode: "LOCAL_SIMULATION_ONLY",
  };
  const mockSettlements: TradeSettlementData[] = [
    {
      settlement_id: "stl-101",
      position_id: "pos-150",
      closed_volume: 0.1,
      closing_price: 2665.0,
      gross_realized_pnl: 150.0,
      commission_paid: 1.0,
      financing_swap: 0,
      net_realized_pnl: 149.0,
      ledger_event_id: "led-101",
      settled_at_utc: "2026-11-30T11:30:00+00:00",
      execution_mode: "LOCAL_SIMULATION_ONLY",
      overnight_financing_modeled: false,
    },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchPaperOrders).mockResolvedValue(mockOrders);
    vi.mocked(api.fetchPaperPositions).mockResolvedValue(mockPositions);
    vi.mocked(api.fetchExecutionAnalytics).mockResolvedValue(mockAnalytics);
    vi.mocked(api.fetchTradeSettlements).mockResolvedValue(mockSettlements);
    vi.mocked(api.fetchFlattenAudits).mockResolvedValue([]);
  });

  it("requires explicit confirmation before executing atomic Paper Emergency Flatten-All", async () => {
    vi.mocked(api.emergencyFlattenAllPaper).mockResolvedValue({
      audit_id: "audit-flat-001",
      idempotency_key: "paper-flatten-test",
      is_duplicate: false,
      execution_mode: "LOCAL_SIMULATION_ONLY",
      positions_closed_count: 1,
      orders_cancelled_count: 0,
      total_closed_volume_lots: 0.2,
      total_gross_pnl_usd: 40,
      total_commission_usd: 1,
      total_slippage_usd: 1,
      total_net_pnl_usd: 38,
      bid_quote: 2652.0,
      ask_quote: 2652.24,
      quote_source: "TERMINAL_REFERENCE_QUOTE",
      closed_positions: [],
      executed_at_utc: "2026-11-30T12:00:00+00:00",
      overnight_financing_modeled: false,
    });

    render(<PaperExecutionMonitor currentPrice={2652.12} symbol="XAUUSD" token="tok" />);

    await waitFor(() => {
      expect(screen.getByText("Open Positions (1)")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId("emergency-flatten-open-btn"));
    expect(screen.getByTestId("emergency-flatten-modal")).toBeInTheDocument();

    const submitBtn = screen.getByTestId("confirm-flatten-submit-btn");
    expect(submitBtn).toBeDisabled();

    fireEvent.click(screen.getByTestId("confirm-flatten-checkbox"));
    expect(submitBtn).not.toBeDisabled();

    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(api.emergencyFlattenAllPaper).toHaveBeenCalledWith(
        expect.objectContaining({
          confirm_flatten: true,
          idempotency_key: expect.stringMatching(/^paper-flatten-/),
        }),
        "tok"
      );
    });
  });

  it("supports inline SL/TP modification, partial 50% close, and Settlements audit tab", async () => {
    vi.mocked(api.modifyPaperPosition).mockResolvedValue({
      ...mockPositions[0],
      current_stop_loss: 2645.0,
      current_take_profit: 2675.0,
    });
    vi.mocked(api.closePaperPosition).mockResolvedValue({
      settlement_id: "stl-partial",
      position_id: "pos-153",
      closing_price: 2655.0,
      closed_volume: 0.1,
      gross_realized_pnl: 50,
      net_realized_pnl: 49.5,
      commission_paid: 0.5,
      ledger_event_id: "led-p",
      settled_at: "2026-11-30T12:05:00+00:00",
      execution_mode: "LOCAL_SIMULATION_ONLY",
      overnight_financing_modeled: false,
    });

    render(<PaperExecutionMonitor currentPrice={2655.0} symbol="XAUUSD" token="tok" />);

    await waitFor(() => {
      expect(screen.getByText("Modify SL/TP")).toBeInTheDocument();
    });

    // Modify SL/TP
    fireEvent.click(screen.getByText("Modify SL/TP"));
    fireEvent.click(screen.getByText("Save SL/TP"));
    await waitFor(() => {
      expect(api.modifyPaperPosition).toHaveBeenCalledWith(
        "pos-153",
        expect.objectContaining({ stop_loss_price: 2642 }),
        "tok"
      );
    });

    // Partial 50% Close
    fireEvent.click(screen.getByText("Close 50%"));
    await waitFor(() => {
      expect(api.closePaperPosition).toHaveBeenCalledWith(
        "pos-153",
        expect.objectContaining({ volume_to_close: 0.1 }),
        "tok"
      );
    });

    // Settlements tab
    fireEvent.click(screen.getByText("Settlements (1)"));
    expect(await screen.findByText(/2026-11-30 16:30:00 UZT/i)).toBeInTheDocument();
    expect(screen.getAllByText("+$149.00").length).toBeGreaterThanOrEqual(2);
  });
});
