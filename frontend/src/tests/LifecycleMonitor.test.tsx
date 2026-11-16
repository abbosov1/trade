import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { LifecycleMonitor } from "@/components/terminal/LifecycleMonitor";
import * as api from "@/lib/api";
import { SignalLifecycleData } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  fetchLifecycles: vi.fn(),
  fetchLifecycleEvents: vi.fn(),
}));

describe("LifecycleMonitor", () => {
  const mockLifecycles: SignalLifecycleData[] = [
    {
      id: "life-101",
      decision_id: "dec-001",
      symbol: "XAUUSD",
      direction: "BUY",
      lifecycle_state: "PENDING",
      entry_reference_price: 2650.0,
      take_profit_price: 2655.0,
      stop_loss_price: 2647.5,
      volume_lots: 0.15,
      activated_at: null,
      activation_price: null,
      resolved_at: null,
      exit_price: null,
      simulated_pnl_usd: null,
      resolution_method: null,
      barrier_fingerprint: "bfp-1",
      risk_policy_fingerprint: "rfp-1",
      is_simulation: true,
      created_at: "2026-02-10T14:30:00Z",
      updated_at: "2026-02-10T14:30:00Z",
    },
    {
      id: "life-102",
      decision_id: "dec-002",
      symbol: "XAUUSD",
      direction: "SELL",
      lifecycle_state: "HIT_TP",
      entry_reference_price: 2660.0,
      take_profit_price: 2652.0,
      stop_loss_price: 2664.0,
      volume_lots: 0.20,
      activated_at: "2026-02-10T14:31:00Z",
      activation_price: 2659.8,
      resolved_at: "2026-02-10T14:45:00Z",
      exit_price: 2651.9,
      simulated_pnl_usd: 158.0,
      resolution_method: "EXACT_QUOTE",
      barrier_fingerprint: "bfp-2",
      risk_policy_fingerprint: "rfp-1",
      is_simulation: true,
      created_at: "2026-02-10T14:30:00Z",
      updated_at: "2026-02-10T14:45:00Z",
    },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchLifecycles).mockResolvedValue(mockLifecycles);
    vi.mocked(api.fetchLifecycleEvents).mockResolvedValue([]);
  });

  it("renders lifecycle monitor header and items with simulation badge", async () => {
    render(<LifecycleMonitor />);

    expect(screen.getByText("Signal Lifecycle Monitor")).toBeInTheDocument();
    expect(screen.getByText("LOCAL SIMULATION ONLY")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getAllByText("PENDING").length).toBeGreaterThanOrEqual(2);
      expect(screen.getByText("HIT TP")).toBeInTheDocument();
    });

    expect(screen.getByText("BUY")).toBeInTheDocument();
    expect(screen.getByText("SELL")).toBeInTheDocument();
    expect(screen.getByText("+$158.00")).toBeInTheDocument();
  });

  it("supports state filtering", async () => {
    render(<LifecycleMonitor />);

    await waitFor(() => {
      expect(api.fetchLifecycles).toHaveBeenCalledWith(undefined, undefined, 50, undefined);
    });

    const activeFilterBtn = screen.getByRole("button", { name: "ACTIVE" });
    fireEvent.click(activeFilterBtn);

    await waitFor(() => {
      expect(api.fetchLifecycles).toHaveBeenCalledWith("ACTIVE", undefined, 50, undefined);
    });
  });
});
