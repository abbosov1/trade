import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { DecisionHUD } from "@/components/terminal/DecisionHUD";
import { TradeDecisionCandidate } from "@/lib/types";

describe("DecisionHUD", () => {
  const baseCandidate: TradeDecisionCandidate = {
    decision_id: "dec_test123456",
    symbol: "XAUUSD",
    decision_timestamp: "2026-02-10T14:00:00Z",
    decision_status: "WAIT",
    direction: "WAIT",
    rejection_reasons: [
      "EV_ESTIMATION_UNAVAILABLE: Unjustified runtime barrier payoff distribution.",
      "WAIT_DIRECTIONAL_HURDLE_NOT_MET: Edge margin insufficient.",
    ],
    model_probabilities: {
      p_buy: 0.35,
      p_wait: 0.40,
      p_sell: 0.25,
    },
    model_provenance: {
      model_version: "lightgbm_v4.1",
      calibration_version: "isotonic_v1",
      feature_version: "f_v380",
      row_id: 101,
      symbol: "XAUUSD",
    },
    regime_info: { trend: "NEUTRAL", volatility: "NORMAL" },
    mtf_confirmation: { result: "WAIT" },
    news_restriction_status: { state: "OUTSIDE_BLACKOUT", is_trading_blocked: false },
    spread_surge_status: { is_surge_active: false, current_spread: 0.25 },
    barrier_details: { direction: "WAIT", entry_reference_price: 2650.0 },
    ev_calculation: { net_ev_usd_per_oz: 0.0, is_justified: false },
    position_sizing: { volume_lots: 0.0 },
    risk_engine_result: { is_halted: false },
    instrument_fingerprint: "inst_fingerprint",
    configuration_fingerprint: "cfg_fingerprint",
    decision_fingerprint: "a1b2c3d4e5f67890",
    reservation_reference: null,
    order_reference: null,
    is_approved: false,
  };

  it("renders WAIT candidate with calibrated probabilities and rejection reasons", () => {
    render(<DecisionHUD candidate={baseCandidate} />);

    expect(screen.getAllByText("WAIT").length).toBeGreaterThan(0);
    expect(screen.getByText("35.0%")).toBeInTheDocument(); // P(BUY)
    expect(screen.getByText("40.0%")).toBeInTheDocument(); // P(WAIT)
    expect(screen.getByText("25.0%")).toBeInTheDocument(); // P(SELL)
    expect(screen.getByText("a1b2c3d4e5f67890")).toBeInTheDocument(); // Decision fingerprint
    expect(
      screen.getByText(/EV_ESTIMATION_UNAVAILABLE: Unjustified runtime barrier payoff distribution/)
    ).toBeInTheDocument();
    expect(screen.getByText("NONE (Zero allocated)")).toBeInTheDocument();
  });

  it("renders APPROVED candidate without implying broker execution", () => {
    const approvedCandidate: TradeDecisionCandidate = {
      ...baseCandidate,
      decision_status: "APPROVED",
      direction: "BUY",
      rejection_reasons: [],
      reservation_reference: "res_abc123",
      is_approved: true,
      ev_calculation: { net_ev_usd_per_oz: 2.50, is_justified: true },
    };

    render(<DecisionHUD candidate={approvedCandidate} />);

    expect(screen.getByText("APPROVED")).toBeInTheDocument();
    expect(screen.getByText("BUY")).toBeInTheDocument();
    expect(screen.getByText("+$2.50")).toBeInTheDocument();
    expect(screen.getByText("res_abc123")).toBeInTheDocument();
    expect(screen.getByText(/Pre-Trade Simulation Only/)).toBeInTheDocument();
  });
});
