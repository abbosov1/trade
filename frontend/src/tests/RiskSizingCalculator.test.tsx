import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { RiskSizingCalculator } from "@/components/terminal/RiskSizingCalculator";
import * as api from "@/lib/api";
import { RiskSizingPreviewResponse } from "@/lib/types";

describe("RiskSizingCalculator", () => {
  it("renders preview inputs and calls backend sizing preview without making reservations", async () => {
    const mockPreviewResponse: RiskSizingPreviewResponse = {
      is_preview: true,
      symbol: "XAUUSD",
      account_equity: 100000.0,
      available_margin: 95000.0,
      risk_budget_usd: 1000.0,
      portfolio_heat_fraction: 0.01,
      stop_distance_usd: 10.0,
      stop_distance_pips: 100.0,
      monetary_risk_per_ounce_usd: 10.39,
      monetary_risk_per_lot_usd: 1039.0,
      position_ounces: 96.0,
      recommended_lots: 0.9625,
      rounded_lots: 0.96,
      estimated_monetary_loss_at_sl: 997.44,
      required_margin_usd: 12720.0,
      instrument_fingerprint: "inst_fp_12345678",
      is_valid: true,
      rejection_reason: null,
    };

    const spy = vi.spyOn(api, "previewRiskSizing").mockResolvedValue(mockPreviewResponse);

    render(<RiskSizingCalculator currentPrice={2650.0} symbol="XAUUSD" />);

    expect(screen.getByText("NON-EXECUTING PREVIEW")).toBeInTheDocument();

    const calcButton = screen.getByText("Preview Sizing & Risk Headroom");
    fireEvent.click(calcButton);

    await waitFor(() => {
      expect(spy).toHaveBeenCalled();
    });

    expect(await screen.findByText("0.96 lots")).toBeInTheDocument();
    expect(screen.getByText("$997.44")).toBeInTheDocument();
    expect(screen.getByText("$12,720.00")).toBeInTheDocument();
    expect(screen.getByText("Zero reservations allocated by preview")).toBeInTheDocument();

    spy.mockRestore();
  });
});
