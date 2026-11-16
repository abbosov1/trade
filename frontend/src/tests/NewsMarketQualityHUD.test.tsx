import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { NewsMarketQualityHUD } from "@/components/terminal/NewsMarketQualityHUD";
import { NewsStatusData } from "@/lib/types";

describe("NewsMarketQualityHUD", () => {
  const mockNews: NewsStatusData = {
    provider_name: "institutional_mock_calendar",
    provider_status: "HEALTHY",
    calendar_freshness_seconds: 12.0,
    blackout_state: "OUTSIDE_BLACKOUT",
    is_trading_blocked: false,
    blackout_reason: null,
    is_spread_surge_active: false,
    current_spread: 0.25,
    baseline_spread: 0.25,
    expansion_ratio: 1.0,
    upcoming_events: [
      {
        event_id: "USD_NFP_1",
        event_name: "US Non-Farm Payrolls",
        canonical_event_code: "USD_NON_FARM_PAYROLLS",
        currency: "USD",
        scheduled_at_utc: "2026-02-10T13:30:00Z",
        impact_severity: "HIGH",
        event_status: "SCHEDULED",
      },
    ],
  };

  it("renders healthy provider, outside blackout, and upcoming events", () => {
    render(<NewsMarketQualityHUD data={mockNews} />);

    expect(screen.getByText("CALENDAR HEALTHY")).toBeInTheDocument();
    expect(screen.getByText("OUTSIDE_BLACKOUT")).toBeInTheDocument();
    expect(screen.getByText("US Non-Farm Payrolls")).toBeInTheDocument();
    expect(screen.getByText("$0.25")).toBeInTheDocument();
  });

  it("renders blocked state during active blackout", () => {
    const blockedNews: NewsStatusData = {
      ...mockNews,
      blackout_state: "PRE_EVENT_RESTRICTION",
      is_trading_blocked: true,
      blackout_reason: "Approaching high-impact Non-Farm Payrolls",
    };

    render(<NewsMarketQualityHUD data={blockedNews} />);

    expect(screen.getByText("PRE_EVENT_RESTRICTION")).toBeInTheDocument();
    expect(screen.getByText("Trading strictly blocked by news window")).toBeInTheDocument();
  });
});
