import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { AuthModal } from "@/components/terminal/AuthModal";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { NewsMarketQualityHUD } from "@/components/terminal/NewsMarketQualityHUD";
import { MarketInfoSidebar } from "@/components/terminal/MarketInfoSidebar";
import { RiskSizingCalculator } from "@/components/terminal/RiskSizingCalculator";
import { TimezoneProvider } from "@/context/TimezoneContext";
import * as api from "@/lib/api";

describe("Phase 16.2.4.2 Frontend Governance & Technical Debt Remediation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("AuthModal authenticates user, writes localStorage auth_token, and loads user profile", async () => {
    const loginSpy = vi.spyOn(api, "loginWithCredentials").mockResolvedValue({
      access_token: "jwt_test_token_123",
      token_type: "bearer",
      expires_in_minutes: 60,
    });
    const meSpy = vi.spyOn(api, "fetchCurrentUser").mockResolvedValue({
      id: "user_1",
      email: "trader@quant.local",
      role: "trader",
      is_active: true,
      default_balance: 100000,
      default_risk_pct: 0.01,
      created_at: "2026-12-01T00:00:00Z",
    });

    const onAuthenticated = vi.fn();
    const onClose = vi.fn();

    render(
      <AuthModal isOpen={true} onClose={onClose} onAuthenticated={onAuthenticated} />
    );

    fireEvent.change(screen.getByLabelText(/Email Address/i), {
      target: { value: "trader@quant.local" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "StrongPassword123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Sign In to Workspace/i }));

    await waitFor(() => {
      expect(loginSpy).toHaveBeenCalledWith("trader@quant.local", "StrongPassword123!");
      expect(meSpy).toHaveBeenCalledWith("jwt_test_token_123");
      expect(window.localStorage.getItem("auth_token")).toBe("jwt_test_token_123");
      expect(onAuthenticated).toHaveBeenCalledTimes(1);
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });

  it("TerminalHeader exposes Sign In trigger when signed out and user email/Sign Out when authenticated", () => {
    const onOpenAuthModal = vi.fn();
    const onSignOut = vi.fn();

    const { rerender } = render(
      <TimezoneProvider>
        <TerminalHeader
          symbol="XAUUSD"
          timeframe="M5"
          onTimeframeChange={vi.fn()}
          authUser={null}
          onOpenAuthModal={onOpenAuthModal}
          onSignOut={onSignOut}
        />
      </TimezoneProvider>
    );

    const signInBtn = screen.getByTestId("btn-open-signin");
    fireEvent.click(signInBtn);
    expect(onOpenAuthModal).toHaveBeenCalledTimes(1);

    rerender(
      <TimezoneProvider>
        <TerminalHeader
          symbol="XAUUSD"
          timeframe="M5"
          onTimeframeChange={vi.fn()}
          authUser={{
            id: "u1",
            email: "admin@quant.local",
            role: "admin",
            is_active: true,
            default_balance: 100000,
            default_risk_pct: 0.01,
            created_at: "2026-12-01T00:00:00Z",
          }}
          onOpenAuthModal={onOpenAuthModal}
          onSignOut={onSignOut}
        />
      </TimezoneProvider>
    );

    expect(screen.getByText("admin@quant.local")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/Sign Out/i));
    expect(onSignOut).toHaveBeenCalledTimes(1);
  });

  it("NewsMarketQualityHUD prominently flags synthetic demo economic calendar", () => {
    render(
      <TimezoneProvider>
        <NewsMarketQualityHUD
          data={{
            provider_name: "institutional_mock_calendar",
            provider_status: "UNAVAILABLE",
            calendar_freshness_seconds: null,
            is_synthetic: true,
            provenance: "SYNTHETIC_DEMO_CALENDAR",
            disclaimer: "SYNTHETIC_DEMO_CALENDAR: Offline fixture schedule only.",
            blackout_state: "OUTSIDE_BLACKOUT",
            is_trading_blocked: false,
            is_spread_surge_active: false,
            current_spread: 0.25,
            baseline_spread: 0.25,
            expansion_ratio: 1.0,
            upcoming_events: [],
          }}
        />
      </TimezoneProvider>
    );

    expect(screen.getByText("SYNTHETIC DEMO CALENDAR")).toBeInTheDocument();
    expect(screen.getByText(/SYNTHETIC_DEMO_CALENDAR: Offline fixture schedule only./i)).toBeInTheDocument();
  });

  it("MarketInfoSidebar and RiskSizingCalculator separate Exness $0.00/lot spec from $5.00/lot paper assumption", () => {
    render(
      <TimezoneProvider>
        <MarketInfoSidebar
          isOpen={true}
          onToggle={vi.fn()}
          activeSymbol="XAUUSD"
          onSelectSymbol={vi.fn()}
          candles={[]}
        />
        <RiskSizingCalculator currentPrice={2650} symbol="XAUUSD" />
      </TimezoneProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: /^Contract$/i }));

    expect(screen.getByText(/Exness Demo Spec Comm:/i)).toBeInTheDocument();
    expect(screen.getByText("$0.00 / lot")).toBeInTheDocument();
    expect(screen.getByText(/Paper Sim Assumption:/i)).toBeInTheDocument();
    expect(screen.getByText("$5.00 / lot")).toBeInTheDocument();
    expect(screen.getByText(/Exness Demo spec: \$0\/lot/i)).toBeInTheDocument();
  });
});
