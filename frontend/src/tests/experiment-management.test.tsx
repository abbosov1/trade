import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { ExperimentManagementWorkspace } from "@/components/terminal/ExperimentManagementWorkspace";
import * as api from "@/lib/api";
import {
  CostModelProfileData,
  DatasetCatalogEntryData,
  ExperimentCompareResponse,
  ExperimentRecordData,
  ExperimentRevisionData,
} from "@/lib/types";

vi.mock("@/lib/api");

const MOCK_DATASETS: DatasetCatalogEntryData[] = [
  {
    dataset_id: "ds_xauusd_m5_6e4730a0eb7b99a2",
    dataset_revision: 3,
    dataset_version: "3.0.0",
    dataset_sha256:
      "c2236ea818b44fe9e3959034526d64f72e9e1556baebc02cf2f88d5fdab0f67f",
    instrument: "XAUUSD",
    timeframe: "M5",
    sample_start_utc: "2026-11-17T11:20:00+00:00",
    sample_end_utc: "2026-11-24T11:30:00+00:00",
    data_quality_status: "INSUFFICIENT_FOR_MODEL_TRAINING",
    eligibility_status: "EXPLORATORY_ONLY_INSUFFICIENT_CONFIRMATORY",
    confirmatory_evaluation_eligible: false,
    eligible_bars_retained: 34,
    manifest_source_path: "data/research_datasets/XAUUSD/M5/revision_3/manifest.json",
    is_synthetic: false,
    provenance_notes: "Phase 14 Manifest",
  },
];

const MOCK_COST_MODELS: CostModelProfileData[] = [
  {
    cost_model_id: "conservative_spot_gold",
    cost_model_version: "2.0.0",
    cost_model_fingerprint: "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
    commission_per_ounce_usd: 0.05,
    slippage_per_ounce_usd: 0.1,
    total_friction_per_ounce_usd: 0.15,
    parameters: {},
  },
];

const MOCK_DRAFT_EXPERIMENT: ExperimentRecordData = {
  id: "exp-1",
  experiment_code: "EXP-XAUUSD-20261201-0001-ABCD",
  name: "Synthetic XAUUSD MeanRev Draft",
  description: "Test draft experiment",
  status: "DRAFT",
  instrument: "XAUUSD",
  strategy_id: "xauusd_regime_trend",
  strategy_version: "1.0.0",
  timeframe: "M5",
  dataset_id: "ds_xauusd_m5_6e4730a0eb7b99a2",
  dataset_revision: 3,
  dataset_sha256:
    "c2236ea818b44fe9e3959034526d64f72e9e1556baebc02cf2f88d5fdab0f67f",
  sample_start_utc: "2026-11-17T11:20:00+00:00",
  sample_end_utc: "2026-11-24T11:30:00+00:00",
  data_quality_status: "INSUFFICIENT_FOR_MODEL_TRAINING",
  eligibility_status: "EXPLORATORY_ONLY_INSUFFICIENT_CONFIRMATORY",
  provenance_validation_status: "PASSED",
  provenance_checks_json: {
    is_valid: true,
    validation_status: "PASSED",
    checks: {
      protected_exclusion: true,
      allowlist_match: true,
      revision_match: true,
      sha256_match: true,
      instrument_match: true,
      timeframe_match: true,
      date_range_valid: true,
    },
  },
  entry_config: { ema_fast: 9, ema_slow: 21 },
  exit_config: { tp_atr: 2.2, sl_atr: 1.2 },
  risk_config: { risk_per_trade_pct: 0.01 },
  cost_model_id: "conservative_spot_gold",
  cost_model_version: "2.0.0",
  cost_model_fingerprint: "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
  stat_config: { confidence_level: 0.95, bootstrap_replications: 1000 },
  stat_config_fingerprint: "statfp1234567890",
  annualization_config: { mode: "DAILY_252", periods_per_year: 252 },
  random_seed: 42,
  software_git_commit: "deadbeef123456",
  software_git_branch: "main",
  software_git_dirty: true,
  config_fingerprint: "99887766554433221100ffeeddccbbaa99887766554433221100ffeeddccbbaa",
  current_revision: 1,
  parent_experiment_id: null,
  execution_evidence_json: null,
  is_locked: false,
  created_by: "trader@institutional-quant.com",
  updated_by: "trader@institutional-quant.com",
  created_at_utc: "2026-12-01T08:00:00+00:00",
  updated_at_utc: "2026-12-01T08:00:00+00:00",
  result: null,
};

const MOCK_SECOND_EXPERIMENT: ExperimentRecordData = {
  ...MOCK_DRAFT_EXPERIMENT,
  id: "exp-2",
  experiment_code: "EXP-XAUUSD-20261201-0002-EFGH",
  name: "Synthetic XAUUSD MeanRev Clone",
  random_seed: 99,
  config_fingerprint: "11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff",
};

const MOCK_REVISIONS: ExperimentRevisionData[] = [
  {
    id: "rev-1",
    experiment_id: "exp-1",
    revision_number: 1,
    action: "CREATED",
    previous_status: null,
    new_status: "DRAFT",
    config_fingerprint: MOCK_DRAFT_EXPERIMENT.config_fingerprint,
    configuration_snapshot: {},
    diff_summary: null,
    change_reason: "Initial experiment configuration created",
    actor: "trader@institutional-quant.com",
    created_at_utc: "2026-12-01T08:00:00+00:00",
  },
];

describe("Phase 15.4.3 — ExperimentManagementWorkspace", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.fetchAllowlistedDatasets).mockResolvedValue(MOCK_DATASETS);
    vi.mocked(api.fetchApprovedCostModels).mockResolvedValue(MOCK_COST_MODELS);
    vi.mocked(api.fetchExperimentHistory).mockResolvedValue(MOCK_REVISIONS);
  });

  it("renders honest empty states without fabricating equity curves when zero experiments exist", async () => {
    vi.mocked(api.fetchExperiments).mockResolvedValue([]);
    render(<ExperimentManagementWorkspace />);

    await waitFor(() => {
      expect(screen.getByText(/No Registered Experiments Found/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/COMPLETED: 0 \/ 0/i)).toBeInTheDocument();
  });

  it("displays experiment provenance checks, SHA-256 fingerprint, and unexecuted results disclosure", async () => {
    vi.mocked(api.fetchExperiments).mockResolvedValue([MOCK_DRAFT_EXPERIMENT]);
    render(<ExperimentManagementWorkspace />);

    await waitFor(() => {
      expect(screen.getAllByText(/Synthetic XAUUSD MeanRev Draft/i).length).toBeGreaterThan(0);
    });
    expect(screen.getByText(/NO VERIFIED EXECUTION EVIDENCE/i)).toBeInTheDocument();
    expect(screen.getByText(/protected_exclusion/i)).toBeInTheDocument();
    expect(screen.getByText(/allowlist_match/i)).toBeInTheDocument();
  });

  it("creates a new experiment from the Create Experiment tab using allowlisted dataset and cost model", async () => {
    vi.mocked(api.fetchExperiments).mockResolvedValue([]);
    vi.mocked(api.createExperiment).mockResolvedValue(MOCK_DRAFT_EXPERIMENT);

    render(<ExperimentManagementWorkspace token="fake-jwt" />);
    await waitFor(() => {
      expect(screen.getByText(/New Experiment/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText(/New Experiment/i));
    const nameInput = screen.getByPlaceholderText(/XAUUSD M5 Regime Breakout Rev3/i);
    fireEvent.change(nameInput, { target: { value: "Synthetic Draft Creation" } });

    fireEvent.click(screen.getByText(/Create Draft Experiment/i));

    await waitFor(() => {
      expect(api.createExperiment).toHaveBeenCalledTimes(1);
    });
    expect(vi.mocked(api.createExperiment).mock.calls[0][0]).toMatchObject({
      name: "Synthetic Draft Creation",
      instrument: "XAUUSD",
      dataset_id: "ds_xauusd_m5_6e4730a0eb7b99a2",
      dataset_revision: 3,
      cost_model_id: "conservative_spot_gold",
    });
  });

  it("inspects append-only revision history and blocks ranking on incomparable experiments", async () => {
    vi.mocked(api.fetchExperiments).mockResolvedValue([
      MOCK_DRAFT_EXPERIMENT,
      MOCK_SECOND_EXPERIMENT,
    ]);
    const mockCmp: ExperimentCompareResponse = {
      baseline_experiment_id: "exp-1",
      is_comparable: false,
      ranking_permitted: false,
      cost_models_differ: false,
      incomparability_reasons: [
        "NO_VERIFIED_RESULTS: Ranking disabled because experiments lack verified execution results.",
      ],
      experiments: [
        {
          experiment_id: "exp-1",
          experiment_code: MOCK_DRAFT_EXPERIMENT.experiment_code,
          name: MOCK_DRAFT_EXPERIMENT.name,
          status: "DRAFT",
          config_fingerprint: MOCK_DRAFT_EXPERIMENT.config_fingerprint,
          provenance: { dataset_id: "ds_xauusd_m5_6e4730a0eb7b99a2", dataset_revision: 3 },
          cost_model: MOCK_COST_MODELS[0],
          statistical_config: {},
          annualization_config: {},
          diff_vs_baseline: {},
          verified_result: null,
        },
        {
          experiment_id: "exp-2",
          experiment_code: MOCK_SECOND_EXPERIMENT.experiment_code,
          name: MOCK_SECOND_EXPERIMENT.name,
          status: "DRAFT",
          config_fingerprint: MOCK_SECOND_EXPERIMENT.config_fingerprint,
          provenance: { dataset_id: "ds_xauusd_m5_6e4730a0eb7b99a2", dataset_revision: 3 },
          cost_model: MOCK_COST_MODELS[0],
          statistical_config: {},
          annualization_config: {},
          diff_vs_baseline: { random_seed: { from: 42, to: 99 } },
          verified_result: null,
        },
      ],
    };
    vi.mocked(api.compareExperiments).mockResolvedValue(mockCmp);

    render(<ExperimentManagementWorkspace />);
    await waitFor(() => {
      expect(screen.getAllByText(/EXP-XAUUSD-20261201-0001-ABCD/i).length).toBeGreaterThan(0);
    });

    // Version History Tab
    fireEvent.click(screen.getByText(/Version History/i));
    await waitFor(() => {
      expect(screen.getByText(/DB-ENFORCED IMMUTABLE AUDIT LOG/i)).toBeInTheDocument();
      expect(screen.getByText(/Initial experiment configuration created/i)).toBeInTheDocument();
    });

    // Switch back to Registry and select both experiments for comparison
    fireEvent.click(screen.getByText(/Registry & Provenance/i));
    const cb1 = screen.getByLabelText(/Select EXP-XAUUSD-20261201-0001-ABCD for comparison/i);
    const cb2 = screen.getByLabelText(/Select EXP-XAUUSD-20261201-0002-EFGH for comparison/i);
    fireEvent.click(cb1);
    fireEvent.click(cb2);

    fireEvent.click(screen.getByText(/Compare Selected \(2\)/i));

    await waitFor(() => {
      expect(screen.getByText(/RANKING BLOCKED/i)).toBeInTheDocument();
    });
  });

  it("renders unified Phase 15.5 End-to-End Workflow Dossier linking provenance, validation, costs, and statistical uncertainty", async () => {
    vi.mocked(api.fetchExperiments).mockResolvedValue([MOCK_DRAFT_EXPERIMENT]);
    vi.mocked(api.fetchAllowlistedDatasets).mockResolvedValue(MOCK_DATASETS);
    vi.mocked(api.fetchApprovedCostModels).mockResolvedValue(MOCK_COST_MODELS);
    vi.mocked(api.fetchExperimentHistory).mockResolvedValue([]);
    vi.mocked(api.fetchExperimentWorkflowDossier).mockResolvedValue({
      experiment: {
        id: MOCK_DRAFT_EXPERIMENT.id,
        experiment_code: MOCK_DRAFT_EXPERIMENT.experiment_code,
        name: MOCK_DRAFT_EXPERIMENT.name,
        status: "DRAFT",
        is_locked: false,
        current_revision: 1,
        config_fingerprint: MOCK_DRAFT_EXPERIMENT.config_fingerprint,
        software_git_commit: "abc1234",
        software_git_branch: "main",
        software_git_dirty: false,
        random_seed: 42,
      },
      dataset_provenance: {
        dataset_id: MOCK_DRAFT_EXPERIMENT.dataset_id,
        dataset_revision: 3,
        dataset_sha256: MOCK_DRAFT_EXPERIMENT.dataset_sha256,
        instrument: "XAUUSD",
        timeframe: "M5",
        sample_start_utc: MOCK_DRAFT_EXPERIMENT.sample_start_utc,
        sample_end_utc: MOCK_DRAFT_EXPERIMENT.sample_end_utc,
        data_quality_status: "INSUFFICIENT_FOR_MODEL_TRAINING",
        eligibility_status: "EXPLORATORY_ONLY",
        provenance_validation_status: "PASSED",
        confirmatory_evaluation_eligible: false,
        checks: { allowlist_match: true, sha256_match: true },
      },
      validation_stage: {
        linked_plans_count: 1,
        has_ready_leak_free_plan: true,
        has_blocked_plan: false,
        is_stale: false,
        latest_plan: {
          id: "vp-1",
          split_method: "EXPANDING_WINDOW",
          status: "READY",
          is_leak_free: true,
          total_folds: 4,
          config_fingerprint: "a".repeat(64),
          embargo_fingerprint: "b".repeat(64),
          leakage_findings: [],
          folds_summary: [],
          methodology_disclosures: [],
        },
        methodology_disclosures: [],
      },
      cost_model_stage: {
        ...MOCK_COST_MODELS[0],
        financing_is_configured: false,
        financing_disclosure:
          "NO_SWAP_RATES_CONFIGURED: Overnight rollover positions fail closed to UNAVAILABLE_COST.",
      },
      statistical_stage: {
        stat_config: { confidence_level: 0.95, bootstrap_method: "STATIONARY", bootstrap_replications: 1000 },
        stat_config_fingerprint: MOCK_DRAFT_EXPERIMENT.stat_config_fingerprint,
        annualization_config: { mode: "DAILY_252" },
        uncertainty_disclosure: "Naive IID tests rejected in favor of Newey-West HAC and Stationary Bootstrap.",
      },
      results_stage: {
        has_verified_result: false,
        status: "NO_VERIFIED_EXECUTION_EVIDENCE",
      },
      workflow_gates: [
        { stage: "dataset_metadata", label: "1. Dataset Metadata & SHA-256 Provenance", status: "PASSED", detail: "OK" },
        { stage: "execution_results", label: "6. Execution Evidence & Approved Research Result", status: "UNEXECUTED", detail: "NO VERIFIED EXECUTION EVIDENCE" },
      ],
      can_mark_ready: true,
      can_complete: false,
      blocking_reasons: ["PREREQUISITE: Experiment status is DRAFT"],
    });

    render(<ExperimentManagementWorkspace />);
    await waitFor(() => {
      expect(screen.getAllByText(/EXP-XAUUSD-20261201-0001-ABCD/i).length).toBeGreaterThan(0);
    });

    fireEvent.click(screen.getByText(/End-to-End Dossier/i));
    await waitFor(() => {
      expect(screen.getByText(/End-to-End Quantitative Research Dossier/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/NO_SWAP_RATES_CONFIGURED/i)).toBeInTheDocument();
    expect(screen.getByText(/Newey-West HAC and Stationary Bootstrap/i)).toBeInTheDocument();
    expect(screen.getByText(/EXPANDING_WINDOW · READY/i)).toBeInTheDocument();
  });
});
