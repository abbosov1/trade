import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MLResearchWorkspace } from "@/components/terminal/MLResearchWorkspace";
import * as api from "@/lib/api";

vi.mock("@/lib/api");

const MOCK_FEATURES = {
  feature_count: 2,
  feature_set_fingerprint: "f".repeat(64),
  features: [
    {
      feature_id: "atr_14",
      name: "Average True Range (14)",
      version: "1.0.0",
      category: "VOLATILITY",
      mathematical_definition: "Wilder/SMA 14-bar mean of TR_t",
      input_dependencies: ["high", "low", "close"],
      lookback_window_bars: 14,
      timeframe: "M5",
      observation_timestamp_contract: "Bar close timestamp t_obs in canonical UTC",
      information_availability_rule: "Available at bar completion (t_avail >= t_obs)",
      warmup_bars: 15,
      missing_data_policy: "PROPAGATE_NAN",
      causal_validity_rules: ["Uses strictly observations <= t_obs"],
      is_categorical: false,
      requires_genuine_volume: false,
    },
    {
      feature_id: "spread_to_atr",
      name: "Spread Normalized by ATR(14)",
      version: "1.0.0",
      category: "SPREAD_MARKET_QUALITY",
      mathematical_definition: "S_t / max(ATR_14(t), eps)",
      input_dependencies: ["bid", "ask", "high", "low", "close"],
      lookback_window_bars: 14,
      timeframe: "M5",
      observation_timestamp_contract: "Bar close timestamp t_obs in canonical UTC",
      information_availability_rule: "Available at bar completion",
      warmup_bars: 15,
      missing_data_policy: "PROPAGATE_NAN",
      causal_validity_rules: ["Past-only"],
      is_categorical: false,
      requires_genuine_volume: false,
    },
  ],
};

const MOCK_LABELS = {
  supported_architectures: [
    {
      label_type: "TRIPLE_BARRIER",
      target_domain: "{-1, 0, +1}",
      interval_contract: "[t_entry >= t_obs + latency, t_exit <= t_vertical]",
      purging_rule: "Purge overlaps with validation start.",
      description: "ATR-scaled triple-barrier target.",
    },
  ],
};

const MOCK_ALGOS = {
  algorithms: {
    multinomial_logistic_regression: {
      family: "linear",
      supports_regression: false,
      supports_classification: true,
      default_hyperparameters: { C: 1.0 },
    },
  },
  imputers: ["MEDIAN", "MEAN"],
  scalers: ["STANDARD", "ROBUST"],
  feature_selectors: ["VARIANCE_THRESHOLD"],
  training_authorized: false,
  policy_notice: "Training disabled in Phase 16.0.",
};

describe("MLResearchWorkspace (Phase 16.0)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchMLFeatures).mockResolvedValue(MOCK_FEATURES);
    vi.mocked(api.fetchMLLabelArchitectures).mockResolvedValue(MOCK_LABELS);
    vi.mocked(api.fetchMLAlgorithmsCatalog).mockResolvedValue(MOCK_ALGOS);
    vi.mocked(api.fetchMLModelSpecifications).mockResolvedValue([]);
    vi.mocked(api.fetchExperiments).mockResolvedValue([]);
    vi.mocked(api.auditSyntheticMLFeatureCausality).mockResolvedValue({
      fixture_label: "SYNTHETIC_CAUSAL_PROBE_ONLY",
      num_bars: 60,
      warmup_excluded_bars: 27,
      max_warmup_required: 28,
      feature_set_fingerprint: "e".repeat(64),
      is_causal_and_leak_free: true,
      status: "CAUSAL_VERIFIED",
      findings: [],
    });
  });

  it("renders feature definitions, causality rules, and executes clean synthetic causal probe", async () => {
    render(<MLResearchWorkspace />);

    await waitFor(() => {
      expect(screen.getByText("atr_14")).toBeInTheDocument();
    });
    expect(screen.getByText("NO TRAINING RUNS")).toBeInTheDocument();
    expect(screen.getAllByText("W=15 · L=14").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByText("Run Synthetic Causality Probe"));

    await waitFor(() => {
      expect(screen.getByText("CAUSAL_VERIFIED")).toBeInTheDocument();
    });
  });

  it("displays labels, fold-aware preprocessing controls, and honest empty state on untraining models", async () => {
    render(<MLResearchWorkspace />);

    await waitFor(() => {
      expect(screen.getByText("atr_14")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText(/Labels & Fold Preprocessing/i));
    expect(screen.getByText("TRIPLE_BARRIER")).toBeInTheDocument();
    expect(screen.getByText("Strict TRAIN_ONLY Fit Invariant")).toBeInTheDocument();

    fireEvent.click(screen.getByText(/Model Specs \(0\)/i));
    expect(screen.getByText("NO TRAINED MODEL ARTIFACTS OR EVALUATION RESULTS")).toBeInTheDocument();
  });
});
