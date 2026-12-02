import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ValidationWorkspace } from "@/components/terminal/ValidationWorkspace";
import * as api from "@/lib/api";
import {
  ExperimentRecordData,
  ValidationPlanData,
  ValidationPlanPreviewResponse,
} from "@/lib/types";

vi.mock("@/lib/api");

const MOCK_EXPERIMENTS: ExperimentRecordData[] = [
  {
    id: "exp-1111-2222-3333-444444444444",
    experiment_code: "EXP-TEST-001",
    name: "XAUUSD Synthetic Validation Study",
    description: null,
    status: "READY",
    instrument: "XAUUSD",
    strategy_id: "mean_reversion_v1",
    strategy_version: "1.0.0",
    timeframe: "M5",
    dataset_id: "SYNTHETIC_VALIDATION_FIXTURE_ONLY",
    dataset_revision: 1,
    dataset_sha256: "a".repeat(64),
    sample_start_utc: "2024-01-01T00:00:00+00:00",
    sample_end_utc: "2024-01-11T00:00:00+00:00",
    data_quality_status: "SYNTHETIC_VALID",
    eligibility_status: "SYNTHETIC_INFRA_TEST",
    provenance_validation_status: "VALID",
    provenance_checks_json: { is_valid: true },
    entry_config: {},
    exit_config: {},
    risk_config: {},
    cost_model_id: "conservative_spot_gold",
    cost_model_version: "2.0.0",
    cost_model_fingerprint: "b".repeat(64),
    stat_config: {},
    stat_config_fingerprint: "c".repeat(64),
    annualization_config: {},
    random_seed: 42,
    software_git_commit: "abc1234",
    software_git_branch: "main",
    software_git_dirty: false,
    config_fingerprint: "d".repeat(64),
    current_revision: 1,
    parent_experiment_id: null,
    execution_evidence_json: null,
    is_locked: false,
    created_by: "pytest",
    updated_by: "pytest",
    created_at_utc: "2026-12-01T00:00:00+00:00",
    updated_at_utc: "2026-12-01T00:00:00+00:00",
    result: null,
  },
];

const MOCK_PREVIEW_READY: ValidationPlanPreviewResponse = {
  validation_id: "val_preview_001",
  experiment_id: null,
  dataset_id: "SYNTHETIC_VALIDATION_FIXTURE_ONLY",
  dataset_revision: 1,
  dataset_sha256: "0".repeat(64),
  split_config: { split_method: "EXPANDING_WINDOW", shuffle: false },
  split_config_fingerprint: "e1e2e3e4e5e6e7e8".repeat(4),
  embargo_fingerprint: "f1f2f3f4f5f6f7f8".repeat(4),
  software_version: "phase15.4.4",
  software_git_commit: "5955a09d",
  overall_status: "READY",
  is_leak_free: true,
  total_observations: 960,
  folds: [
    {
      fold_id: "fold_00",
      fold_index: 0,
      split_method: "EXPANDING_WINDOW",
      train_interval_utc: ["2024-01-01T00:00:00+00:00", "2024-01-03T00:00:00+00:00"],
      validation_interval_utc: ["2024-01-03T00:00:00+00:00", "2024-01-04T00:00:00+00:00"],
      test_interval_utc: ["2024-01-04T02:00:00+00:00", "2024-01-04T14:00:00+00:00"],
      raw_train_count: 192,
      train_count: 184,
      validation_count: 96,
      test_count: 48,
      purged_count: 8,
      embargoed_count: 8,
      label_overlap_count: 8,
      purged_interval_utc: ["2024-01-02T22:00:00+00:00", "2024-01-03T00:00:00+00:00"],
      embargoed_interval_utc: ["2024-01-04T00:00:00+00:00", "2024-01-04T02:00:00+00:00"],
      leakage_findings: [],
      is_leak_free: true,
      status: "VALID",
      dataset_fingerprint: "0".repeat(64),
      split_config_fingerprint: "e1e2e3e4e5e6e7e8".repeat(4),
    },
  ],
  global_leakage_findings: [],
  methodology_disclosures: [
    "Chronological walk-forward validation only; random shuffling is strictly prohibited.",
  ],
  created_at_utc: "2026-12-01T10:00:00+00:00",
};

const MOCK_PREVIEW_BLOCKED: ValidationPlanPreviewResponse = {
  ...MOCK_PREVIEW_READY,
  overall_status: "BLOCKED",
  is_leak_free: false,
  global_leakage_findings: [
    {
      check_code: "PREPROCESSING_OUTSIDE_TRAINING",
      severity: "CRITICAL",
      message: "Preprocessor 'StandardScaler' was fitted on 'FULL_DATASET' instead of strictly 'TRAIN_ONLY'.",
      affected_count: 960,
      affected_indices: [],
      fold_id: null,
    },
  ],
};

const MOCK_PERSISTED_PLAN: ValidationPlanData = {
  id: "plan-9999-8888",
  experiment_id: "exp-1111-2222-3333-444444444444",
  dataset_id: "SYNTHETIC_VALIDATION_FIXTURE_ONLY",
  dataset_revision: 1,
  dataset_sha256: "a".repeat(64),
  split_method: "EXPANDING_WINDOW",
  train_window_seconds: 172800,
  validation_window_seconds: 86400,
  test_window_seconds: 43200,
  step_seconds: 86400,
  train_val_gap_seconds: 0,
  val_test_gap_seconds: 0,
  purge_config_json: {
    enabled: true,
    purge_on_label_overlap: true,
    purge_on_info_availability: true,
    safety_margin_seconds: 0,
  },
  embargo_config_json: {
    mode: "TIME_BASED",
    embargo_duration_seconds: 7200,
    embargo_observations: null,
    label_horizon_multiplier: 1.0,
    justification: "Time-based embargo buffer.",
  },
  embargo_fingerprint: "f1f2f3f4f5f6f7f8".repeat(4),
  random_seed: 42,
  software_version: "phase15.4.4",
  software_git_commit: "5955a09d",
  config_fingerprint: "e1e2e3e4e5e6e7e8".repeat(4),
  status: "READY",
  is_leak_free: true,
  total_folds: 1,
  folds_summary_json: MOCK_PREVIEW_READY.folds,
  leakage_findings_json: [],
  methodology_disclosures_json: MOCK_PREVIEW_READY.methodology_disclosures,
  execution_evidence_json: null,
  created_by: "pytest",
  created_at_utc: "2026-12-01T10:05:00+00:00",
  updated_at_utc: "2026-12-01T10:05:00+00:00",
};

describe("ValidationWorkspace (Phase 15.4.4)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchExperiments).mockResolvedValue(MOCK_EXPERIMENTS);
    vi.mocked(api.fetchValidationPlans).mockResolvedValue([]);
    vi.mocked(api.previewSyntheticValidationPlan).mockResolvedValue(MOCK_PREVIEW_READY);
    vi.mocked(api.createValidationPlan).mockResolvedValue(MOCK_PERSISTED_PLAN);
  });

  it("renders fold timeline with purge/embargo counts and honest empty execution state", async () => {
    render(<ValidationWorkspace />);

    await waitFor(() => {
      expect(screen.getByText("fold_00")).toBeInTheDocument();
    });

    expect(screen.getByText("EXPANDING_WINDOW")).toBeInTheDocument();
    expect(screen.getByText("8P / 8E")).toBeInTheDocument();
    expect(screen.getByText("Zero Leakage Violations Detected")).toBeInTheDocument();
    expect(screen.getByText("NO VERIFIED EXECUTION EVIDENCE")).toBeInTheDocument();
    expect(screen.queryByText(/Sharpe Ratio/i)).not.toBeInTheDocument();
  });

  it("displays BLOCKED leakage findings when FULL_DATASET preprocessor scope is audited", async () => {
    vi.mocked(api.previewSyntheticValidationPlan)
      .mockResolvedValueOnce(MOCK_PREVIEW_READY)
      .mockResolvedValueOnce(MOCK_PREVIEW_BLOCKED);

    render(<ValidationWorkspace />);

    await waitFor(() => {
      expect(screen.getByText("fold_00")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Split & Embargo Designer"));

    const select = screen.getByDisplayValue("TRAIN_ONLY (Leak-Free)");
    fireEvent.change(select, { target: { value: "FULL_DATASET" } });

    expect(
      screen.getByText(/Fitting scalers or selectors on FULL_DATASET induces statistical leakage/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByText("Run Synthetic Audit & View Timeline"));

    await waitFor(() => {
      expect(screen.getByText("PREPROCESSING_OUTSIDE_TRAINING")).toBeInTheDocument();
    });
    expect(screen.getAllByText("BLOCKED").length).toBeGreaterThan(0);
  });

  it("binds and persists validation plan to registered experiment", async () => {
    render(<ValidationWorkspace token="dev-token" />);

    await waitFor(() => {
      expect(screen.getByText("fold_00")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Bind & Save Plan"));

    await waitFor(() => {
      expect(api.createValidationPlan).toHaveBeenCalledTimes(1);
    });

    expect(screen.getByText(/Persisted Plans \(1\)/i)).toBeInTheDocument();
    expect(screen.getAllByText(/PERSISTED PLAN/i).length).toBeGreaterThan(0);
  });
});
