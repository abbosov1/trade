"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  CostModelProfileData,
  DatasetCatalogEntryData,
  ExperimentCompareResponse,
  ExperimentCreatePayload,
  ExperimentRecordData,
  ExperimentRevisionData,
  ExperimentStatus,
  ExperimentWorkflowDossierData,
} from "@/lib/types";
import {
  archiveExperiment,
  cloneExperiment,
  compareExperiments,
  createExperiment,
  fetchAllowlistedDatasets,
  fetchApprovedCostModels,
  fetchExperimentHistory,
  fetchExperiments,
  fetchExperimentWorkflowDossier,
  transitionExperimentStatus,
  updateExperiment,
} from "@/lib/api";
import { formatInTimezone } from "@/lib/timezone";
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  Copy,
  Database,
  Edit3,
  FileCode2,
  FlaskConical,
  GitBranch,
  GitCompare,
  History,
  Layers,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
} from "lucide-react";

interface ExperimentManagementWorkspaceProps {
  token?: string;
}

type WorkspaceTab = "registry" | "workflow" | "editor" | "history" | "compare";

const STATUS_BADGE_MAP: Record<ExperimentStatus, string> = {
  DRAFT: "bg-slate-800/80 text-slate-200 border-slate-600/60",
  READY: "bg-cyanAccent/15 text-cyanAccent border-cyanAccent/40",
  BLOCKED: "bg-rose-950/60 text-rose-300 border-rose-700/60",
  COMPLETED: "bg-emerald-950/60 text-emerald-300 border-emerald-700/60",
  FAILED: "bg-amber-950/60 text-amber-300 border-amber-700/60",
  ARCHIVED: "bg-slate-900/90 text-slate-400 border-slate-700/50",
};

function shortHash(hash: string | null | undefined, len = 12): string {
  if (!hash) return "UNSET";
  return hash.slice(0, len);
}

export function ExperimentManagementWorkspace({
  token,
}: ExperimentManagementWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("registry");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");

  const [experiments, setExperiments] = useState<ExperimentRecordData[]>([]);
  const [datasets, setDatasets] = useState<DatasetCatalogEntryData[]>([]);
  const [costModels, setCostModels] = useState<CostModelProfileData[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [history, setHistory] = useState<ExperimentRevisionData[]>([]);
  const [workflowDossier, setWorkflowDossier] =
    useState<ExperimentWorkflowDossierData | null>(null);

  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [compareResult, setCompareResult] =
    useState<ExperimentCompareResponse | null>(null);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isMutating, setIsMutating] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [noticeMsg, setNoticeMsg] = useState<string | null>(null);

  // Editor state (Create or Edit Draft)
  const [editingExperimentId, setEditingExperimentId] = useState<string | null>(
    null
  );
  const [formName, setFormName] = useState<string>("");
  const [formDescription, setFormDescription] = useState<string>("");
  const [formStrategyId, setFormStrategyId] = useState<string>("xauusd_regime_trend");
  const [formStrategyVersion, setFormStrategyVersion] = useState<string>("1.0.0");
  const [formDatasetKey, setFormDatasetKey] = useState<string>("");
  const [formDatasetSha, setFormDatasetSha] = useState<string>("");
  const [formTimeframe, setFormTimeframe] = useState<string>("M5");
  const [formSampleStart, setFormSampleStart] = useState<string>("");
  const [formSampleEnd, setFormSampleEnd] = useState<string>("");
  const [formCostModelId, setFormCostModelId] = useState<string>(
    "conservative_spot_gold"
  );
  const [formConfidence, setFormConfidence] = useState<string>("0.95");
  const [formBootstrapReps, setFormBootstrapReps] = useState<string>("1000");
  const [formAnnualizationMode, setFormAnnualizationMode] =
    useState<string>("DAILY_252");
  const [formSeed, setFormSeed] = useState<string>("42");
  const [formEntryJson, setFormEntryJson] = useState<string>(
    JSON.stringify({ ema_fast: 9, ema_slow: 21, min_regime_score: 0.6 }, null, 2)
  );
  const [formExitJson, setFormExitJson] = useState<string>(
    JSON.stringify({ tp_atr: 2.2, sl_atr: 1.2, max_holding_bars: 16 }, null, 2)
  );
  const [formRiskJson, setFormRiskJson] = useState<string>(
    JSON.stringify({ risk_per_trade_pct: 0.01, max_daily_dd_pct: 0.03 }, null, 2)
  );
  const [formChangeReason, setFormChangeReason] = useState<string>("");

  const selectedExperiment = useMemo(
    () => experiments.find((e) => e.id === selectedId) || experiments[0] || null,
    [experiments, selectedId]
  );

  const applyDatasetSelection = useCallback(
    (dsKey: string, dsList: DatasetCatalogEntryData[]) => {
      setFormDatasetKey(dsKey);
      const match = dsList.find(
        (d) => `${d.dataset_id}:${d.dataset_revision}` === dsKey
      );
      if (match) {
        setFormDatasetSha(match.dataset_sha256);
        setFormTimeframe(match.timeframe);
        setFormSampleStart(match.sample_start_utc);
        setFormSampleEnd(match.sample_end_utc);
      }
    },
    []
  );

  const loadAll = useCallback(async () => {
    try {
      setIsLoading(true);
      setErrorMsg(null);
      const [exps, dsList, cmList] = await Promise.all([
        fetchExperiments(statusFilter, 100),
        fetchAllowlistedDatasets(),
        fetchApprovedCostModels(),
      ]);
      setExperiments(exps);
      setDatasets(dsList);
      setCostModels(cmList);
      if (!selectedId && exps.length > 0) {
        setSelectedId(exps[0].id);
      }
      if (!formDatasetKey && dsList.length > 0) {
        const preferred =
          dsList.find((d) => d.timeframe === "M5" && d.dataset_revision === 3) ||
          dsList[0];
        applyDatasetSelection(
          `${preferred.dataset_id}:${preferred.dataset_revision}`,
          dsList
        );
      }
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof Error
          ? err.message
          : "Failed to load experiment registry data"
      );
    } finally {
      setIsLoading(false);
    }
  }, [statusFilter, selectedId, formDatasetKey, applyDatasetSelection]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!selectedExperiment) {
      setHistory([]);
      setWorkflowDossier(null);
      return;
    }
    Promise.resolve(fetchExperimentHistory(selectedExperiment.id))
      .then((h) => setHistory(h || []))
      .catch(() => setHistory([]));
    Promise.resolve(fetchExperimentWorkflowDossier(selectedExperiment.id))
      .then((d) => setWorkflowDossier(d || null))
      .catch(() => setWorkflowDossier(null));
  }, [selectedExperiment]);

  const filteredExperiments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return experiments.filter((e) => {
      if (statusFilter !== "ALL" && e.status !== statusFilter) return false;
      if (!q) return true;
      return (
        e.name.toLowerCase().includes(q) ||
        e.experiment_code.toLowerCase().includes(q) ||
        e.strategy_id.toLowerCase().includes(q) ||
        e.dataset_id.toLowerCase().includes(q) ||
        e.config_fingerprint.toLowerCase().includes(q)
      );
    });
  }, [experiments, statusFilter, searchQuery]);

  const completedCount = useMemo(
    () => experiments.filter((e) => e.status === "COMPLETED").length,
    [experiments]
  );

  const openCreateForm = () => {
    setEditingExperimentId(null);
    setFormName("");
    setFormDescription("");
    setFormChangeReason("");
    setErrorMsg(null);
    setNoticeMsg(null);
    if (datasets.length > 0 && !formDatasetKey) {
      const preferred =
        datasets.find((d) => d.timeframe === "M5" && d.dataset_revision === 3) ||
        datasets[0];
      applyDatasetSelection(
        `${preferred.dataset_id}:${preferred.dataset_revision}`,
        datasets
      );
    }
    setActiveTab("editor");
  };

  const openEditForm = (exp: ExperimentRecordData) => {
    if (exp.is_locked || exp.status === "COMPLETED" || exp.status === "ARCHIVED") {
      setErrorMsg(
        `Experiment ${exp.experiment_code} is ${exp.status} and locked as immutable.`
      );
      return;
    }
    setEditingExperimentId(exp.id);
    setFormName(exp.name);
    setFormDescription(exp.description || "");
    setFormStrategyId(exp.strategy_id);
    setFormStrategyVersion(exp.strategy_version);
    setFormDatasetKey(`${exp.dataset_id}:${exp.dataset_revision}`);
    setFormDatasetSha(exp.dataset_sha256);
    setFormTimeframe(exp.timeframe);
    setFormSampleStart(exp.sample_start_utc);
    setFormSampleEnd(exp.sample_end_utc);
    setFormCostModelId(exp.cost_model_id);
    setFormConfidence(String(exp.stat_config?.confidence_level ?? 0.95));
    setFormBootstrapReps(String(exp.stat_config?.bootstrap_replications ?? 1000));
    setFormAnnualizationMode(
      String(exp.annualization_config?.mode ?? "DAILY_252")
    );
    setFormSeed(exp.random_seed !== null ? String(exp.random_seed) : "42");
    setFormEntryJson(JSON.stringify(exp.entry_config, null, 2));
    setFormExitJson(JSON.stringify(exp.exit_config, null, 2));
    setFormRiskJson(JSON.stringify(exp.risk_config, null, 2));
    setFormChangeReason("");
    setErrorMsg(null);
    setActiveTab("editor");
  };

  const handleSaveExperiment = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setNoticeMsg(null);

    const dsParts = formDatasetKey.split(":");
    if (dsParts.length !== 2) {
      setErrorMsg("Please select a valid allowlisted dataset from the catalog.");
      return;
    }
    const [datasetId, revStr] = dsParts;
    const datasetRevision = Number(revStr);

    let entryObj: Record<string, unknown>;
    let exitObj: Record<string, unknown>;
    let riskObj: Record<string, unknown>;
    try {
      entryObj = JSON.parse(formEntryJson);
      exitObj = JSON.parse(formExitJson);
      riskObj = JSON.parse(formRiskJson);
    } catch {
      setErrorMsg("Entry, Exit, and Risk configuration blocks must be valid JSON.");
      return;
    }

    const payload: ExperimentCreatePayload = {
      name: formName.trim(),
      description: formDescription.trim() || undefined,
      instrument: "XAUUSD",
      strategy_id: formStrategyId.trim(),
      strategy_version: formStrategyVersion.trim(),
      timeframe: formTimeframe.trim(),
      dataset_id: datasetId,
      dataset_revision: datasetRevision,
      dataset_sha256: formDatasetSha.trim(),
      sample_start_utc: formSampleStart,
      sample_end_utc: formSampleEnd,
      entry_config: entryObj,
      exit_config: exitObj,
      risk_config: riskObj,
      cost_model_id: formCostModelId,
      stat_config: {
        confidence_level: Number(formConfidence),
        bootstrap_replications: Number(formBootstrapReps),
        random_seed: Number(formSeed),
      },
      annualization_config: {
        mode: formAnnualizationMode,
      },
      random_seed: Number(formSeed),
      change_reason: formChangeReason.trim() || undefined,
    };

    try {
      setIsMutating(true);
      let saved: ExperimentRecordData;
      if (editingExperimentId) {
        saved = await updateExperiment(editingExperimentId, payload, token);
        setNoticeMsg(
          `Updated ${saved.experiment_code} (Revision ${saved.current_revision}).`
        );
      } else {
        saved = await createExperiment(payload, token);
        setNoticeMsg(
          `Created experiment ${saved.experiment_code} (Fingerprint ${shortHash(
            saved.config_fingerprint
          )}).`
        );
      }
      setSelectedId(saved.id);
      setActiveTab("registry");
      await loadAll();
    } catch (err: unknown) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to save experiment."
      );
    } finally {
      setIsMutating(false);
    }
  };

  const handleClone = async (exp: ExperimentRecordData) => {
    try {
      setIsMutating(true);
      setErrorMsg(null);
      const cloned = await cloneExperiment(exp.id, `${exp.name} (Clone)`, token);
      setNoticeMsg(`Cloned configuration to ${cloned.experiment_code} (DRAFT).`);
      setSelectedId(cloned.id);
      await loadAll();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Clone failed.");
    } finally {
      setIsMutating(false);
    }
  };

  const handleMarkReady = async (exp: ExperimentRecordData) => {
    try {
      setIsMutating(true);
      setErrorMsg(null);
      const updated = await transitionExperimentStatus(
        exp.id,
        "READY",
        "Provenance & cost assumptions verified for readiness",
        token
      );
      setNoticeMsg(`${updated.experiment_code} transitioned to READY.`);
      await loadAll();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Transition failed.");
    } finally {
      setIsMutating(false);
    }
  };

  const handleArchive = async (exp: ExperimentRecordData) => {
    try {
      setIsMutating(true);
      setErrorMsg(null);
      const archived = await archiveExperiment(
        exp.id,
        "Archived from Quantitative Experiment Workspace",
        token
      );
      setNoticeMsg(`${archived.experiment_code} archived.`);
      await loadAll();
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Archive failed.");
    } finally {
      setIsMutating(false);
    }
  };

  const toggleCompareSelection = (expId: string) => {
    setCompareIds((prev) =>
      prev.includes(expId) ? prev.filter((id) => id !== expId) : [...prev, expId]
    );
  };

  const handleRunCompare = async () => {
    if (compareIds.length < 2) {
      setErrorMsg("Select at least 2 experiments to compare.");
      return;
    }
    try {
      setIsMutating(true);
      setErrorMsg(null);
      const res = await compareExperiments(compareIds);
      setCompareResult(res);
      setActiveTab("compare");
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : "Comparison failed.");
    } finally {
      setIsMutating(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto min-h-0 px-3 py-3 md:px-5 md:py-4 font-mono text-xs">
      <div className="max-w-7xl mx-auto w-full space-y-4">
        {/* Top Governance Header */}
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 pb-3 border-b border-surfaceBorder">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <FlaskConical className="w-5 h-5 text-cyanAccent" />
              <h2 className="text-base font-bold text-slate-100 uppercase tracking-wide">
                Quantitative Experiment Registry & Reproducibility
              </h2>
            </div>
            <p className="text-[11px] text-slate-400 font-sans">
              Centralized experiment governance, SHA-256 configuration provenance, and
              Phase 14 dataset allowlist control. Strategy execution and model training are
              disabled in Phase 15.4.3.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2 py-0.5 rounded bg-emerald-950/50 text-emerald-300 border border-emerald-800/40 text-[10px] font-semibold">
              PAPER RESEARCH INFRASTRUCTURE
            </span>
            <span className="px-2 py-0.5 rounded bg-surfaceHover text-slate-300 border border-surfaceBorder text-[10px]">
              COMPLETED: {completedCount} / {experiments.length}
            </span>
            <button
              onClick={loadAll}
              disabled={isLoading}
              className="px-2.5 py-1 rounded bg-surface border border-surfaceBorder text-slate-300 hover:text-white hover:bg-surfaceHover transition-colors flex items-center gap-1 text-[11px]"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
              <span>Refresh</span>
            </button>
            <button
              onClick={openCreateForm}
              className="px-3 py-1 rounded bg-cyanAccent text-black font-bold hover:bg-cyanAccent/90 transition-colors flex items-center gap-1 text-[11px]"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>New Experiment</span>
            </button>
          </div>
        </div>

        {/* Sub-Navigation Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1 bg-surface p-1 rounded-lg border border-surfaceBorder w-full sm:w-auto">
            {(
              [
                { key: "registry", label: "Registry & Provenance", icon: Database },
                { key: "workflow", label: "End-to-End Dossier", icon: Layers },
                { key: "editor", label: editingExperimentId ? "Edit Configuration" : "Create Experiment", icon: Edit3 },
                { key: "history", label: "Version History", icon: History },
                { key: "compare", label: `Compare (${compareIds.length})`, icon: GitCompare },
              ] as const
            ).map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.key;
              return (
                <button
                  key={tab.key}
                  onClick={() => setActiveTab(tab.key)}
                  className={`px-3 py-1.5 rounded text-[11px] font-semibold flex items-center gap-1.5 transition-all ${
                    isActive
                      ? "bg-surfaceHover text-cyanAccent border border-cyanAccent/40 shadow-sm"
                      : "text-slate-400 hover:text-slate-200 border border-transparent"
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>

          {compareIds.length >= 2 && (
            <button
              onClick={handleRunCompare}
              disabled={isMutating}
              className="px-3 py-1.5 rounded bg-gold text-black font-bold hover:bg-gold-light transition-colors flex items-center gap-1.5 text-[11px]"
            >
              <GitCompare className="w-3.5 h-3.5" />
              <span>Compare Selected ({compareIds.length})</span>
            </button>
          )}
        </div>

        {/* Alerts */}
        {errorMsg && (
          <div className="p-3 rounded-lg bg-rose-950/40 border border-rose-700/60 text-rose-200 flex items-start gap-2 text-[11px]">
            <ShieldAlert className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}
        {noticeMsg && (
          <div className="p-3 rounded-lg bg-emerald-950/40 border border-emerald-700/60 text-emerald-200 flex items-start gap-2 text-[11px]">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
            <span>{noticeMsg}</span>
          </div>
        )}

        {/* TAB 1: REGISTRY & PROVENANCE */}
        {activeTab === "registry" && (
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
            {/* Left List */}
            <div className="xl:col-span-7 space-y-3">
              <div className="flex flex-wrap items-center gap-2 bg-surface p-2.5 rounded-lg border border-surfaceBorder">
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search code, strategy, dataset, or SHA-256 fingerprint..."
                  className="flex-1 min-w-[200px] bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-[11px] text-slate-200 focus:outline-none focus:border-cyanAccent"
                />
                <div className="flex flex-wrap gap-1">
                  {["ALL", "DRAFT", "READY", "BLOCKED", "COMPLETED", "ARCHIVED"].map(
                    (st) => (
                      <button
                        key={st}
                        onClick={() => setStatusFilter(st)}
                        className={`px-2 py-1 rounded text-[10px] font-semibold border transition-colors ${
                          statusFilter === st
                            ? "bg-cyanAccent/20 text-cyanAccent border-cyanAccent/50"
                            : "bg-terminal-bg text-slate-400 border-surfaceBorder hover:text-slate-200"
                        }`}
                      >
                        {st}
                      </button>
                    )
                  )}
                </div>
              </div>

              {filteredExperiments.length === 0 ? (
                <div className="p-8 rounded-lg bg-surface border border-surfaceBorder text-center space-y-2">
                  <FlaskConical className="w-8 h-8 text-slate-500 mx-auto" />
                  <h3 className="text-sm font-bold text-slate-200">
                    No Registered Experiments Found
                  </h3>
                  <p className="text-[11px] text-slate-400 max-w-md mx-auto font-sans">
                    No completed benchmark runs or draft experiment configurations match your
                    current filter. Backtesting and fabricated sample results are disabled in
                    Phase 15.4.3. Create a validated configuration to populate the registry.
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  {filteredExperiments.map((exp) => {
                    const isSelected = selectedExperiment?.id === exp.id;
                    const isChecked = compareIds.includes(exp.id);
                    return (
                      <div
                        key={exp.id}
                        onClick={() => setSelectedId(exp.id)}
                        className={`p-3 rounded-lg border transition-all cursor-pointer ${
                          isSelected
                            ? "bg-surfaceHover border-cyanAccent/60"
                            : "bg-surface border-surfaceBorder hover:border-slate-600"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-start gap-2.5 min-w-0">
                            <input
                              type="checkbox"
                              checked={isChecked}
                              onChange={(e) => {
                                e.stopPropagation();
                                toggleCompareSelection(exp.id);
                              }}
                              onClick={(e) => e.stopPropagation()}
                              aria-label={`Select ${exp.experiment_code} for comparison`}
                              className="mt-1 accent-cyan-400"
                            />
                            <div className="min-w-0">
                              <div className="flex items-center gap-2 flex-wrap">
                                <span className="text-slate-100 font-bold text-xs truncate">
                                  {exp.name}
                                </span>
                                <span className="text-[10px] text-cyanAccent">
                                  {exp.experiment_code}
                                </span>
                              </div>
                              <div className="text-[10px] text-slate-400 mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5">
                                <span>
                                  {exp.instrument} · {exp.timeframe}
                                </span>
                                <span>
                                  Strategy: {exp.strategy_id}@{exp.strategy_version}
                                </span>
                                <span>
                                  Dataset: {exp.dataset_id} (Rev {exp.dataset_revision})
                                </span>
                              </div>
                            </div>
                          </div>

                          <div className="flex items-center gap-1.5 shrink-0">
                            {exp.is_locked && (
                              <Lock className="w-3.5 h-3.5 text-emerald-400" />
                            )}
                            <span
                              className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                                STATUS_BADGE_MAP[exp.status] || STATUS_BADGE_MAP.DRAFT
                              }`}
                            >
                              {exp.status}
                            </span>
                          </div>
                        </div>

                        <div className="mt-2 pt-2 border-t border-surfaceBorder/60 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
                          <div className="flex items-center gap-3">
                            <span>
                              FP:{" "}
                              <code className="text-slate-200">
                                {shortHash(exp.config_fingerprint, 16)}
                              </code>
                            </span>
                            <span>Rev v{exp.current_revision}</span>
                            <span>Cost: {exp.cost_model_id}</span>
                          </div>
                          <span>{formatInTimezone(exp.updated_at_utc, "Asia/Tashkent")}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Right Detail Inspector */}
            <div className="xl:col-span-5">
              {!selectedExperiment ? (
                <div className="p-6 rounded-lg bg-surface border border-surfaceBorder text-center text-slate-400 text-[11px]">
                  Select an experiment from the registry or create a new draft to inspect
                  reproducibility provenance and validation checks.
                </div>
              ) : (
                <div className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-4">
                  {/* Detail Header */}
                  <div className="flex items-start justify-between gap-2 border-b border-surfaceBorder pb-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-bold text-slate-100">
                          {selectedExperiment.name}
                        </span>
                        {selectedExperiment.is_locked ? (
                          <span className="inline-flex items-center gap-1 text-[10px] text-emerald-400">
                            <Lock className="w-3 h-3" /> IMMUTABLE
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
                            <Unlock className="w-3 h-3" /> EDITABLE
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-400 mt-0.5">
                        {selectedExperiment.experiment_code} · Rev{" "}
                        {selectedExperiment.current_revision}
                      </div>
                    </div>
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                        STATUS_BADGE_MAP[selectedExperiment.status]
                      }`}
                    >
                      {selectedExperiment.status}
                    </span>
                  </div>

                  {/* Actions */}
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      onClick={() => setActiveTab("workflow")}
                      className="px-2.5 py-1 rounded bg-cyanAccent/15 border border-cyanAccent/40 text-cyanAccent hover:bg-cyanAccent/25 text-[10px] flex items-center gap-1"
                    >
                      <Layers className="w-3 h-3" />
                      <span>Workflow Dossier</span>
                    </button>
                    {!selectedExperiment.is_locked &&
                      selectedExperiment.status !== "ARCHIVED" && (
                        <button
                          onClick={() => openEditForm(selectedExperiment)}
                          className="px-2.5 py-1 rounded bg-surfaceHover border border-surfaceBorder text-slate-200 hover:border-cyanAccent text-[10px] flex items-center gap-1"
                        >
                          <Edit3 className="w-3 h-3" />
                          <span>Edit Config</span>
                        </button>
                      )}
                    {selectedExperiment.status === "DRAFT" && (
                      <button
                        onClick={() => handleMarkReady(selectedExperiment)}
                        disabled={isMutating}
                        className="px-2.5 py-1 rounded bg-cyanAccent/15 border border-cyanAccent/40 text-cyanAccent hover:bg-cyanAccent/25 text-[10px] flex items-center gap-1"
                      >
                        <ShieldCheck className="w-3 h-3" />
                        <span>Mark READY</span>
                      </button>
                    )}
                    <button
                      onClick={() => handleClone(selectedExperiment)}
                      disabled={isMutating}
                      className="px-2.5 py-1 rounded bg-surfaceHover border border-surfaceBorder text-slate-200 hover:border-gold text-[10px] flex items-center gap-1"
                    >
                      <Copy className="w-3 h-3" />
                      <span>Clone</span>
                    </button>
                    {!selectedExperiment.is_locked &&
                      selectedExperiment.status !== "COMPLETED" &&
                      selectedExperiment.status !== "ARCHIVED" && (
                        <button
                          onClick={() => handleArchive(selectedExperiment)}
                          disabled={isMutating}
                          className="px-2.5 py-1 rounded bg-rose-950/40 border border-rose-800/50 text-rose-300 hover:bg-rose-950/70 text-[10px] flex items-center gap-1"
                        >
                          <Archive className="w-3 h-3" />
                          <span>Archive</span>
                        </button>
                      )}
                  </div>

                  {/* Reproducibility & Fingerprints */}
                  <div className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1.5 text-[10px]">
                    <div className="font-bold text-cyanAccent uppercase flex items-center gap-1.5">
                      <FileCode2 className="w-3.5 h-3.5" />
                      <span>Reproducibility & Fingerprints</span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Config SHA-256:</span>
                      <code className="text-slate-200 break-all text-right">
                        {selectedExperiment.config_fingerprint}
                      </code>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Cost Model FP:</span>
                      <code className="text-slate-300">
                        {selectedExperiment.cost_model_id} v
                        {selectedExperiment.cost_model_version} (
                        {shortHash(selectedExperiment.cost_model_fingerprint, 12)})
                      </code>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Stat Model FP:</span>
                      <code className="text-slate-300">
                        {shortHash(selectedExperiment.stat_config_fingerprint, 12)} (
                        {String(selectedExperiment.annualization_config?.mode || "DAILY_252")})
                      </code>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Git Provenance:</span>
                      <span className="text-slate-300 flex items-center gap-1">
                        <GitBranch className="w-3 h-3" />
                        {shortHash(selectedExperiment.software_git_commit, 8)} (
                        {selectedExperiment.software_git_dirty ? "DIRTY_TREE" : "CLEAN"})
                      </span>
                    </div>
                  </div>

                  {/* Dataset Provenance Checks */}
                  <div className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1.5 text-[10px]">
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-slate-200 uppercase flex items-center gap-1.5">
                        <Database className="w-3.5 h-3.5 text-cyanAccent" />
                        <span>Dataset Provenance & Allowlist</span>
                      </span>
                      <span
                        className={`px-1.5 py-0.5 rounded font-bold ${
                          selectedExperiment.provenance_validation_status === "PASSED"
                            ? "bg-emerald-950/60 text-emerald-300"
                            : "bg-rose-950/60 text-rose-300"
                        }`}
                      >
                        {selectedExperiment.provenance_validation_status}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Dataset / Rev:</span>
                      <span className="text-slate-200">
                        {selectedExperiment.dataset_id} (Rev{" "}
                        {selectedExperiment.dataset_revision})
                      </span>
                    </div>
                    <div className="flex justify-between gap-2">
                      <span className="text-slate-400">Dataset SHA-256:</span>
                      <code className="text-slate-300 break-all text-right">
                        {shortHash(selectedExperiment.dataset_sha256, 24)}...
                      </code>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Quality / Eligibility:</span>
                      <span className="text-amber-300">
                        {selectedExperiment.data_quality_status}
                      </span>
                    </div>
                    {selectedExperiment.provenance_checks_json?.checks && (
                      <div className="grid grid-cols-2 gap-1 pt-1.5 border-t border-surfaceBorder/50">
                        {Object.entries(
                          selectedExperiment.provenance_checks_json.checks
                        ).map(([k, ok]) => (
                          <div key={k} className="flex items-center gap-1">
                            <span
                              className={ok ? "text-emerald-400" : "text-rose-400"}
                            >
                              {ok ? "✓" : "✗"}
                            </span>
                            <span className="text-slate-300 truncate">{k}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Standardized Results Empty State / Display */}
                  <div className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-2 text-[10px]">
                    <div className="font-bold text-slate-200 uppercase">
                      Verified Experiment Results
                    </div>
                    {selectedExperiment.result === null ? (
                      <div className="p-3 rounded bg-surface/60 border border-dashed border-surfaceBorder text-slate-400 text-center space-y-1">
                        <AlertTriangle className="w-4 h-4 text-amber-400 mx-auto" />
                        <div className="font-semibold text-slate-300">
                          NO VERIFIED EXECUTION EVIDENCE
                        </div>
                        <p className="font-sans text-[11px]">
                          Backtesting is disabled in Phase 15.4.3. Results cannot be
                          manufactured or populated without genuine verified execution evidence.
                        </p>
                      </div>
                    ) : (
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          Net P&L:{" "}
                          <span className="text-slate-100 font-bold">
                            {selectedExperiment.result.net_pnl_usd ?? "WITHHELD"}
                          </span>
                        </div>
                        <div>
                          Sharpe:{" "}
                          <span className="text-slate-100 font-bold">
                            {selectedExperiment.result.sharpe_ratio ?? "N/A"}
                          </span>
                        </div>
                        <div>
                          Trades:{" "}
                          <span className="text-slate-100">
                            {selectedExperiment.result.trade_count}
                          </span>
                        </div>
                        <div>
                          N_eff:{" "}
                          <span className="text-slate-100">
                            {selectedExperiment.result.effective_sample_size ?? "N/A"}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 1.5: END-TO-END RESEARCH WORKFLOW DOSSIER (PHASE 15.5) */}
        {activeTab === "workflow" && (
          <div className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surfaceBorder pb-2.5">
              <div>
                <h3 className="text-sm font-bold text-slate-100 uppercase">
                  End-to-End Quantitative Research Dossier{" "}
                  {selectedExperiment ? `— ${selectedExperiment.experiment_code}` : ""}
                </h3>
                <p className="text-[10px] text-slate-400 mt-0.5">
                  Unifies Dataset Provenance, Experiment Fingerprints, Walk-Forward Leakage Audits, Phase 15.4.1 Costs, and Phase 15.4.2 Uncertainty Config.
                </p>
              </div>
              {workflowDossier && (
                <span
                  className={`px-2 py-0.5 rounded border text-[10px] font-bold ${
                    workflowDossier.can_complete
                      ? "bg-emerald-950/60 text-emerald-300 border-emerald-700/60"
                      : "bg-amber-950/60 text-amber-300 border-amber-700/60"
                  }`}
                >
                  {workflowDossier.can_complete ? "GATES SATISFIED (EXECUTION PENDING)" : "PREREQUISITES INCOMPLETE / BLOCKED"}
                </span>
              )}
            </div>

            {!workflowDossier ? (
              <div className="p-6 text-center text-slate-400 text-[11px]">
                Select a registered experiment from Registry &amp; Provenance to inspect its cross-engine workflow readiness dossier.
              </div>
            ) : (
              <div className="space-y-4">
                {workflowDossier.blocking_reasons.length > 0 && (
                  <div className="p-3 rounded bg-rose-950/35 border border-rose-700/50 space-y-1 text-[11px] text-rose-200">
                    <div className="font-bold flex items-center gap-1.5 text-rose-300">
                      <ShieldAlert className="w-4 h-4" />
                      <span>Active Workflow Prerequisites / Blocks</span>
                    </div>
                    {workflowDossier.blocking_reasons.map((r, i) => (
                      <div key={i} className="text-[10px] pl-5">• {r}</div>
                    ))}
                  </div>
                )}

                {/* 6-Stage Pipeline Gates */}
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {workflowDossier.workflow_gates.map((g) => (
                    <div
                      key={g.stage}
                      className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1 text-[10px]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-slate-200">{g.label}</span>
                        <span className="px-1.5 py-0.5 rounded bg-surface border border-surfaceBorder text-cyanAccent font-mono">
                          {g.status}
                        </span>
                      </div>
                      <div className="text-slate-400">{g.detail}</div>
                    </div>
                  ))}
                </div>

                {/* Cross-Engine Assumptions Grid */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 text-[10px]">
                  <div className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1.5">
                    <div className="font-bold text-gold uppercase">
                      Phase 15.4.1 Cost &amp; Financing Assumptions
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Scenario:</span>
                      <span className="text-slate-200 font-semibold">
                        {workflowDossier.cost_model_stage.cost_model_id} v{workflowDossier.cost_model_stage.cost_model_version}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Commission / Slippage:</span>
                      <span className="text-slate-200">
                        ${workflowDossier.cost_model_stage.commission_per_ounce_usd.toFixed(3)} / ${workflowDossier.cost_model_stage.slippage_per_ounce_usd.toFixed(3)} per oz
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Cost Model SHA-256:</span>
                      <code className="text-slate-300">{shortHash(workflowDossier.cost_model_stage.cost_model_fingerprint, 16)}</code>
                    </div>
                    <div className="p-2 rounded bg-amber-950/30 border border-amber-700/40 text-amber-200">
                      {workflowDossier.cost_model_stage.financing_disclosure}
                    </div>
                  </div>

                  <div className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1.5">
                    <div className="font-bold text-cyanAccent uppercase">
                      Phase 15.4.2 Statistical Uncertainty &amp; Phase 15.4.4 Validation
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Confidence / Bootstrap:</span>
                      <span className="text-slate-200">
                        {Math.round(Number(workflowDossier.statistical_stage.stat_config.confidence_level || 0.95) * 100)}% ·{" "}
                        {String(workflowDossier.statistical_stage.stat_config.bootstrap_method || "STATIONARY")} (
                        {String(workflowDossier.statistical_stage.stat_config.bootstrap_replications || 1000)} reps)
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Linked Validation Plans:</span>
                      <span className="text-slate-200">
                        {workflowDossier.validation_stage.linked_plans_count} (
                        {workflowDossier.validation_stage.latest_plan
                          ? `${workflowDossier.validation_stage.latest_plan.split_method} · ${workflowDossier.validation_stage.latest_plan.status}`
                          : "NONE LINKED"}
                        )
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-400">Stat SHA-256:</span>
                      <code className="text-slate-300">{shortHash(workflowDossier.statistical_stage.stat_config_fingerprint, 16)}</code>
                    </div>
                    <div className="p-2 rounded bg-surface border border-surfaceBorder text-slate-300">
                      {workflowDossier.statistical_stage.uncertainty_disclosure}
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: CREATE / EDIT CONFIGURATION */}
        {activeTab === "editor" && (
          <form
            onSubmit={handleSaveExperiment}
            className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-4"
          >
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-2.5">
              <h3 className="text-sm font-bold text-slate-100 uppercase">
                {editingExperimentId
                  ? "Edit Draft Experiment Configuration"
                  : "Register New Quantitative Experiment"}
              </h3>
              <span className="text-[10px] text-slate-400">
                Canonical SHA-256 computed automatically on save
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Experiment Name *
                </span>
                <input
                  required
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  placeholder="e.g., XAUUSD M5 Regime Breakout Rev3"
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Strategy Identifier *
                </span>
                <input
                  required
                  value={formStrategyId}
                  onChange={(e) => setFormStrategyId(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Strategy Version *
                </span>
                <input
                  required
                  value={formStrategyVersion}
                  onChange={(e) => setFormStrategyVersion(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                />
              </label>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Allowlisted Dataset (Phase 14 Manifests) *
                </span>
                <select
                  value={formDatasetKey}
                  onChange={(e) => applyDatasetSelection(e.target.value, datasets)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                >
                  {datasets.map((d) => {
                    const key = `${d.dataset_id}:${d.dataset_revision}`;
                    return (
                      <option key={key} value={key}>
                        {d.instrument} {d.timeframe} Rev {d.dataset_revision} —{" "}
                        {d.dataset_id} ({d.eligible_bars_retained} bars)
                      </option>
                    );
                  })}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Dataset SHA-256 Checksum *
                </span>
                <input
                  required
                  value={formDatasetSha}
                  onChange={(e) => setFormDatasetSha(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-[11px] text-slate-200 font-mono"
                />
              </label>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Transaction Cost Model (15.4.1)
                </span>
                <select
                  value={formCostModelId}
                  onChange={(e) => setFormCostModelId(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                >
                  {costModels.map((c) => (
                    <option key={c.cost_model_id} value={c.cost_model_id}>
                      {c.cost_model_id} (v{c.cost_model_version} · $
                      {c.total_friction_per_ounce_usd.toFixed(3)}/oz)
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Annualization Mode (15.4.2)
                </span>
                <select
                  value={formAnnualizationMode}
                  onChange={(e) => setFormAnnualizationMode(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                >
                  <option value="DAILY_252">DAILY_252 (252 periods/yr)</option>
                  <option value="M5_INTRADAY">M5_INTRADAY (69,552 bars/yr)</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Confidence Level / Bootstrap Reps
                </span>
                <div className="flex gap-1.5">
                  <input
                    value={formConfidence}
                    onChange={(e) => setFormConfidence(e.target.value)}
                    className="w-1/2 bg-terminal-bg border border-surfaceBorder rounded px-2 py-1.5 text-xs text-slate-100"
                  />
                  <input
                    value={formBootstrapReps}
                    onChange={(e) => setFormBootstrapReps(e.target.value)}
                    className="w-1/2 bg-terminal-bg border border-surfaceBorder rounded px-2 py-1.5 text-xs text-slate-100"
                  />
                </div>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Random Seed
                </span>
                <input
                  type="number"
                  value={formSeed}
                  onChange={(e) => setFormSeed(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
                />
              </label>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Entry Configuration (JSON)
                </span>
                <textarea
                  rows={4}
                  value={formEntryJson}
                  onChange={(e) => setFormEntryJson(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded p-2 text-[11px] text-slate-200 font-mono"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Exit Configuration (JSON)
                </span>
                <textarea
                  rows={4}
                  value={formExitJson}
                  onChange={(e) => setFormExitJson(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded p-2 text-[11px] text-slate-200 font-mono"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-slate-400 block">
                  Risk Configuration (JSON)
                </span>
                <textarea
                  rows={4}
                  value={formRiskJson}
                  onChange={(e) => setFormRiskJson(e.target.value)}
                  className="w-full bg-terminal-bg border border-surfaceBorder rounded p-2 text-[11px] text-slate-200 font-mono"
                />
              </label>
            </div>

            <label className="space-y-1 block">
              <span className="text-[10px] text-slate-400 block">
                Revision Note / Reason
              </span>
              <input
                value={formChangeReason}
                onChange={(e) => setFormChangeReason(e.target.value)}
                placeholder="Reason for creating or modifying this experiment configuration..."
                className="w-full bg-terminal-bg border border-surfaceBorder rounded px-2.5 py-1.5 text-xs text-slate-100"
              />
            </label>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-surfaceBorder">
              <button
                type="button"
                onClick={() => setActiveTab("registry")}
                className="px-3 py-1.5 rounded bg-terminal-bg border border-surfaceBorder text-slate-300 hover:text-white text-xs"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={isMutating}
                className="px-4 py-1.5 rounded bg-cyanAccent text-black font-bold hover:bg-cyanAccent/90 transition-colors text-xs"
              >
                {isMutating
                  ? "Saving..."
                  : editingExperimentId
                  ? "Save Revision"
                  : "Create Draft Experiment"}
              </button>
            </div>
          </form>
        )}

        {/* TAB 3: VERSION HISTORY */}
        {activeTab === "history" && (
          <div className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-3">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-2.5">
              <h3 className="text-sm font-bold text-slate-100 uppercase">
                Append-Only Revision History{" "}
                {selectedExperiment ? `— ${selectedExperiment.experiment_code}` : ""}
              </h3>
              <span className="text-[10px] text-emerald-400">
                DB-ENFORCED IMMUTABLE AUDIT LOG
              </span>
            </div>

            {history.length === 0 ? (
              <div className="p-6 text-center text-slate-400 text-[11px]">
                Select an experiment from the Registry tab to inspect its configuration
                revisions.
              </div>
            ) : (
              <div className="space-y-2.5">
                {history.map((rev) => (
                  <div
                    key={rev.id}
                    className="p-3 rounded bg-terminal-bg border border-surfaceBorder space-y-1.5 text-[11px]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="px-1.5 py-0.5 rounded bg-cyanAccent/15 text-cyanAccent font-bold">
                          Rev {rev.revision_number}
                        </span>
                        <span className="font-bold text-slate-100">{rev.action}</span>
                        <span className="text-slate-400">
                          {rev.previous_status
                            ? `${rev.previous_status} → ${rev.new_status}`
                            : rev.new_status}
                        </span>
                      </div>
                      <span className="text-slate-400 text-[10px]">
                        {rev.actor} · {formatInTimezone(rev.created_at_utc, "Asia/Tashkent")}
                      </span>
                    </div>
                    <div className="text-[10px] text-slate-300">
                      Fingerprint: <code>{rev.config_fingerprint}</code>
                    </div>
                    {rev.change_reason && (
                      <div className="text-[10px] text-slate-400">
                        Reason: {rev.change_reason}
                      </div>
                    )}
                    {rev.diff_summary && Object.keys(rev.diff_summary).length > 0 && (
                      <pre className="mt-1 p-2 rounded bg-surface text-[10px] text-amber-200 overflow-x-auto">
                        {JSON.stringify(rev.diff_summary, null, 2)}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* TAB 4: COMPARE CONFIGURATIONS */}
        {activeTab === "compare" && (
          <div className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surfaceBorder pb-2.5">
              <h3 className="text-sm font-bold text-slate-100 uppercase">
                Side-by-Side Configuration & Provenance Comparison
              </h3>
              <button
                onClick={handleRunCompare}
                disabled={compareIds.length < 2 || isMutating}
                className="px-3 py-1 rounded bg-gold text-black font-bold text-[11px] disabled:opacity-50"
              >
                Run Comparison ({compareIds.length} Selected)
              </button>
            </div>

            {!compareResult ? (
              <div className="p-6 text-center text-slate-400 text-[11px]">
                Select 2 or more experiments in the Registry tab and click &ldquo;Compare
                Selected&rdquo; to inspect differences and comparability controls.
              </div>
            ) : (
              <div className="space-y-3">
                <div
                  className={`p-3 rounded border text-[11px] space-y-1 ${
                    compareResult.ranking_permitted
                      ? "bg-emerald-950/30 border-emerald-700/50 text-emerald-200"
                      : "bg-amber-950/40 border-amber-700/60 text-amber-200"
                  }`}
                >
                  <div className="font-bold flex items-center gap-1.5">
                    {compareResult.ranking_permitted ? (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                    ) : (
                      <AlertTriangle className="w-4 h-4 text-amber-400" />
                    )}
                    <span>
                      {compareResult.ranking_permitted
                        ? "COMPARABLE: Verified results may be evaluated side-by-side"
                        : "RANKING BLOCKED: Experiments are incomplete or statistically incomparable"}
                    </span>
                  </div>
                  {compareResult.incomparability_reasons.map((r, idx) => (
                    <div key={idx} className="text-[10px] pl-5">
                      • {r}
                    </div>
                  ))}
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[11px] divide-y divide-surfaceBorder">
                    <thead>
                      <tr className="text-slate-400">
                        <th className="py-2 pr-3">Experiment</th>
                        <th className="py-2 pr-3">Status</th>
                        <th className="py-2 pr-3">Dataset / Rev</th>
                        <th className="py-2 pr-3">Cost Model</th>
                        <th className="py-2 pr-3">Config SHA-256</th>
                        <th className="py-2">Verified Net / Sharpe</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-surfaceBorder/50 text-slate-200">
                      {compareResult.experiments.map((item) => (
                        <tr key={item.experiment_id}>
                          <td className="py-2 pr-3 font-bold">
                            {item.experiment_code}
                            <div className="text-[10px] text-slate-400 font-normal">
                              {item.name}
                            </div>
                          </td>
                          <td className="py-2 pr-3">{item.status}</td>
                          <td className="py-2 pr-3">
                            {String(item.provenance.dataset_id)} (Rev{" "}
                            {String(item.provenance.dataset_revision)})
                          </td>
                          <td className="py-2 pr-3">
                            {item.cost_model.cost_model_id} ($
                            {item.cost_model.total_friction_per_ounce_usd.toFixed(3)}/oz)
                          </td>
                          <td className="py-2 pr-3">
                            <code>{shortHash(item.config_fingerprint, 16)}</code>
                          </td>
                          <td className="py-2">
                            {item.verified_result ? (
                              <span>
                                ${item.verified_result.net_pnl_usd ?? "WITHHELD"} /{" "}
                                {item.verified_result.sharpe_ratio ?? "N/A"}
                              </span>
                            ) : (
                              <span className="text-amber-300">
                                PENDING (No Execution)
                              </span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
