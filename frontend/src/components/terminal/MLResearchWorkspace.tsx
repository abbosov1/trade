"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  ExperimentRecordData,
  MLAlgorithmsCatalogResponse,
  MLFeatureAuditSyntheticResponse,
  MLFeatureDefinitionData,
  MLLabelArchitectureData,
  MLModelSpecificationData,
} from "@/lib/types";
import {
  auditSyntheticMLFeatureCausality,
  createMLModelSpecification,
  fetchExperiments,
  fetchMLAlgorithmsCatalog,
  fetchMLFeatures,
  fetchMLLabelArchitectures,
  fetchMLModelSpecifications,
} from "@/lib/api";
import {
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Database,
  FileCode2,
  FlaskConical,
  Layers,
  Lock,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Tag,
} from "lucide-react";

interface MLResearchWorkspaceProps {
  token?: string;
}

type MLWorkspaceTab = "features" | "labels_prep" | "models";

function shortHash(hash: string | null | undefined, len = 12): string {
  if (!hash) return "UNSET";
  return hash.slice(0, len);
}

const ARTIFACT_STATUS_BADGE: Record<string, string> = {
  CONFIG_ONLY_UNTRAINED: "bg-cyanAccent/15 text-cyanAccent border-cyanAccent/40",
  TRAINING_BLOCKED: "bg-rose-950/70 text-rose-300 border-rose-700/60",
  TRAINED_VERIFIED: "bg-emerald-950/70 text-emerald-300 border-emerald-700/60",
};

export function MLResearchWorkspace({ token }: MLResearchWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<MLWorkspaceTab>("features");
  const [categoryFilter, setCategoryFilter] = useState<string>("ALL");

  const [features, setFeatures] = useState<MLFeatureDefinitionData[]>([]);
  const [featureSetFp, setFeatureSetFp] = useState<string>("");
  const [labels, setLabels] = useState<MLLabelArchitectureData[]>([]);
  const [algoCatalog, setAlgoCatalog] = useState<MLAlgorithmsCatalogResponse | null>(null);
  const [modelSpecs, setModelSpecs] = useState<MLModelSpecificationData[]>([]);
  const [experiments, setExperiments] = useState<ExperimentRecordData[]>([]);

  const [probeResult, setProbeResult] = useState<MLFeatureAuditSyntheticResponse | null>(null);
  const [injectLeak, setInjectLeak] = useState<boolean>(false);

  // Spec registration form state
  const [formExpId, setFormExpId] = useState<string>("");
  const [formModelId, setFormModelId] = useState<string>("xauusd_m5_logreg_v1");
  const [formAlgorithm, setFormAlgorithm] = useState<string>("multinomial_logistic_regression");
  const [formLabelType, setFormLabelType] = useState<string>("TRIPLE_BARRIER");
  const [formScaler, setFormScaler] = useState<string>("STANDARD");
  const [formImputer, setFormImputer] = useState<string>("MEDIAN");

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isAuditing, setIsAuditing] = useState<boolean>(false);
  const [isSaving, setIsSaving] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setIsLoading(true);
    setErrorMsg(null);
    try {
      const [featRes, lblRes, algRes, specList, expList] = await Promise.all([
        fetchMLFeatures(),
        fetchMLLabelArchitectures(),
        fetchMLAlgorithmsCatalog(),
        fetchMLModelSpecifications().catch(() => [] as MLModelSpecificationData[]),
        fetchExperiments().catch(() => [] as ExperimentRecordData[]),
      ]);
      setFeatures(featRes.features);
      setFeatureSetFp(featRes.feature_set_fingerprint);
      setLabels(lblRes.supported_architectures);
      setAlgoCatalog(algRes);
      setModelSpecs(specList);
      setExperiments(expList);
      if (expList.length > 0) {
        setFormExpId((prev) => prev || expList[0].id);
      }
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load ML infrastructure registry");
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const runCausalProbe = async (leakToggle: boolean) => {
    setIsAuditing(true);
    setErrorMsg(null);
    try {
      const res = await auditSyntheticMLFeatureCausality({
        num_bars: 60,
        feature_columns: ["log_ret_1", "atr_14", "rsi_14", "ema_9"],
        inject_non_causal_lookahead: leakToggle,
      });
      setProbeResult(res);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Causal audit probe failed");
    } finally {
      setIsAuditing(false);
    }
  };

  const handleRegisterSpec = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formExpId) {
      setErrorMsg("Select a Phase 15.4.3 Experiment before registering a model specification.");
      return;
    }
    setIsSaving(true);
    setErrorMsg(null);
    setNoticeMsg(null);
    try {
      const created = await createMLModelSpecification(
        {
          experiment_id: formExpId,
          model_id: formModelId.trim(),
          algorithm: formAlgorithm,
          model_version: "1.0.0",
          feature_columns: ["log_ret_1", "atr_14", "rsi_14", "spread_to_atr"],
          label_config: {
            label_id: `xauusd_${formLabelType.toLowerCase()}`,
            label_type: formLabelType,
            horizon_bars: 16,
            bar_duration_seconds: 300,
            entry_latency_ms: 100,
            tp_atr_multiplier: 2.2,
            sl_atr_multiplier: 1.2,
            cost_scenario_id: "conservative_spot_gold",
          },
          preprocessing_config: {
            config_id: "xauusd_fold_aware_default",
            numeric_imputer: formImputer,
            categorical_imputer: "MOST_FREQUENT",
            scaler: formScaler,
            feature_selection: "VARIANCE_THRESHOLD",
          },
          random_seed: 42,
        },
        token
      );
      setModelSpecs((prev) => [created, ...prev]);
      setNoticeMsg(
        `Registered untrained model specification '${created.model_id}' (${created.artifact_status}, spec FP ${shortHash(created.spec_fingerprint)}).`
      );
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to register model specification");
    } finally {
      setIsSaving(false);
    }
  };

  const categories = useMemo(() => {
    const uniq = Array.from(new Set(features.map((f) => f.category)));
    return ["ALL", ...uniq];
  }, [features]);

  const filteredFeatures = useMemo(() => {
    if (categoryFilter === "ALL") return features;
    return features.filter((f) => f.category === categoryFilter);
  }, [features, categoryFilter]);

  return (
    <div className="flex flex-col gap-4 p-4 md:p-6 bg-[#0B0E14] text-slate-100 min-h-full">
      {/* Header Banner */}
      <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 md:p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 mb-1.5">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold tracking-wide bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/35">
              <Cpu className="w-3.5 h-3.5" />
              PHASE 16.0 · XAU/USD ML RESEARCH INFRASTRUCTURE
            </span>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-amber-950/60 text-amber-300 border border-amber-700/50">
              <Lock className="w-3 h-3" />
              TRAINING_AUTHORIZED=FALSE · CONFIG ONLY
            </span>
          </div>
          <h1 className="text-lg md:text-xl font-semibold text-slate-100 tracking-tight">
            Causal Feature Registry, Label Intervals &amp; ML Model Specs
          </h1>
          <p className="text-xs text-slate-400 mt-1 max-w-3xl">
            Versioned feature contracts, interval-tracked label architectures, fold-isolated preprocessing pipelines,
            and experiment-bound ML specifications. Actual model training and strategy backtesting remain disabled.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => runCausalProbe(injectLeak)}
            disabled={isAuditing}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 hover:bg-cyanAccent/25 disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            {isAuditing ? "Probing..." : "Run Synthetic Causality Probe"}
          </button>
          <button
            type="button"
            onClick={loadAll}
            disabled={isLoading}
            aria-label="Refresh ML Infrastructure"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-slate-300 border border-slate-700 hover:bg-slate-800"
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

      {/* Top KPI Summary Strip */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
          <div className="text-[11px] text-slate-400">Registered Features</div>
          <div className="text-sm font-semibold tabular-nums text-cyanAccent mt-1">
            {features.length} Causal Specs
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 truncate">
            FP: {shortHash(featureSetFp, 14)}
          </div>
        </div>
        <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
          <div className="text-[11px] text-slate-400">Label Architectures</div>
          <div className="text-sm font-semibold tabular-nums text-slate-100 mt-1">
            {labels.length} Target Schemas
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">Explicit UTC interval bounds</div>
        </div>
        <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
          <div className="text-[11px] text-slate-400">Model Specifications</div>
          <div className="text-sm font-semibold tabular-nums text-gold mt-1">
            {modelSpecs.length} Config Specs
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">
            Trained: {modelSpecs.filter((m) => m.is_trained).length} (Training Disabled)
          </div>
        </div>
        <div className="rounded-lg border border-slate-800/90 bg-[#111620] p-3 min-w-0">
          <div className="text-[11px] text-slate-400">Execution Governance</div>
          <div className="text-sm font-semibold text-amber-300 mt-1 truncate">
            NO TRAINING RUNS
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 truncate">
            {algoCatalog ? "training_authorized=false" : "Validating..."}
          </div>
        </div>
      </div>

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-[#111620] border border-slate-800/90 w-full sm:w-auto">
          {(
            [
              { key: "features", label: `Feature Registry (${features.length})`, icon: FileCode2 },
              { key: "labels_prep", label: "Labels & Fold Preprocessing", icon: Tag },
              { key: "models", label: `Model Specs (${modelSpecs.length})`, icon: Layers },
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

        {/* Probe mode toggle */}
        <label className="inline-flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
          <input
            type="checkbox"
            checked={injectLeak}
            onChange={(e) => setInjectLeak(e.target.checked)}
          />
          <span>Inject simulated future lookahead in causality probe</span>
        </label>
      </div>

      {/* Synthetic Causality Probe Output (when triggered) */}
      {probeResult && (
        <div
          className={`rounded-xl border p-4 text-xs ${
            probeResult.is_causal_and_leak_free
              ? "border-emerald-700/50 bg-emerald-950/25 text-emerald-100"
              : "border-rose-700/60 bg-rose-950/35 text-rose-100"
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
            <div className="flex items-center gap-2 font-semibold">
              {probeResult.is_causal_and_leak_free ? (
                <ShieldCheck className="w-4 h-4 text-emerald-400" />
              ) : (
                <ShieldAlert className="w-4 h-4 text-rose-400" />
              )}
              <span>{probeResult.status}</span>
              <span className="text-[11px] text-slate-400 font-mono">({probeResult.fixture_label})</span>
            </div>
            <span className="text-[11px] font-mono text-slate-300">
              Warmup Masked: {probeResult.warmup_excluded_bars} / {probeResult.num_bars} bars (Max Warmup {probeResult.max_warmup_required})
            </span>
          </div>
          {probeResult.findings.length > 0 && (
            <div className="mt-2 space-y-1">
              {probeResult.findings.map((f, idx) => (
                <div key={idx} className="text-[11px] font-mono text-rose-200">
                  [{f.severity}] {f.check_code}: {f.message}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 1: FEATURE REGISTRY */}
      {activeTab === "features" && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-1.5">
            {categories.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategoryFilter(cat)}
                className={`px-2.5 py-1 rounded text-[11px] font-medium border transition-colors ${
                  categoryFilter === cat
                    ? "bg-cyanAccent/15 text-cyanAccent border-cyanAccent/45"
                    : "bg-[#111620] text-slate-400 border-slate-800 hover:text-slate-200"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {filteredFeatures.map((feat) => (
              <div
                key={feat.feature_id}
                className="rounded-lg border border-slate-800/90 bg-[#111620] p-3.5 space-y-2 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-mono font-semibold text-cyanAccent">{feat.feature_id}</span>
                    <span className="text-slate-200 font-medium truncate">{feat.name}</span>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <span className="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700 text-[10px] text-slate-300">
                      {feat.category}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-gold/10 border border-gold/30 text-[10px] text-gold font-mono">
                      W={feat.warmup_bars} · L={feat.lookback_window_bars}
                    </span>
                  </div>
                </div>
                <div className="font-mono text-[11px] text-slate-300 bg-[#0B0E14] p-2 rounded border border-slate-800/80">
                  {feat.mathematical_definition}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[10px] text-slate-400">
                  <div>Deps: {feat.input_dependencies.join(", ")}</div>
                  <div>Policy: {feat.missing_data_policy}</div>
                  <div className="sm:col-span-2 text-slate-500">{feat.information_availability_rule}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* TAB 2: LABELS & PREPROCESSING */}
      {activeTab === "labels_prep" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-100">
              Configurable Target / Label Architectures ({labels.length})
            </h2>
            <div className="space-y-2.5">
              {labels.map((lbl) => (
                <div
                  key={lbl.label_type}
                  className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-1 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-cyanAccent">{lbl.label_type}</span>
                    <span className="text-[10px] font-mono text-gold">{lbl.target_domain}</span>
                  </div>
                  <p className="text-[11px] text-slate-300">{lbl.description}</p>
                  <div className="text-[10px] text-slate-400 font-mono">
                    Interval: {lbl.interval_contract} · {lbl.purging_rule}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-100">
              Fold-Aware Preprocessing &amp; Authorized Algorithms
            </h2>
            {algoCatalog && (
              <div className="space-y-3 text-xs">
                <div className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-1.5">
                  <div className="font-semibold text-emerald-300">Strict TRAIN_ONLY Fit Invariant</div>
                  <p className="text-[11px] text-slate-400">
                    All imputers, scalers, encoders, and variance/feature selectors fit exclusively on training fold
                    indices and reject any overlapping evaluation index (<span className="font-mono">INDEX_CONTAMINATION</span>).
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1 text-[10px] text-slate-300 font-mono">
                    <div>Imputers: {algoCatalog.imputers.join(", ")}</div>
                    <div>Scalers: {algoCatalog.scalers.join(", ")}</div>
                    <div>Selectors: {algoCatalog.feature_selectors.join(", ")}</div>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-[11px] font-semibold text-slate-300 uppercase">Registered Algorithm Contracts</div>
                  {Object.entries(algoCatalog.algorithms).map(([algId, info]) => (
                    <div key={algId} className="rounded border border-slate-800 bg-[#0B0E14] p-2.5 flex items-center justify-between gap-2">
                      <div>
                        <div className="font-mono text-slate-100 font-semibold">{algId}</div>
                        <div className="text-[10px] text-slate-400">Family: {info.family}</div>
                      </div>
                      <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-[10px] text-slate-300">
                        {info.supports_classification ? "Classification" : "Regression"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: MODEL SPECIFICATIONS (CONFIG-ONLY) */}
      {activeTab === "models" && (
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
          <div className="xl:col-span-2 rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-100">
                Versioned ML Model Specifications (Configuration vs Artifact Boundary)
              </h2>
              <span className="text-[10px] font-mono text-amber-300">ZERO UNVERIFIED TRAINED CLAIMS</span>
            </div>

            {modelSpecs.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-700 bg-[#0B0E14] p-6 text-center space-y-2">
                <FlaskConical className="w-6 h-6 text-slate-500 mx-auto" />
                <div className="text-xs font-semibold text-slate-200">
                  NO TRAINED MODEL ARTIFACTS OR EVALUATION RESULTS
                </div>
                <p className="text-[11px] text-slate-400 max-w-lg mx-auto">
                  Model training, hyperparameter optimization, and out-of-sample evaluation execution remain disabled in Phase 16.0.
                  Register an experiment-bound specification on the right to freeze a reproducible configuration.
                </p>
              </div>
            ) : (
              <div className="space-y-2.5">
                {modelSpecs.map((spec) => (
                  <div key={spec.id} className="rounded-lg border border-slate-800 bg-[#0B0E14] p-3 space-y-1.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-slate-100">{spec.model_id}</span>
                        <span className="text-[10px] text-slate-400">v{spec.model_version} · {spec.algorithm}</span>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-semibold border ${
                          ARTIFACT_STATUS_BADGE[spec.artifact_status] || ARTIFACT_STATUS_BADGE.CONFIG_ONLY_UNTRAINED
                        }`}
                      >
                        {spec.artifact_status} ({spec.is_trained ? "TRAINED" : "NOT TRAINED"})
                      </span>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-1.5 text-[10px] text-slate-400 font-mono">
                      <div>Spec FP: {shortHash(spec.spec_fingerprint, 14)}</div>
                      <div>Feat FP: {shortHash(spec.feature_set_fingerprint, 14)}</div>
                      <div>Dataset: {spec.dataset_id} (Rev {spec.dataset_revision})</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Right Form: Bind Model Specification */}
          <form onSubmit={handleRegisterSpec} className="rounded-xl border border-slate-800/90 bg-[#111620] p-4 space-y-3 text-xs">
            <h2 className="text-sm font-semibold text-slate-100">Register Untrained Model Config</h2>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Phase 15.4.3 Experiment *</label>
              <select
                value={formExpId}
                onChange={(e) => setFormExpId(e.target.value)}
                className="w-full rounded bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100"
              >
                {experiments.length === 0 ? (
                  <option value="">No registered experiments yet</option>
                ) : (
                  experiments.map((ex) => (
                    <option key={ex.id} value={ex.id}>
                      {ex.experiment_code} — {ex.name}
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Model Identifier *</label>
              <input
                value={formModelId}
                onChange={(e) => setFormModelId(e.target.value)}
                className="w-full rounded bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100 font-mono"
              />
            </div>
            <div>
              <label className="block text-[11px] text-slate-400 mb-1">Algorithm Contract</label>
              <select
                value={formAlgorithm}
                onChange={(e) => setFormAlgorithm(e.target.value)}
                className="w-full rounded bg-[#0B0E14] border border-slate-700 px-2.5 py-1.5 text-xs text-slate-100"
              >
                {algoCatalog &&
                  Object.keys(algoCatalog.algorithms).map((k) => (
                    <option key={k} value={k}>
                      {k}
                    </option>
                  ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Label Type</label>
                <select
                  value={formLabelType}
                  onChange={(e) => setFormLabelType(e.target.value)}
                  className="w-full rounded bg-[#0B0E14] border border-slate-700 px-2 py-1.5 text-xs text-slate-100"
                >
                  <option value="TRIPLE_BARRIER">TRIPLE_BARRIER</option>
                  <option value="BINARY_CLASSIFICATION">BINARY</option>
                  <option value="MULTICLASS_CLASSIFICATION">MULTICLASS</option>
                  <option value="REGRESSION">REGRESSION</option>
                  <option value="TIME_TO_EVENT">TIME_TO_EVENT</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Fold Scaler</label>
                <select
                  value={formScaler}
                  onChange={(e) => setFormScaler(e.target.value)}
                  className="w-full rounded bg-[#0B0E14] border border-slate-700 px-2 py-1.5 text-xs text-slate-100"
                >
                  <option value="STANDARD">STANDARD</option>
                  <option value="ROBUST">ROBUST</option>
                  <option value="MINMAX">MINMAX</option>
                  <option value="NONE">NONE</option>
                </select>
              </div>
            </div>
            <button
              type="submit"
              disabled={isSaving || !formExpId}
              className="w-full py-2 rounded-lg bg-cyanAccent/20 text-cyanAccent border border-cyanAccent/50 font-semibold hover:bg-cyanAccent/30 disabled:opacity-50"
            >
              {isSaving ? "Registering Config..." : "Save Model Config (Untrained)"}
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
