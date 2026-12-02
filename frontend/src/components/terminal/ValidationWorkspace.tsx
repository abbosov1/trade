"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  EmbargoMode,
  ExperimentRecordData,
  LeakageFindingData,
  SplitMethod,
  ValidationFoldSummary,
  ValidationPlanData,
  ValidationPlanPreviewResponse,
} from "@/lib/types";
import {
  createValidationPlan,
  fetchExperiments,
  fetchValidationPlans,
  previewSyntheticValidationPlan,
} from "@/lib/api";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  FileCheck2,
  FlaskConical,
  GitFork,
  Info,
  Layers,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sliders,
} from "lucide-react";

interface ValidationWorkspaceProps {
  token?: string;
}

type ValidationTab = "timeline" | "designer" | "plans" | "disclosures";

function shortHash(hash: string | null | undefined, len = 12): string {
  if (!hash) return "UNSET";
  return hash.slice(0, len);
}

function formatCompactUtc(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toISOString().replace("T", " ").slice(0, 16) + "Z";
  } catch {
    return iso;
  }
}

function computePctBounds(
  interval: [string, string] | null | undefined,
  globalStartMs: number,
  globalSpanMs: number
): { leftPct: number; widthPct: number } | null {
  if (!interval || globalSpanMs <= 0) return null;
  const s = new Date(interval[0]).getTime();
  const e = new Date(interval[1]).getTime();
  if (Number.isNaN(s) || Number.isNaN(e) || e <= s) return null;
  const leftPct = Math.max(0, Math.min(100, ((s - globalStartMs) / globalSpanMs) * 100));
  const rightPct = Math.max(leftPct + 1.2, Math.min(100, ((e - globalStartMs) / globalSpanMs) * 100));
  return { leftPct, widthPct: Math.max(1.2, rightPct - leftPct) };
}

const SEVERITY_BADGE: Record<string, string> = {
  CRITICAL: "bg-rose-950/70 text-rose-300 border-rose-700/60",
  HIGH: "bg-rose-950/50 text-rose-200 border-rose-600/50",
  WARNING: "bg-amber-950/70 text-amber-300 border-amber-700/60",
};

const PLAN_STATUS_BADGE: Record<string, string> = {
  READY: "bg-cyanAccent/15 text-cyanAccent border-cyanAccent/40",
  BLOCKED: "bg-rose-950/70 text-rose-300 border-rose-700/60",
  COMPLETED: "bg-emerald-950/70 text-emerald-300 border-emerald-700/60",
  DRAFT: "bg-slate-800/80 text-slate-300 border-slate-600/60",
  FAILED: "bg-amber-950/70 text-amber-300 border-amber-700/60",
  ARCHIVED: "bg-slate-900/90 text-slate-500 border-slate-700/50",
};

export function ValidationWorkspace({ token }: ValidationWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<ValidationTab>("timeline");
  const [experiments, setExperiments] = useState<ExperimentRecordData[]>([]);
  const [plans, setPlans] = useState<ValidationPlanData[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null);
  const [previewResult, setPreviewResult] = useState<ValidationPlanPreviewResponse | null>(null);
  const [viewSource, setViewSource] = useState<"preview" | "persisted">("preview");

  // Designer Configuration State (defaults to safe XAU/USD M5 synthetic structure)
  const [selectedExperimentId, setSelectedExperimentId] = useState<string>("");
  const [splitMethod, setSplitMethod] = useState<SplitMethod>("EXPANDING_WINDOW");
  const [trainHours, setTrainHours] = useState<number>(48);
  const [valHours, setValHours] = useState<number>(24);
  const [testHours, setTestHours] = useState<number>(12);
  const [stepHours, setStepHours] = useState<number>(24);
  const [trainValGapMin, setTrainValGapMin] = useState<number>(0);
  const [valTestGapMin, setValTestGapMin] = useState<number>(0);
  const [obsStepSec, setObsStepSec] = useState<number>(900);
  const [labelHorizonMin, setLabelHorizonMin] = useState<number>(120);
  const [maxFolds, setMaxFolds] = useState<number>(6);
  const [purgeEnabled, setPurgeEnabled] = useState<boolean>(true);
  const [purgeOnOverlap, setPurgeOnOverlap] = useState<boolean>(true);
  const [purgeOnInfoAvail, setPurgeOnInfoAvail] = useState<boolean>(true);
  const [safetyMarginSec, setSafetyMarginSec] = useState<number>(0);
  const [embargoMode, setEmbargoMode] = useState<EmbargoMode>("TIME_BASED");
  const [embargoMin, setEmbargoMin] = useState<number>(120);
  const [embargoObs, setEmbargoObs] = useState<number>(8);
  const [embargoMultiplier, setEmbargoMultiplier] = useState<number>(1.0);
  const [preprocessorScope, setPreprocessorScope] = useState<"TRAIN_ONLY" | "FULL_DATASET">("TRAIN_ONLY");
  const [featureColsText, setFeatureColsText] = useState<string>("ret_1, atr_14, ema_spread_9_21");
  const [randomSeed, setRandomSeed] = useState<number>(42);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isRunningPreview, setIsRunningPreview] = useState<boolean>(false);
  const [isPersisting, setIsPersisting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  const buildPayloadCommon = useCallback(() => {
    const features = featureColsText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    return {
      split_method: splitMethod,
      train_window_seconds: Math.max(60, trainHours * 3600),
      validation_window_seconds: Math.max(60, valHours * 3600),
      test_window_seconds: Math.max(0, testHours * 3600),
      step_seconds: stepHours > 0 ? stepHours * 3600 : null,
      train_val_gap_seconds: Math.max(0, trainValGapMin * 60),
      val_test_gap_seconds: Math.max(0, valTestGapMin * 60),
      max_folds: Math.max(1, Math.min(24, maxFolds)),
      shuffle: false,
      observation_step_seconds: Math.max(60, obsStepSec),
      label_horizon_seconds: Math.max(0, labelHorizonMin * 60),
      purge_config: {
        enabled: purgeEnabled,
        purge_on_label_overlap: purgeOnOverlap,
        purge_on_info_availability: purgeOnInfoAvail,
        safety_margin_seconds: Math.max(0, safetyMarginSec),
      },
      embargo_config: {
        mode: embargoMode,
        embargo_duration_seconds: Math.max(0, embargoMin * 60),
        embargo_observations: embargoMode === "OBSERVATION_BASED" ? Math.max(0, embargoObs) : null,
        label_horizon_multiplier: Math.max(0, embargoMultiplier),
        justification:
          embargoMode === "LABEL_HORIZON_AWARE"
            ? "Horizon-aware post-validation embargo isolating overlapping forward targets."
            : embargoMode === "OBSERVATION_BASED"
            ? "Fixed observation-count buffer isolating post-validation lag autocorrelation."
            : "Fixed UTC duration buffer isolating volatility clustering after validation windows.",
      },
      random_seed: randomSeed,
      preprocessor_scope: preprocessorScope,
      feature_columns: features.length > 0 ? features : null,
    };
  }, [
    splitMethod,
    trainHours,
    valHours,
    testHours,
    stepHours,
    trainValGapMin,
    valTestGapMin,
    maxFolds,
    obsStepSec,
    labelHorizonMin,
    purgeEnabled,
    purgeOnOverlap,
    purgeOnInfoAvail,
    safetyMarginSec,
    embargoMode,
    embargoMin,
    embargoObs,
    embargoMultiplier,
    randomSeed,
    preprocessorScope,
    featureColsText,
  ]);

  const runPreview = useCallback(async () => {
    setIsRunningPreview(true);
    setErrorMsg(null);
    try {
      const common = buildPayloadCommon();
      const selectedExp = experiments.find((e) => e.id === selectedExperimentId);
      const preview = await previewSyntheticValidationPlan({
        dataset_id: "SYNTHETIC_VALIDATION_FIXTURE_ONLY",
        dataset_revision: selectedExp ? selectedExp.dataset_revision : 1,
        dataset_sha256: selectedExp ? selectedExp.dataset_sha256 : "0".repeat(64),
        sample_start_utc: "2024-01-01T00:00:00Z",
        sample_end_utc: "2024-01-11T00:00:00Z",
        ...common,
      });
      setPreviewResult(preview);
      setViewSource("preview");
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to evaluate validation fold structure"
      );
    } finally {
      setIsRunningPreview(false);
    }
  }, [buildPayloadCommon, experiments, selectedExperimentId]);

  const loadInitial = useCallback(async () => {
    setIsLoading(true);
    setErrorMsg(null);
    try {
      const [expList, planList] = await Promise.all([
        fetchExperiments().catch(() => [] as ExperimentRecordData[]),
        fetchValidationPlans().catch(() => [] as ValidationPlanData[]),
      ]);
      setExperiments(expList);
      setPlans(planList);
      if (expList.length > 0) {
        setSelectedExperimentId((prev) => prev || expList[0].id);
      }
      if (planList.length > 0) {
        setSelectedPlanId((prev) => prev || planList[0].id);
      }
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load validation registry");
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

  // Run an initial deterministic preview once initial registry data settles
  useEffect(() => {
    if (!isLoading && !previewResult) {
      runPreview();
    }
  }, [isLoading, previewResult, runPreview]);

  const handlePersistPlan = async () => {
    if (!selectedExperimentId) {
      setErrorMsg("Select an Experiment from the Phase 15.4.3 Registry before saving a plan.");
      return;
    }
    setIsPersisting(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const common = buildPayloadCommon();
      const created = await createValidationPlan(
        {
          experiment_id: selectedExperimentId,
          ...common,
        },
        token
      );
      setPlans((prev) => [created, ...prev]);
      setSelectedPlanId(created.id);
      setViewSource("persisted");
      setActiveTab("timeline");
      setNoticeMsg(
        `Validation Plan ${created.id.slice(0, 8)} persisted (${created.status}, ${created.total_folds} folds, fingerprint ${shortHash(created.config_fingerprint)}).`
      );
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to persist validation plan");
    } finally {
      setIsPersisting(false);
    }
  };

  const activePersistedPlan = useMemo(
    () => plans.find((p) => p.id === selectedPlanId) || null,
    [plans, selectedPlanId]
  );

  // Unified display model driven either by live synthetic preview or selected DB plan
  const activeView = useMemo(() => {
    if (viewSource === "persisted" && activePersistedPlan) {
      const foldFindings = activePersistedPlan.folds_summary_json.flatMap(
        (f) => f.leakage_findings || []
      );
      return {
        sourceLabel: `PERSISTED PLAN · ${shortHash(activePersistedPlan.id, 8)}`,
        isSynthetic: false,
        status: activePersistedPlan.status,
        isLeakFree: activePersistedPlan.is_leak_free,
        splitMethod: String(activePersistedPlan.split_method),
        datasetId: activePersistedPlan.dataset_id,
        datasetSha256: activePersistedPlan.dataset_sha256,
        configFingerprint: activePersistedPlan.config_fingerprint,
        embargoFingerprint: activePersistedPlan.embargo_fingerprint,
        softwareVersion: activePersistedPlan.software_version,
        softwareCommit: activePersistedPlan.software_git_commit,
        folds: activePersistedPlan.folds_summary_json,
        findings: [
          ...activePersistedPlan.leakage_findings_json,
          ...foldFindings,
        ],
        disclosures: activePersistedPlan.methodology_disclosures_json,
        executionEvidence: activePersistedPlan.execution_evidence_json,
        experimentId: activePersistedPlan.experiment_id,
      };
    }
    if (previewResult) {
      const foldFindings = previewResult.folds.flatMap((f) => f.leakage_findings || []);
      return {
        sourceLabel: "SYNTHETIC STRUCTURAL PREVIEW",
        isSynthetic: true,
        status: previewResult.overall_status,
        isLeakFree: previewResult.is_leak_free,
        splitMethod: String(previewResult.split_config?.split_method || splitMethod),
        datasetId: previewResult.dataset_id,
        datasetSha256: previewResult.dataset_sha256,
        configFingerprint: previewResult.split_config_fingerprint,
        embargoFingerprint: previewResult.embargo_fingerprint,
        softwareVersion: previewResult.software_version,
        softwareCommit: previewResult.software_git_commit,
        folds: previewResult.folds,
        findings: [...previewResult.global_leakage_findings, ...foldFindings],
        disclosures: previewResult.methodology_disclosures,
        executionEvidence: null,
        experimentId: selectedExperimentId || null,
      };
    }
    return null;
  }, [viewSource, activePersistedPlan, previewResult, splitMethod, selectedExperimentId]);

  const timelineRange = useMemo(() => {
    if (!activeView || activeView.folds.length === 0) {
      return { minMs: 0, maxMs: 1, spanMs: 1 };
    }
    let minMs = Number.POSITIVE_INFINITY;
    let maxMs = Number.NEGATIVE_INFINITY;
    for (const f of activeView.folds) {
      const candidates = [
        f.train_interval_utc?.[0],
        f.train_interval_utc?.[1],
        f.validation_interval_utc?.[0],
        f.validation_interval_utc?.[1],
        f.test_interval_utc?.[0],
        f.test_interval_utc?.[1],
        f.embargoed_interval_utc?.[1],
      ];
      for (const c of candidates) {
        if (!c) continue;
        const t = new Date(c).getTime();
        if (!Number.isNaN(t)) {
          if (t < minMs) minMs = t;
          if (t > maxMs) maxMs = t;
        }
      }
    }
    if (!Number.isFinite(minMs) || !Number.isFinite(maxMs) || maxMs <= minMs) {
      return { minMs: 0, maxMs: 1, spanMs: 1 };
    }
    return { minMs, maxMs, spanMs: maxMs - minMs };
  }, [activeView]);

  const summaryStats = useMemo(() => {
    if (!activeView) {
      return { totalFolds: 0, totalPurged: 0, totalEmbargoed: 0, blockingCount: 0, warningCount: 0 };
    }
    const totalPurged = activeView.folds.reduce((acc, f) => acc + (f.purged_count || 0), 0);
    const totalEmbargoed = activeView.folds.reduce((acc, f) => acc + (f.embargoed_count || 0), 0);
    const blockingCount = activeView.findings.filter(
      (f) => f.severity === "CRITICAL" || f.severity === "HIGH"
    ).length;
    const warningCount = activeView.findings.filter((f) => f.severity === "WARNING").length;
    return {
      totalFolds: activeView.folds.length,
      totalPurged,
      totalEmbargoed,
      blockingCount,
      warningCount,
    };
  }, [activeView]);

  return (
    <div className="flex flex-col gap-4 p-4 md:p-6 bg-[#0B0E14] text-slate-100 min-h-full">
      {/* Header Banner */}
      <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 md:p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1.5">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold tracking-wide bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/35">
              <GitFork className="w-3.5 h-3.5" />
              PHASE 15.4.4 · WALK-FORWARD VALIDATION & LEAKAGE GUARD
            </span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-950/60 text-amber-300 border border-amber-700/50">
              <Lock className="w-3 h-3" />
              NO BACKTEST / ML TRAINING EXECUTION
            </span>
          </div>
          <h1 className="text-lg md:text-xl font-semibold text-slate-100 tracking-tight">
            Institutional Chronological Walk-Forward Validation
          </h1>
          <p className="text-xs text-slate-400 mt-1 max-w-3xl">
            Deterministic expanding, rolling, and fixed chronological splits with label-interval purging,
            post-boundary embargoes, and structural leakage verification bound to the Experiment Registry.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={runPreview}
            disabled={isRunningPreview}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 hover:bg-cyanAccent/25 transition-colors disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            {isRunningPreview ? "Auditing..." : "Audit Synthetic Splits"}
          </button>
          <button
            type="button"
            onClick={handlePersistPlan}
            disabled={isPersisting || !selectedExperimentId}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-gold/15 text-gold border border-gold/40 hover:bg-gold/25 transition-colors disabled:opacity-50"
          >
            <FileCheck2 className="w-3.5 h-3.5" />
            {isPersisting ? "Saving..." : "Bind & Save Plan"}
          </button>
          <button
            type="button"
            onClick={loadInitial}
            disabled={isLoading}
            aria-label="Refresh registry"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-slate-300 border border-slate-700 hover:bg-slate-800 transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Notices & Errors */}
      {errorMsg && (
        <div className="rounded-lg border border-rose-700/60 bg-rose-950/50 px-4 py-2.5 text-xs text-rose-200 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 text-rose-400 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}
      {noticeMsg && (
        <div className="rounded-lg border border-emerald-700/60 bg-emerald-950/50 px-4 py-2.5 text-xs text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          <span>{noticeMsg}</span>
        </div>
      )}

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-[#111620] border border-slate-800/90 w-full sm:w-auto">
          {(
            [
              { key: "timeline", label: "Fold Timeline & Leakage Audit", icon: Layers },
              { key: "designer", label: "Split & Embargo Designer", icon: Sliders },
              { key: "plans", label: `Persisted Plans (${plans.length})`, icon: Database },
              { key: "disclosures", label: "Methodology & Controls", icon: Info },
            ] as const
          ).map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => setActiveTab(t.key)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
                  active
                    ? "bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/35"
                    : "text-slate-400 hover:text-slate-200 border border-transparent"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {t.label}
              </button>
            );
          })}
        </div>

        {/* Source Switcher */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-slate-400">Active View:</span>
          <button
            type="button"
            onClick={() => setViewSource("preview")}
            className={`px-2.5 py-1 rounded border text-[11px] font-medium ${
              viewSource === "preview"
                ? "bg-cyanAccent/15 text-cyanAccent border-cyanAccent/40"
                : "bg-slate-900 text-slate-400 border-slate-800"
            }`}
          >
            Synthetic Preview
          </button>
          <button
            type="button"
            disabled={!activePersistedPlan}
            onClick={() => setViewSource("persisted")}
            className={`px-2.5 py-1 rounded border text-[11px] font-medium disabled:opacity-40 ${
              viewSource === "persisted"
                ? "bg-gold/15 text-gold border-gold/40"
                : "bg-slate-900 text-slate-400 border-slate-800"
            }`}
          >
            Saved Plan {activePersistedPlan ? `(${shortHash(activePersistedPlan.id, 6)})` : "(None)"}
          </button>
        </div>
      </div>

      {/* Top KPI Summary Strip */}
      {activeView && (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Integrity Gate</div>
            <div className="mt-1 flex items-center gap-1.5">
              {activeView.isLeakFree ? (
                <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
              ) : (
                <ShieldAlert className="w-4 h-4 text-rose-400 shrink-0" />
              )}
              <span
                className={`text-sm font-semibold ${
                  activeView.isLeakFree ? "text-emerald-300" : "text-rose-300"
                }`}
              >
                {activeView.status}
              </span>
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5 truncate">{activeView.sourceLabel}</div>
          </div>

          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Split Architecture</div>
            <div className="text-sm font-semibold text-cyanAccent mt-1 truncate">
              {activeView.splitMethod}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">Shuffle strictly OFF</div>
          </div>

          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Chronological Folds</div>
            <div className="text-sm font-semibold tabular-nums text-slate-100 mt-1">
              {summaryStats.totalFolds} Folds
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">Monotonic UTC sequence</div>
          </div>

          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Purged / Embargoed</div>
            <div className="text-sm font-semibold tabular-nums text-amber-300 mt-1">
              {summaryStats.totalPurged}P / {summaryStats.totalEmbargoed}E
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">Overlap & buffer exclusions</div>
          </div>

          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Leakage Findings</div>
            <div
              className={`text-sm font-semibold tabular-nums mt-1 ${
                summaryStats.blockingCount > 0 ? "text-rose-300" : "text-emerald-300"
              }`}
            >
              {summaryStats.blockingCount} Blocking · {summaryStats.warningCount} Warn
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">9 structural checks</div>
          </div>

          <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
            <div className="text-[11px] text-slate-400">Config SHA-256</div>
            <div className="text-sm font-mono text-gold mt-1 truncate">
              {shortHash(activeView.configFingerprint, 14)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5 truncate">
              Embargo: {shortHash(activeView.embargoFingerprint, 10)}
            </div>
          </div>
        </div>
      )}

      {/* TAB 1: TIMELINE & LEAKAGE AUDIT */}
      {activeTab === "timeline" && activeView && (
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
          {/* Left 2 cols: Chronological Fold Timeline */}
          <div className="xl:col-span-2 rounded-xl border border-slate-800/90 bg-[#111620] p-4 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div>
                <h2 className="text-sm font-semibold text-slate-100">
                  Chronological Fold Partition Timeline (UTC)
                </h2>
                <p className="text-[11px] text-slate-400">
                  Visualizes exact temporal isolation across Train, Purged, Validation, Embargo, and optional Test partitions.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-[10px]">
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-cyan-500/20 text-cyan-200 border border-cyan-500/40">
                  Train
                </span>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-amber-500/25 text-amber-200 border border-amber-500/50">
                  Purged
                </span>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-200 border border-emerald-500/40">
                  Validation
                </span>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-gold/20 text-gold border border-gold/40">
                  Embargo
                </span>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-indigo-500/25 text-indigo-200 border border-indigo-500/50">
                  Test
                </span>
              </div>
            </div>

            {activeView.folds.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-700 p-8 text-center text-xs text-slate-400">
                No folds fit inside the configured window span. Reduce train/validation window sizes in the Designer tab.
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                {activeView.folds.map((fold: ValidationFoldSummary) => {
                  const trainBox = computePctBounds(
                    fold.train_interval_utc,
                    timelineRange.minMs,
                    timelineRange.spanMs
                  );
                  const purgeBox = computePctBounds(
                    fold.purged_interval_utc,
                    timelineRange.minMs,
                    timelineRange.spanMs
                  );
                  const valBox = computePctBounds(
                    fold.validation_interval_utc,
                    timelineRange.minMs,
                    timelineRange.spanMs
                  );
                  const embargoBox = computePctBounds(
                    fold.embargoed_interval_utc,
                    timelineRange.minMs,
                    timelineRange.spanMs
                  );
                  const testBox = computePctBounds(
                    fold.test_interval_utc,
                    timelineRange.minMs,
                    timelineRange.spanMs
                  );

                  return (
                    <div
                      key={fold.fold_id}
                      className="rounded-lg border border-slate-800/80 bg-[#0B0E14] p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-slate-200 font-mono">
                            {fold.fold_id}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                              fold.is_leak_free
                                ? "bg-emerald-950/60 text-emerald-300 border-emerald-700/50"
                                : "bg-rose-950/60 text-rose-300 border-rose-700/50"
                            }`}
                          >
                            {fold.status}
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-400 tabular-nums">
                          Train <span className="text-cyanAccent font-medium">{fold.train_count}</span>
                          {fold.purged_count > 0 && (
                            <>
                              {" "}
                              (Purged <span className="text-amber-300">{fold.purged_count}</span>)
                            </>
                          )}{" "}
                          · Val <span className="text-emerald-300 font-medium">{fold.validation_count}</span>
                          {fold.embargoed_count > 0 && (
                            <>
                              {" "}
                              · Embargo <span className="text-gold">{fold.embargoed_count}</span>
                            </>
                          )}
                          {fold.test_count > 0 && (
                            <>
                              {" "}
                              · Test <span className="text-indigo-300 font-medium">{fold.test_count}</span>
                            </>
                          )}
                        </div>
                      </div>

                      {/* Relative chronological timeline track */}
                      <div className="relative h-6 w-full rounded bg-slate-900/90 border border-slate-800/80 overflow-hidden">
                        {trainBox && (
                          <div
                            title={`Train: ${fold.train_interval_utc[0]} -> ${fold.train_interval_utc[1]}`}
                            style={{ left: `${trainBox.leftPct}%`, width: `${trainBox.widthPct}%` }}
                            className="absolute top-1 bottom-1 rounded-sm bg-cyan-500/35 border border-cyan-400/60"
                          />
                        )}
                        {purgeBox && (
                          <div
                            title={`Purged Overlap: ${fold.purged_interval_utc?.[0]} -> ${fold.purged_interval_utc?.[1]}`}
                            style={{ left: `${purgeBox.leftPct}%`, width: `${purgeBox.widthPct}%` }}
                            className="absolute top-1 bottom-1 rounded-sm bg-amber-500/45 border border-amber-400/80"
                          />
                        )}
                        {valBox && (
                          <div
                            title={`Validation: ${fold.validation_interval_utc[0]} -> ${fold.validation_interval_utc[1]}`}
                            style={{ left: `${valBox.leftPct}%`, width: `${valBox.widthPct}%` }}
                            className="absolute top-1 bottom-1 rounded-sm bg-emerald-500/35 border border-emerald-400/60"
                          />
                        )}
                        {embargoBox && (
                          <div
                            title={`Embargo Buffer: ${fold.embargoed_interval_utc?.[0]} -> ${fold.embargoed_interval_utc?.[1]}`}
                            style={{ left: `${embargoBox.leftPct}%`, width: `${embargoBox.widthPct}%` }}
                            className="absolute top-1 bottom-1 rounded-sm bg-gold/35 border border-gold/75"
                          />
                        )}
                        {testBox && (
                          <div
                            title={`Test: ${fold.test_interval_utc?.[0]} -> ${fold.test_interval_utc?.[1]}`}
                            style={{ left: `${testBox.leftPct}%`, width: `${testBox.widthPct}%` }}
                            className="absolute top-1 bottom-1 rounded-sm bg-indigo-500/40 border border-indigo-400/70"
                          />
                        )}
                      </div>

                      <div className="mt-2 grid grid-cols-1 sm:grid-cols-3 gap-1.5 text-[10px] text-slate-400 font-mono">
                        <div className="truncate">
                          T: {formatCompactUtc(fold.train_interval_utc[0])} →{" "}
                          {formatCompactUtc(fold.train_interval_utc[1])}
                        </div>
                        <div className="truncate">
                          V: {formatCompactUtc(fold.validation_interval_utc[0])} →{" "}
                          {formatCompactUtc(fold.validation_interval_utc[1])}
                        </div>
                        <div className="truncate">
                          {fold.test_interval_utc
                            ? `Te: ${formatCompactUtc(fold.test_interval_utc[0])} → ${formatCompactUtc(
                                fold.test_interval_utc[1]
                              )}`
                            : "Te: Disabled (2-way split)"}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right Col: Leakage Findings & Honest Execution Status */}
          <div className="flex flex-col gap-4 min-w-0">
            <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4">
              <h2 className="text-sm font-semibold text-slate-100 mb-1">
                Leakage & Chronology Audit Findings
              </h2>
              <p className="text-[11px] text-slate-400 mb-3">
                Any <span className="text-rose-300 font-medium">CRITICAL / HIGH</span> finding marks the validation plan <span className="font-mono">BLOCKED</span> and prevents promotion.
              </p>

              {activeView.findings.length === 0 ? (
                <div className="rounded-lg border border-emerald-800/50 bg-emerald-950/30 p-3 text-xs text-emerald-200 flex items-start gap-2">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-semibold">Zero Leakage Violations Detected</div>
                    <div className="text-[11px] text-emerald-300/80 mt-0.5">
                      Strict monotonicity, purge boundaries, embargo isolation, feature column hygiene, and train-only preprocessor scoping verified.
                    </div>
                  </div>
                </div>
              ) : (
                <div className="flex flex-col gap-2 max-h-80 overflow-y-auto pr-1">
                  {activeView.findings.map((finding: LeakageFindingData, idx: number) => (
                    <div
                      key={`${finding.check_code}-${finding.fold_id || "global"}-${idx}`}
                      className="rounded-lg border border-slate-800 bg-[#0B0E14] p-2.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <span className="font-mono text-[11px] font-semibold text-slate-200 truncate">
                          {finding.check_code}
                        </span>
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border shrink-0 ${
                            SEVERITY_BADGE[finding.severity] || SEVERITY_BADGE.WARNING
                          }`}
                        >
                          {finding.severity}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-300 leading-relaxed">{finding.message}</p>
                      <div className="text-[10px] text-slate-500 mt-1 flex items-center justify-between">
                        <span>Scope: {finding.fold_id || "GLOBAL"}</span>
                        <span>Affected: {finding.affected_count}</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Honest Empty State for Strategy Execution Metrics */}
            <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4">
              <div className="flex items-center gap-2 mb-2">
                <FlaskConical className="w-4 h-4 text-gold" />
                <h2 className="text-sm font-semibold text-slate-100">
                  Execution Evidence & Performance Gate
                </h2>
              </div>
              {activeView.executionEvidence ? (
                <pre className="text-[11px] text-emerald-300 bg-[#0B0E14] p-2.5 rounded border border-slate-800 overflow-x-auto">
                  {JSON.stringify(activeView.executionEvidence, null, 2)}
                </pre>
              ) : (
                <div className="rounded-lg border border-dashed border-slate-700 bg-[#0B0E14] p-3 text-xs text-slate-400">
                  <div className="font-semibold text-slate-200 mb-1">
                    NO VERIFIED EXECUTION EVIDENCE
                  </div>
                  <p className="text-[11px] leading-relaxed">
                    Phase 15.4.4 provides chronological validation and leakage-prevention infrastructure only.
                    No strategy backtests, ML model fits, equity curves, or Sharpe figures are executed or fabricated here.
                  </p>
                </div>
              )}
              <div className="mt-3 pt-3 border-t border-slate-800/80 text-[11px] text-slate-400 space-y-1">
                <div className="flex justify-between gap-2">
                  <span>Dataset ID:</span>
                  <span className="font-mono text-slate-200 truncate">{activeView.datasetId}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>Dataset SHA-256:</span>
                  <span className="font-mono text-slate-300">{shortHash(activeView.datasetSha256, 16)}</span>
                </div>
                <div className="flex justify-between gap-2">
                  <span>Software Commit:</span>
                  <span className="font-mono text-slate-300">
                    {activeView.softwareCommit ? shortHash(activeView.softwareCommit, 10) : "UNKNOWN"}
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: INTERACTIVE DESIGNER */}
      {activeTab === "designer" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-4">
            <h2 className="text-sm font-semibold text-slate-100">
              Chronological Split & Experiment Binding
            </h2>

            <div>
              <label className="block text-[11px] text-slate-400 mb-1">
                Bind to Phase 15.4.3 Experiment
              </label>
              <select
                value={selectedExperimentId}
                onChange={(e) => setSelectedExperimentId(e.target.value)}
                className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-cyanAccent"
              >
                {experiments.length === 0 ? (
                  <option value="">No registered experiments yet (Preview mode active)</option>
                ) : (
                  experiments.map((exp) => (
                    <option key={exp.id} value={exp.id}>
                      {exp.experiment_code} — {exp.name} [{exp.status}] ({exp.dataset_id})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Split Method</label>
                <select
                  value={splitMethod}
                  onChange={(e) => setSplitMethod(e.target.value as SplitMethod)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-3 py-2 text-xs text-slate-100"
                >
                  <option value="EXPANDING_WINDOW">EXPANDING_WINDOW (Anchored)</option>
                  <option value="ROLLING_WINDOW">ROLLING_WINDOW (Fixed Train)</option>
                  <option value="FIXED_DURATION">FIXED_DURATION (Single Chronological)</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Max Folds</label>
                <input
                  type="number"
                  min={1}
                  max={24}
                  value={maxFolds}
                  onChange={(e) => setMaxFolds(Number(e.target.value) || 1)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-3 py-2 text-xs text-slate-100 tabular-nums"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Train (hrs)</label>
                <input
                  type="number"
                  min={1}
                  value={trainHours}
                  onChange={(e) => setTrainHours(Number(e.target.value) || 1)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Val (hrs)</label>
                <input
                  type="number"
                  min={1}
                  value={valHours}
                  onChange={(e) => setValHours(Number(e.target.value) || 1)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Test (hrs)</label>
                <input
                  type="number"
                  min={0}
                  value={testHours}
                  onChange={(e) => setTestHours(Math.max(0, Number(e.target.value) || 0))}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Step (hrs)</label>
                <input
                  type="number"
                  min={1}
                  value={stepHours}
                  onChange={(e) => setStepHours(Number(e.target.value) || 1)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Obs Step (sec)</label>
                <input
                  type="number"
                  min={60}
                  step={60}
                  value={obsStepSec}
                  onChange={(e) => setObsStepSec(Math.max(60, Number(e.target.value) || 300))}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Label Horizon (min)</label>
                <input
                  type="number"
                  min={0}
                  value={labelHorizonMin}
                  onChange={(e) => setLabelHorizonMin(Math.max(0, Number(e.target.value) || 0))}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Deterministic Seed</label>
                <input
                  type="number"
                  value={randomSeed}
                  onChange={(e) => setRandomSeed(Number(e.target.value) || 0)}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Train–Val Gap (min)</label>
                <input
                  type="number"
                  min={0}
                  value={trainValGapMin}
                  onChange={(e) => setTrainValGapMin(Math.max(0, Number(e.target.value) || 0))}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Val–Test Gap (min)</label>
                <input
                  type="number"
                  min={0}
                  value={valTestGapMin}
                  onChange={(e) => setValTestGapMin(Math.max(0, Number(e.target.value) || 0))}
                  className="w-full rounded-lg bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
            </div>
          </div>

          {/* Right Col: Purging, Embargo & Leakage Controls */}
          <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-4">
            <h2 className="text-sm font-semibold text-slate-100">
              Purging, Embargo & Leakage Prevention Controls
            </h2>

            <div className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-2">
              <div className="text-xs font-semibold text-amber-300">Label-Overlap Purging</div>
              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={purgeEnabled}
                  onChange={(e) => setPurgeEnabled(e.target.checked)}
                />
                Enable chronological label-interval purging
              </label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
                <label className="flex items-center gap-2 text-[11px] text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={purgeOnOverlap}
                    onChange={(e) => setPurgeOnOverlap(e.target.checked)}
                  />
                  Purge label horizon overlap
                </label>
                <label className="flex items-center gap-2 text-[11px] text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={purgeOnInfoAvail}
                    onChange={(e) => setPurgeOnInfoAvail(e.target.checked)}
                  />
                  Purge info-availability bleed
                </label>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Extra Safety Margin (sec)</label>
                <input
                  type="number"
                  min={0}
                  value={safetyMarginSec}
                  onChange={(e) => setSafetyMarginSec(Math.max(0, Number(e.target.value) || 0))}
                  className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                />
              </div>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-2.5">
              <div className="text-xs font-semibold text-gold">Post-Validation Embargo</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Embargo Mode</label>
                  <select
                    value={embargoMode}
                    onChange={(e) => setEmbargoMode(e.target.value as EmbargoMode)}
                    className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100"
                  >
                    <option value="TIME_BASED">TIME_BASED</option>
                    <option value="OBSERVATION_BASED">OBSERVATION_BASED</option>
                    <option value="LABEL_HORIZON_AWARE">LABEL_HORIZON_AWARE</option>
                  </select>
                </div>
                {embargoMode === "OBSERVATION_BASED" ? (
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Embargo Observations</label>
                    <input
                      type="number"
                      min={0}
                      value={embargoObs}
                      onChange={(e) => setEmbargoObs(Math.max(0, Number(e.target.value) || 0))}
                      className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                    />
                  </div>
                ) : embargoMode === "LABEL_HORIZON_AWARE" ? (
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Horizon Multiplier</label>
                    <input
                      type="number"
                      min={0}
                      step={0.25}
                      value={embargoMultiplier}
                      onChange={(e) => setEmbargoMultiplier(Math.max(0, Number(e.target.value) || 0))}
                      className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                    />
                  </div>
                ) : (
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Embargo Duration (min)</label>
                    <input
                      type="number"
                      min={0}
                      value={embargoMin}
                      onChange={(e) => setEmbargoMin(Math.max(0, Number(e.target.value) || 0))}
                      className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 tabular-nums"
                    />
                  </div>
                )}
              </div>
            </div>

            <div className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-2.5">
              <div className="text-xs font-semibold text-cyanAccent">Preprocessing & Feature Hygiene Audit</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Preprocessor Fit Scope</label>
                  <select
                    value={preprocessorScope}
                    onChange={(e) =>
                      setPreprocessorScope(e.target.value as "TRAIN_ONLY" | "FULL_DATASET")
                    }
                    className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100"
                  >
                    <option value="TRAIN_ONLY">TRAIN_ONLY (Leak-Free)</option>
                    <option value="FULL_DATASET">FULL_DATASET (Triggers BLOCKED)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">
                    Candidate Feature Columns
                  </label>
                  <input
                    type="text"
                    value={featureColsText}
                    onChange={(e) => setFeatureColsText(e.target.value)}
                    placeholder="ret_1, atr_14"
                    className="w-full rounded-lg bg-[#111620] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 font-mono"
                  />
                </div>
              </div>
              {preprocessorScope === "FULL_DATASET" && (
                <div className="rounded border border-rose-700/60 bg-rose-950/50 px-2.5 py-1.5 text-[11px] text-rose-200 flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                  Fitting scalers or selectors on FULL_DATASET induces statistical leakage and forces BLOCKED status.
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                onClick={() => {
                  runPreview();
                  setActiveTab("timeline");
                }}
                disabled={isRunningPreview}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-cyanAccent/20 text-cyanAccent border border-cyanAccent/50 hover:bg-cyanAccent/30"
              >
                <Play className="w-3.5 h-3.5" />
                Run Synthetic Audit & View Timeline
              </button>
              <button
                type="button"
                onClick={handlePersistPlan}
                disabled={isPersisting || !selectedExperimentId}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-gold/20 text-gold border border-gold/50 hover:bg-gold/30 disabled:opacity-50"
              >
                <FileCheck2 className="w-3.5 h-3.5" />
                Save Validation Plan to Registry
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: PERSISTED PLANS REGISTRY */}
      {activeTab === "plans" && (
        <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4">
          <h2 className="text-sm font-semibold text-slate-100 mb-3">
            Persisted Experiment Validation Plans ({plans.length})
          </h2>
          {plans.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-700 p-8 text-center text-xs text-slate-400">
              No persisted validation plans recorded yet. Select a Phase 15.4.3 Experiment in the Designer tab and click{" "}
              <span className="text-gold font-medium">Bind & Save Plan</span>.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                    <th className="py-2 pr-3">Plan ID</th>
                    <th className="py-2 pr-3">Experiment</th>
                    <th className="py-2 pr-3">Method</th>
                    <th className="py-2 pr-3">Folds</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 pr-3">Fingerprint</th>
                    <th className="py-2">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {plans.map((p) => (
                    <tr key={p.id} className="hover:bg-slate-800/30">
                      <td className="py-2.5 pr-3 font-mono text-slate-200">{shortHash(p.id, 10)}</td>
                      <td className="py-2.5 pr-3 font-mono text-slate-300">{shortHash(p.experiment_id, 10)}</td>
                      <td className="py-2.5 pr-3 text-cyanAccent">{p.split_method}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{p.total_folds}</td>
                      <td className="py-2.5 pr-3">
                        <span
                          className={`px-2 py-0.5 rounded text-[10px] font-semibold border ${
                            PLAN_STATUS_BADGE[p.status] || PLAN_STATUS_BADGE.DRAFT
                          }`}
                        >
                          {p.status}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 font-mono text-gold">{shortHash(p.config_fingerprint, 12)}</td>
                      <td className="py-2.5">
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedPlanId(p.id);
                            setViewSource("persisted");
                            setActiveTab("timeline");
                          }}
                          className="px-2.5 py-1 rounded bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 text-[11px] hover:bg-cyanAccent/25"
                        >
                          Inspect Timeline
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 4: METHODOLOGY DISCLOSURES */}
      {activeTab === "disclosures" && (
        <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-3">
          <h2 className="text-sm font-semibold text-slate-100">
            Institutional Validation Methodology & Scope Boundaries
          </h2>
          <ul className="space-y-2 text-xs text-slate-300 list-disc pl-5">
            {(activeView?.disclosures || []).map((line, i) => (
              <li key={i} className="leading-relaxed">
                {line}
              </li>
            ))}
          </ul>
          <div className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 text-[11px] text-slate-400">
            Safety invariant: <span className="font-mono text-slate-200">LIVE_TRADING_ENABLED=false</span> ·{" "}
            <span className="font-mono text-slate-200">TRADING_MODE=paper</span>. Protected Phase 4 datasets,
            sealed holdout datasets, contaminated canonical parquet, raw 2026 data, and Research Dataset Revision 4
            remain strictly untouched.
          </div>
        </div>
      )}
    </div>
  );
}
