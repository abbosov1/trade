import React from "react";
import { render, screen, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { TimezoneProvider, useTimezone } from "@/context/TimezoneContext";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { NewsMarketQualityHUD } from "@/components/terminal/NewsMarketQualityHUD";
import { TIMEZONE_STORAGE_KEY } from "@/lib/timezone";
import { QuoteData, NewsStatusData } from "@/lib/types";

describe("Phase 9.5.2.4 Timezone Context & UI Integration", () => {
  const mockQuote: QuoteData = {
    symbol: "XAUUSD",
    timestamp: "2026-11-17T13:30:00Z",
    bid: 2650.1,
    ask: 2650.35,
    spread: 0.25,
    last_price: 2650.2,
    session: "London / New York Overlap",
  };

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
        scheduled_at_utc: "2026-11-17T13:30:00Z",
        impact_severity: "HIGH",
        event_status: "SCHEDULED",
      },
    ],
  };

  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("renders default timezone as Asia/Tashkent and displays Tashkent local time", () => {
    render(
      <TimezoneProvider>
        <TerminalHeader
          symbol="XAUUSD"
          timeframe="M5"
          onTimeframeChange={vi.fn()}
          quote={mockQuote}
        />
      </TimezoneProvider>
    );

    const selector = screen.getByTestId("timezone-selector") as HTMLSelectElement;
    expect(selector.value).toBe("Asia/Tashkent");

    // Tashkent is UTC+5: 13:30:00 UTC -> 18:30:00 UZT
    expect(screen.getByText("18:30:00 UZT")).toBeInTheDocument();
  });

  it("allows switching timezone and updates displayed timestamps and localStorage", () => {
    render(
      <TimezoneProvider>
        <TerminalHeader
          symbol="XAUUSD"
          timeframe="M5"
          onTimeframeChange={vi.fn()}
          quote={mockQuote}
        />
      </TimezoneProvider>
    );

    const selector = screen.getByTestId("timezone-selector") as HTMLSelectElement;

    // Change to UTC
    fireEvent.change(selector, { target: { value: "UTC" } });

    expect(selector.value).toBe("UTC");
    expect(localStorage.getItem(TIMEZONE_STORAGE_KEY)).toBe("UTC");
    expect(screen.getByText("13:30:00 UTC")).toBeInTheDocument();

    // Change to America/New_York (winter: UTC-5 -> 08:30:00 EST)
    fireEvent.change(selector, { target: { value: "America/New_York" } });
    expect(selector.value).toBe("America/New_York");
    expect(localStorage.getItem(TIMEZONE_STORAGE_KEY)).toBe("America/New_York");
    expect(screen.getByText("08:30:00 EST")).toBeInTheDocument();
  });

  it("hydrates saved timezone from localStorage on mount", () => {
    localStorage.setItem(TIMEZONE_STORAGE_KEY, "Europe/London");

    render(
      <TimezoneProvider>
        <TerminalHeader
          symbol="XAUUSD"
          timeframe="M5"
          onTimeframeChange={vi.fn()}
          quote={mockQuote}
        />
      </TimezoneProvider>
    );

    const selector = screen.getByTestId("timezone-selector") as HTMLSelectElement;
    expect(selector.value).toBe("Europe/London");
    // London in November is GMT: 13:30:00 GMT
    expect(screen.getByText("13:30:00 GMT")).toBeInTheDocument();
  });

  it("renders market session schedule in Tashkent local time by default in News HUD", () => {
    render(
      <TimezoneProvider>
        <NewsMarketQualityHUD data={mockNews} />
      </TimezoneProvider>
    );

    // Verifies the exact market sessions requested in Phase 9.5.2.4
    expect(screen.getByText("Session Schedule (UZT)")).toBeInTheDocument();
    expect(screen.getByText("13:00")).toBeInTheDocument(); // London Open (13:00 Tashkent)
    expect(screen.getByText("18:30")).toBeInTheDocument(); // London/NY Overlap (18:30 Tashkent)
    expect(screen.getByText("19:30")).toBeInTheDocument(); // NYSE Open (19:30 Tashkent)

    // Upcoming event formatted in Tashkent time
    expect(screen.getByText("2026-11-17 18:30 UZT")).toBeInTheDocument();
  });

  it("safely falls back to Asia/Tashkent when rendered without TimezoneProvider", () => {
    function TestConsumer() {
      const { timezone } = useTimezone();
      return <div data-testid="tz-val">{timezone}</div>;
    }

    render(<TestConsumer />);
    expect(screen.getByTestId("tz-val")).toHaveTextContent("Asia/Tashkent");
  });
});
