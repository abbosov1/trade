import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { RegimeMTFMatrix } from "@/components/terminal/RegimeMTFMatrix";
import { RegimeMTFData } from "@/lib/types";

describe("RegimeMTFMatrix", () => {
  const mockData: RegimeMTFData = {
    symbol: "XAUUSD",
    timestamp: "2026-02-10T14:00:00Z",
    trend_state: "BULLISH",
    volatility_state: "NORMAL",
    market_quality: ["ACCEPTABLE"],
    is_tradeable: true,
    confirmation_result: "BUY",
    timeframes: {
      M5: { trend: "BULLISH", bars_available: 200, status: "CONFIRMED" },
      M15: { trend: "BULLISH", bars_available: 200, status: "CONFIRMED" },
      H1: { trend: "BULLISH", bars_available: 200, status: "CONFIRMED" },
      H4: { trend: "NEUTRAL", bars_available: 200, status: "CONFIRMED" },
    },
    rejection_reasons: [],
  };

  it("renders 3D regime and all timeframes", () => {
    render(<RegimeMTFMatrix data={mockData} />);

    expect(screen.getAllByText("BULLISH").length).toBeGreaterThan(0);
    expect(screen.getByText("NORMAL")).toBeInTheDocument();
    expect(screen.getByText("ACCEPTABLE")).toBeInTheDocument();
    expect(screen.getByText("TRADEABLE")).toBeInTheDocument();

    expect(screen.getByText("M5")).toBeInTheDocument();
    expect(screen.getByText("M15")).toBeInTheDocument();
    expect(screen.getByText("H1")).toBeInTheDocument();
    expect(screen.getByText("H4")).toBeInTheDocument();
  });
});
