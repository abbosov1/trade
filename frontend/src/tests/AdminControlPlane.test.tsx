import React from "react";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AdminControlPlane } from "@/components/terminal/AdminControlPlane";
import * as api from "@/lib/api";
import { AdminSystemHealthData, AdminRiskPolicyData } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  fetchAdminSystemHealth: vi.fn(),
  fetchAdminRiskPolicy: vi.fn(),
  updateAdminRiskPolicy: vi.fn(),
  postAdminKillSwitch: vi.fn(),
  fetchAdminAuditLogs: vi.fn(),
  fetchAdminModels: vi.fn(),
}));

describe("AdminControlPlane", () => {
  const mockHealth: AdminSystemHealthData = {
    status: "healthy",
    timestamp: "2026-02-10T15:00:00Z",
    zero_budget_enforcement: {
      allow_paid_data: false,
      allow_paid_apis: false,
      allow_paid_cloud_services: false,
      trading_mode: "paper",
      live_trading_enabled: false,
      compliance_status: "100%_FREE_FIRST_COMPLIANT",
    },
    database: { engine: "sqlite", status: "healthy" },
    broadcaster: {
      status: "healthy",
      protocol: "WebSocket",
      endpoint: "/api/v1/ws",
      provenance: "LOCAL_SIMULATION",
    },
    risk_engine: {
      status: "active",
      is_halted: false,
      state_machine: "NORMAL",
      global_kill_switch: false,
      policy_fingerprint: "a1b2c3d4e5f60718",
    },
    news_calendar: { status: "healthy" },
    lifecycle_worker: { status: "active" },
  };

  const mockPolicy: AdminRiskPolicyData = {
    version: "v1.0",
    configuration_fingerprint: "a1b2c3d4e5f60718",
    policy_name: "CONFIRMED_INSTITUTIONAL_XAUUSD_V1",
    is_production_approved: true,
    parameters: {
      max_per_trade_risk_fraction: 0.01,
      max_portfolio_heat_fraction: 0.04,
      max_consecutive_losses: 3,
      max_quote_staleness_seconds: 5.0,
    },
    allowlisted_parameters: [
      "max_per_trade_risk_fraction",
      "max_portfolio_heat_fraction",
      "max_consecutive_losses",
      "max_quote_staleness_seconds",
    ],
    bounds: {
      max_per_trade_risk_fraction: { min: 0.001, max: 0.03 },
      max_portfolio_heat_fraction: { min: 0.01, max: 0.08 },
    },
    last_updated_at: "2026-02-10T14:00:00Z",
    approved_by_admin: "admin_initial",
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchAdminSystemHealth).mockResolvedValue(mockHealth);
    vi.mocked(api.fetchAdminRiskPolicy).mockResolvedValue(mockPolicy);
    vi.mocked(api.fetchAdminAuditLogs).mockResolvedValue([]);
    vi.mocked(api.fetchAdminModels).mockResolvedValue({ models: [], count: 0, active_inference_count: 0 });
  });

  it("renders diagnostics, risk policy governance, and killswitch", async () => {
    render(<AdminControlPlane />);

    expect(screen.getByText("Admin Risk & Infrastructure Control Plane")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText("100%_FREE_FIRST_COMPLIANT")).toBeInTheDocument();
      expect(screen.getByText("PLATFORM RUNNING")).toBeInTheDocument();
      expect(screen.getByText("Version: v1.0")).toBeInTheDocument();
    });

    expect(screen.getByRole("button", { name: /Latch Halt/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Clear Halt/i })).toBeInTheDocument();
  });

  it("opens killswitch modal when clicking Latch Halt", async () => {
    render(<AdminControlPlane />);

    await waitFor(() => {
      expect(screen.getByText("PLATFORM RUNNING")).toBeInTheDocument();
    });

    const haltButton = screen.getByRole("button", { name: /Latch Halt/i });
    fireEvent.click(haltButton);

    expect(screen.getByText("Confirm Emergency Platform Halt")).toBeInTheDocument();
  });
});
