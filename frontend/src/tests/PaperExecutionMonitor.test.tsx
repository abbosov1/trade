import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { PaperExecutionMonitor } from "@/components/terminal/PaperExecutionMonitor";
import * as api from "@/lib/api";
import { PaperOrderData, SimulatedPositionData, ExecutionAnalyticsData } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  fetchPaperOrders: vi.fn(),
  fetchPaperPositions: vi.fn(),
  fetchExecutionAnalytics: vi.fn(),
  triggerReconciliation: vi.fn(),
  cancelPaperOrder: vi.fn(),
}));

describe("PaperExecutionMonitor", () => {
  const mockOrders: PaperOrderData[] = [
    {
      id: "ord-001",
      account_id: "acc-1",
      portfolio_id: "port-1",
      symbol: "XAUUSD",
      side: "BUY",
      order_type: "MARKET",
      status: "FILLED",
      requested_volume: 0.25,
      filled_volume: 0.25,
      remaining_volume: 0.0,
      entry_price_target: 2650.0,
      stop_loss_price: 2645.0,
      take_profit_price: 2660.0,
      execution_mode: "LOCAL_SIMULATION",
      simulated_latency_ms: 120,
      created_at: "2026-02-10T14:30:00Z",
    },
    {
      id: "ord-002",
      account_id: "acc-1",
      portfolio_id: "port-1",
      symbol: "XAUUSD",
      side: "SELL",
      order_type: "MARKET",
      status: "SUBMITTED",
      requested_volume: 0.10,
      filled_volume: 0.0,
      remaining_volume: 0.10,
      entry_price_target: 2665.0,
      stop_loss_price: 2670.0,
      take_profit_price: 2655.0,
      execution_mode: "LOCAL_SIMULATION",
      simulated_latency_ms: 95,
      created_at: "2026-02-10T14:35:00Z",
    },
  ];

  const mockPositions: SimulatedPositionData[] = [
    {
      id: "pos-001",
      account_id: "acc-1",
      portfolio_id: "port-1",
      symbol: "XAUUSD",
      side: "BUY",
      open_volume: 0.25,
      remaining_volume: 0.25,
      volume_weighted_entry_price: 2650.45,
      current_stop_loss: 2645.0,
      current_take_profit: 2660.0,
      total_committed_risk: 136.25,
      status: "OPEN",
      opened_at: "2026-02-10T14:30:01Z",
    },
  ];

  const mockAnalytics: ExecutionAnalyticsData = {
    account_id: "acc-1",
    portfolio_id: "port-1",
    total_orders: 2,
    filled_orders: 1,
    partially_filled_orders: 0,
    cancelled_orders: 0,
    rejected_orders: 0,
    fill_ratio: 0.7143,
    total_requested_lots: 0.35,
    total_filled_lots: 0.25,
    settled_trades_count: 1,
    winning_trades: 1,
    losing_trades: 0,
    win_rate: 1.0,
    gross_realized_pnl: 145.50,
    total_commissions: 2.50,
    net_realized_pnl: 143.00,
    max_drawdown_usd: 0.0,
    average_simulated_latency_ms: 107.5,
    risk_adjusted_performance: "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS",
    execution_mode: "LOCAL_SIMULATION_ONLY",
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchPaperOrders).mockResolvedValue(mockOrders);
    vi.mocked(api.fetchPaperPositions).mockResolvedValue(mockPositions);
    vi.mocked(api.fetchExecutionAnalytics).mockResolvedValue(mockAnalytics);
  });

  it("renders safety banner and open positions by default", async () => {
    render(<PaperExecutionMonitor />);

    expect(screen.getByText("LOCAL PAPER SIMULATION ONLY")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("Open Positions (1)")).toBeInTheDocument();
      expect(screen.getByText(/0.25 lots @ 2,?650.45/)).toBeInTheDocument();
      expect(screen.getByText("+$143.00")).toBeInTheDocument();
    });
  });

  it("switches to order blotter tab and displays orders", async () => {
    render(<PaperExecutionMonitor />);

    await waitFor(() => {
      expect(screen.getByText("Order Blotter (2)")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Order Blotter (2)"));

    await waitFor(() => {
      expect(screen.getByText(/0.25 \/ 0.25 lots/)).toBeInTheDocument();
      expect(screen.getByText("FILLED")).toBeInTheDocument();
      expect(screen.getByText("SUBMITTED")).toBeInTheDocument();
      expect(screen.getByText("Cancel")).toBeInTheDocument();
    });
  });

  it("triggers reconciliation when button clicked", async () => {
    vi.mocked(api.triggerReconciliation).mockResolvedValue({
      account_id: "acc-1",
      portfolio_id: "port-1",
      is_reconciled: true,
      checked_at: "2026-02-10T14:40:00Z",
      discrepancies: [],
      orders_checked: 2,
      fills_checked: 1,
      positions_checked: 1,
      settlements_checked: 1,
      ledger_events_checked: 2,
    });

    render(<PaperExecutionMonitor />);

    const reconcileBtn = screen.getByText("Reconcile Ledger");
    fireEvent.click(reconcileBtn);

    await waitFor(() => {
      expect(api.triggerReconciliation).toHaveBeenCalledWith(true, undefined);
    });
  });
});
