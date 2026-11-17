"use client";

import React, { useState, useEffect, useCallback } from "react";
import {
  AdminSystemHealthData,
  AdminRiskPolicyData,
  AdminAuditLogData,
  AdminModelItem,
} from "@/lib/types";
import {
  fetchAdminSystemHealth,
  postAdminKillSwitch,
  fetchAdminRiskPolicy,
  updateAdminRiskPolicy,
  fetchAdminAuditLogs,
  fetchAdminModels,
} from "@/lib/api";
import { useTimezone } from "@/context/TimezoneContext";
import { formatInTimezone } from "@/lib/timezone";
import {
  ShieldAlert,
  AlertTriangle,
  CheckCircle,
  Activity,
  RefreshCw,
  Sliders,
  Database,
  Radio,
  FileText,
  Lock,
} from "lucide-react";

interface AdminControlPlaneProps {
  token?: string;
}

export function AdminControlPlane({ token }: AdminControlPlaneProps) {
  const { timezone } = useTimezone();
  // State
  const [health, setHealth] = useState<AdminSystemHealthData | null>(null);
  const [policy, setPolicy] = useState<AdminRiskPolicyData | null>(null);
  const [models, setModels] = useState<AdminModelItem[]>([]);
  const [auditLogs, setAuditLogs] = useState<AdminAuditLogData[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Killswitch modal & inputs
  const [killAction, setKillAction] = useState<"HALT" | "CLEAR" | null>(null);
  const [killReason, setKillReason] = useState<string>("");
  const [isSubmittingKill, setIsSubmittingKill] = useState<boolean>(false);

  // Risk policy update form inputs
  const [newPerTradeRisk, setNewPerTradeRisk] = useState<string>("");
  const [newPortfolioHeat, setNewPortfolioHeat] = useState<string>("");
  const [newConsecutiveLosses, setNewConsecutiveLosses] = useState<string>("");
  const [newQuoteStaleness, setNewQuoteStaleness] = useState<string>("");
  const [policyUpdateReason, setPolicyUpdateReason] = useState<string>("");
  const [isSubmittingPolicy, setIsSubmittingPolicy] = useState<boolean>(false);

  const loadData = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);
      const [healthRes, policyRes, auditRes, modelsRes] = await Promise.all([
        fetchAdminSystemHealth(token).catch((err) => {
          console.warn("Health check error:", err);
          return null;
        }),
        fetchAdminRiskPolicy(token).catch(() => null),
        fetchAdminAuditLogs(20, undefined, token).catch(() => []),
        fetchAdminModels(token).catch(() => ({ models: [], count: 0, active_inference_count: 0 })),
      ]);

      if (healthRes) setHealth(healthRes);
      if (policyRes) {
        setPolicy(policyRes);
        setNewPerTradeRisk(String(policyRes.parameters.max_per_trade_risk_fraction ?? 0.01));
        setNewPortfolioHeat(String(policyRes.parameters.max_portfolio_heat_fraction ?? 0.04));
        setNewConsecutiveLosses(String(policyRes.parameters.max_consecutive_losses ?? 3));
        setNewQuoteStaleness(String(policyRes.parameters.max_quote_staleness_seconds ?? 5.0));
      }
      if (auditRes) setAuditLogs(auditRes);
      if (modelsRes) setModels(modelsRes.models);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load admin plane data");
    } finally {
      setIsLoading(false);
    }
  }, [token]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Handle Kill Switch
  const handleToggleKillSwitch = async () => {
    if (!killAction || killReason.trim().length < 5) {
      setError("A valid reason of at least 5 characters is strictly required.");
      return;
    }
    try {
      setIsSubmittingKill(true);
      setError(null);
      const res = await postAdminKillSwitch(
        { action: killAction, reason: killReason },
        token
      );
      setSuccessMsg(`Action ${res.action} completed successfully by ${res.actor}.`);
      setKillAction(null);
      setKillReason("");
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to execute kill switch operation");
    } finally {
      setIsSubmittingKill(false);
    }
  };

  // Handle Policy Update
  const handleUpdatePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (policyUpdateReason.trim().length < 5) {
      setError("Reason for risk policy update must be at least 5 characters.");
      return;
    }

    try {
      setIsSubmittingPolicy(true);
      setError(null);
      const updated = await updateAdminRiskPolicy(
        {
          max_per_trade_risk_fraction: parseFloat(newPerTradeRisk),
          max_portfolio_heat_fraction: parseFloat(newPortfolioHeat),
          max_consecutive_losses: parseInt(newConsecutiveLosses, 10),
          max_quote_staleness_seconds: parseFloat(newQuoteStaleness),
          reason: policyUpdateReason,
        },
        token
      );
      setPolicy(updated);
      setPolicyUpdateReason("");
      setSuccessMsg(`Risk policy updated to version ${updated.version} (fingerprint: ${updated.configuration_fingerprint})`);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to update risk policy");
    } finally {
      setIsSubmittingPolicy(false);
    }
  };

  return (
    <div className="flex flex-col gap-6 text-xs max-w-7xl mx-auto">
      {/* Notifications */}
      {error && (
        <div className="p-3 rounded bg-rose-950/60 border border-rose-800 text-rose-300 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button onClick={() => setError(null)} className="text-rose-400 hover:text-white">✕</button>
        </div>
      )}
      {successMsg && (
        <div className="p-3 rounded bg-emerald-950/60 border border-emerald-800 text-emerald-300 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <CheckCircle className="w-4 h-4 shrink-0" />
            <span>{successMsg}</span>
          </div>
          <button onClick={() => setSuccessMsg(null)} className="text-emerald-400 hover:text-white">✕</button>
        </div>
      )}

      {/* Top Banner / Status Overview */}
      <div className="bg-surface rounded border border-surfaceBorder p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="p-2 rounded bg-background border border-surfaceBorder">
            <ShieldAlert className="w-6 h-6 text-gold" />
          </div>
          <div>
            <h1 className="text-base font-bold text-slate-100 uppercase tracking-wide">
              Admin Risk & Infrastructure Control Plane
            </h1>
            <p className="text-[11px] text-slate-400">
              Role-Based Governance, Emergency Halt, Bounded Parameters, Model Registry & Audit Trail
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={loadData}
            disabled={isLoading}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded border border-surfaceBorder bg-background hover:bg-surfaceHover text-slate-300 transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? "animate-spin" : ""}`} />
            <span>Refresh Diagnostics</span>
          </button>
        </div>
      </div>

      {/* Section 1: System Diagnostics & Emergency Killswitch */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Diagnostics Card */}
        <div className="lg:col-span-2 bg-surface rounded border border-surfaceBorder p-4 flex flex-col gap-3">
          <div className="flex items-center justify-between border-b border-surfaceBorder/60 pb-2">
            <span className="font-semibold text-slate-200 uppercase tracking-wide flex items-center gap-2">
              <Activity className="w-4 h-4 text-cyan-400" /> System Diagnostics
            </span>
            {health && (
              <span
                className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                  health.status === "healthy"
                    ? "bg-emerald-950/60 text-emerald-300 border border-emerald-800"
                    : "bg-rose-950/60 text-rose-300 border border-rose-800"
                }`}
              >
                {health.status.toUpperCase()}
              </span>
            )}
          </div>

          {health ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[11px]">
              <div className="p-2.5 rounded bg-background border border-surfaceBorder flex flex-col gap-1">
                <span className="text-slate-400 flex items-center gap-1.5 font-medium">
                  <Database className="w-3.5 h-3.5 text-gold" /> Database (SQLite / Postgres)
                </span>
                <span className="text-slate-200 font-mono">
                  Engine: {String(health.database?.engine || "sqlite")}
                </span>
                <span className="text-emerald-400">
                  Status: {String(health.database?.status || "healthy")}
                </span>
              </div>

              <div className="p-2.5 rounded bg-background border border-surfaceBorder flex flex-col gap-1">
                <span className="text-slate-400 flex items-center gap-1.5 font-medium">
                  <Radio className="w-3.5 h-3.5 text-cyan-400" /> Real-time Broadcaster
                </span>
                <span className="text-slate-200 font-mono">
                  Endpoint: {health.broadcaster?.endpoint}
                </span>
                <span className="text-amber-400 font-mono text-[10px]">
                  Provenance: {health.broadcaster?.provenance}
                </span>
              </div>

              <div className="p-2.5 rounded bg-background border border-surfaceBorder flex flex-col gap-1">
                <span className="text-slate-400 flex items-center gap-1.5 font-medium">
                  <ShieldAlert className="w-3.5 h-3.5 text-rose-400" /> Risk Engine State
                </span>
                <span className="text-slate-200 font-mono">
                  Machine: {health.risk_engine?.state_machine}
                </span>
                <span className={health.risk_engine?.is_halted ? "text-rose-400 font-bold" : "text-emerald-400 font-semibold"}>
                  {health.risk_engine?.is_halted ? "HALTED (NO NEW CANDIDATES)" : "ACTIVE / UNHALTED"}
                </span>
              </div>

              <div className="p-2.5 rounded bg-background border border-surfaceBorder flex flex-col gap-1">
                <span className="text-slate-400 flex items-center gap-1.5 font-medium">
                  <CheckCircle className="w-3.5 h-3.5 text-emerald-400" /> Zero-Budget Enforcement
                </span>
                <span className="text-emerald-400 font-mono text-[10px]">
                  {health.zero_budget_enforcement?.compliance_status}
                </span>
                <span className="text-slate-400 text-[10px]">
                  Live Trading: {String(health.zero_budget_enforcement?.live_trading_enabled)} (Mode: {String(health.zero_budget_enforcement?.trading_mode)})
                </span>
              </div>
            </div>
          ) : (
            <div className="text-slate-500 py-6 text-center">Loading diagnostics...</div>
          )}
        </div>

        {/* Emergency Killswitch Panel */}
        <div className="bg-surface rounded border border-rose-900/40 p-4 flex flex-col justify-between gap-3">
          <div className="flex flex-col gap-1">
            <span className="font-semibold text-rose-400 uppercase tracking-wide flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 text-rose-500" /> Emergency Kill Switch
            </span>
            <p className="text-[11px] text-slate-400">
              Immediately latch platform halt or execute audited probationary recovery.
            </p>
          </div>

          <div className="p-3 rounded bg-background border border-surfaceBorder flex flex-col gap-2">
            <span className="text-[10px] text-slate-400 uppercase tracking-wider font-semibold">
              Platform Status
            </span>
            <div className="flex items-center gap-2">
              <div
                className={`w-3 h-3 rounded-full ${
                  health?.risk_engine?.is_halted ? "bg-rose-500 animate-pulse" : "bg-emerald-500"
                }`}
              />
              <span className="font-bold text-sm text-slate-100">
                {health?.risk_engine?.is_halted ? "PLATFORM HALTED" : "PLATFORM RUNNING"}
              </span>
            </div>
          </div>

          <div className="flex gap-2">
            <button
              onClick={() => {
                setKillAction("HALT");
                setKillReason("");
              }}
              className="flex-1 py-2 rounded font-bold text-xs uppercase tracking-wide bg-rose-600 hover:bg-rose-500 text-white transition-colors flex items-center justify-center gap-1.5 shadow-lg shadow-rose-950/50"
            >
              <AlertTriangle className="w-3.5 h-3.5" /> Latch Halt
            </button>
            <button
              onClick={() => {
                setKillAction("CLEAR");
                setKillReason("");
              }}
              className="flex-1 py-2 rounded font-bold text-xs uppercase tracking-wide bg-slate-800 hover:bg-slate-700 text-emerald-300 border border-emerald-800/60 transition-colors flex items-center justify-center gap-1.5"
            >
              <CheckCircle className="w-3.5 h-3.5" /> Clear Halt
            </button>
          </div>
        </div>
      </div>

      {/* Kill Switch Modal / Reason Prompt */}
      {killAction && (
        <div className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-surface border border-surfaceBorder rounded-lg p-5 max-w-md w-full flex flex-col gap-4 shadow-2xl">
            <div className="flex items-center gap-2 border-b border-surfaceBorder pb-3">
              <AlertTriangle className={killAction === "HALT" ? "w-5 h-5 text-rose-500" : "w-5 h-5 text-emerald-400"} />
              <h3 className="font-bold text-sm text-slate-100">
                {killAction === "HALT" ? "Confirm Emergency Platform Halt" : "Initiate Probationary Recovery"}
              </h3>
            </div>

            <p className="text-xs text-slate-300">
              {killAction === "HALT"
                ? "This will atomically reject all incoming trade candidates and transition the risk engine to HALTED. An immutable audit record will be created."
                : "This will transition the risk engine to PROBATIONARY_RECOVERY with a 0.50x risk budget and deactivate active halt triggers."}
            </p>

            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] text-slate-400 font-semibold">
                Mandatory Audit Reason (min 5 chars):
              </label>
              <textarea
                value={killReason}
                onChange={(e) => setKillReason(e.target.value)}
                placeholder="Explain the operational reason for this action..."
                className="w-full p-2.5 rounded bg-background border border-surfaceBorder text-slate-200 text-xs focus:border-gold outline-none h-24 resize-none"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-surfaceBorder">
              <button
                type="button"
                onClick={() => setKillAction(null)}
                className="px-3 py-1.5 rounded border border-surfaceBorder bg-background text-slate-300 hover:bg-surfaceHover text-xs"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleToggleKillSwitch}
                disabled={isSubmittingKill || killReason.trim().length < 5}
                className={`px-4 py-1.5 rounded font-bold text-xs text-white transition-colors ${
                  killAction === "HALT" ? "bg-rose-600 hover:bg-rose-500" : "bg-emerald-600 hover:bg-emerald-500"
                } disabled:opacity-50`}
              >
                {isSubmittingKill ? "Executing..." : `Confirm ${killAction}`}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Section 2: Bounded Risk Policy Configuration */}
      <div className="bg-surface rounded border border-surfaceBorder p-4 flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surfaceBorder/60 pb-3">
          <div className="flex items-center gap-2">
            <Sliders className="w-4 h-4 text-gold" />
            <span className="font-semibold text-slate-200 uppercase tracking-wide">
              Bounded Risk Policy Governance
            </span>
          </div>
          {policy && (
            <div className="flex items-center gap-2 font-mono text-[10px]">
              <span className="text-slate-400">Version: {policy.version}</span>
              <span className="text-slate-600">|</span>
              <span className="text-gold">Fingerprint: {policy.configuration_fingerprint}</span>
            </div>
          )}
        </div>

        <form onSubmit={handleUpdatePolicy} className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] text-slate-400 font-semibold">
              Max Per-Trade Risk (0.001 - 0.030)
            </label>
            <input
              type="number"
              step="0.001"
              min="0.001"
              max="0.03"
              value={newPerTradeRisk}
              onChange={(e) => setNewPerTradeRisk(e.target.value)}
              className="p-2 rounded bg-background border border-surfaceBorder text-slate-200 font-mono text-xs focus:border-gold outline-none"
            />
            <span className="text-[10px] text-slate-500">Current: 1.0% equity</span>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] text-slate-400 font-semibold">
              Max Portfolio Heat (0.010 - 0.080)
            </label>
            <input
              type="number"
              step="0.005"
              min="0.01"
              max="0.08"
              value={newPortfolioHeat}
              onChange={(e) => setNewPortfolioHeat(e.target.value)}
              className="p-2 rounded bg-background border border-surfaceBorder text-slate-200 font-mono text-xs focus:border-gold outline-none"
            />
            <span className="text-[10px] text-slate-500">Current: 4.0% total heat</span>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] text-slate-400 font-semibold">
              Loss Streak Limit (2 - 10)
            </label>
            <input
              type="number"
              step="1"
              min="2"
              max="10"
              value={newConsecutiveLosses}
              onChange={(e) => setNewConsecutiveLosses(e.target.value)}
              className="p-2 rounded bg-background border border-surfaceBorder text-slate-200 font-mono text-xs focus:border-gold outline-none"
            />
            <span className="text-[10px] text-slate-500">Cooldown trigger threshold</span>
          </div>

          <div className="flex flex-col gap-1.5">
            <label className="text-[11px] text-slate-400 font-semibold">
              Max Quote Staleness (1.0s - 30.0s)
            </label>
            <input
              type="number"
              step="0.5"
              min="1.0"
              max="30.0"
              value={newQuoteStaleness}
              onChange={(e) => setNewQuoteStaleness(e.target.value)}
              className="p-2 rounded bg-background border border-surfaceBorder text-slate-200 font-mono text-xs focus:border-gold outline-none"
            />
            <span className="text-[10px] text-slate-500">Feed staleness gate</span>
          </div>

          <div className="md:col-span-2 lg:col-span-3 flex flex-col gap-1.5">
            <label className="text-[11px] text-slate-400 font-semibold">
              Mandatory Governance Change Reason:
            </label>
            <input
              type="text"
              value={policyUpdateReason}
              onChange={(e) => setPolicyUpdateReason(e.target.value)}
              placeholder="e.g., Adjusting per-trade risk ceiling for low-volatility Asian session regime."
              className="p-2 rounded bg-background border border-surfaceBorder text-slate-200 text-xs focus:border-gold outline-none"
            />
          </div>

          <div className="flex items-end">
            <button
              type="submit"
              disabled={isSubmittingPolicy || policyUpdateReason.trim().length < 5}
              className="w-full py-2 px-4 rounded bg-gold hover:bg-goldHover text-black font-bold text-xs uppercase tracking-wide transition-colors disabled:opacity-50"
            >
              {isSubmittingPolicy ? "Updating..." : "Commit Policy Update"}
            </button>
          </div>
        </form>
      </div>

      {/* Section 3: Phase 4 Model Registry */}
      <div className="bg-surface rounded border border-surfaceBorder p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between border-b border-surfaceBorder/60 pb-3">
          <div className="flex items-center gap-2">
            <Lock className="w-4 h-4 text-cyan-400" />
            <span className="font-semibold text-slate-200 uppercase tracking-wide">
              Phase 4 Institutional ML Model Registry
            </span>
          </div>
          <span className="text-slate-400 text-[11px]">
            {models.length} Models Registered
          </span>
        </div>

        <div className="overflow-x-auto rounded border border-surfaceBorder">
          <table className="w-full text-left border-collapse text-[11px]">
            <thead>
              <tr className="bg-background border-b border-surfaceBorder text-slate-400 font-sans">
                <th className="p-2">Model Name</th>
                <th className="p-2">Version</th>
                <th className="p-2">Architecture</th>
                <th className="p-2">Status</th>
                <th className="p-2">Brier Score</th>
                <th className="p-2">ECE</th>
                <th className="p-2">AUC-ROC</th>
                <th className="p-2">Inference Approval</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surfaceBorder/60 font-mono">
              {models.length === 0 ? (
                <tr>
                  <td colSpan={8} className="p-4 text-center text-slate-500 font-sans">
                    No models in registry.
                  </td>
                </tr>
              ) : (
                models.map((m, idx) => (
                  <tr key={idx} className="hover:bg-surfaceHover/50 transition-colors">
                    <td className="p-2 font-sans font-medium text-slate-300">{m.model_name}</td>
                    <td className="p-2 text-gold">{m.version}</td>
                    <td className="p-2 text-slate-400">{m.architecture}</td>
                    <td className="p-2">
                      <span className="px-1.5 py-0.5 rounded bg-emerald-950/60 text-emerald-300 border border-emerald-800 text-[10px]">
                        {m.status}
                      </span>
                    </td>
                    <td className="p-2 text-slate-300">
                      {m.brier_score !== undefined && m.brier_score !== null ? m.brier_score.toFixed(4) : "—"}
                    </td>
                    <td className="p-2 text-slate-300">
                      {m.expected_calibration_error !== undefined && m.expected_calibration_error !== null ? m.expected_calibration_error.toFixed(4) : "—"}
                    </td>
                    <td className="p-2 text-slate-300">
                      {m.auc_roc !== undefined && m.auc_roc !== null ? m.auc_roc.toFixed(4) : "—"}
                    </td>
                    <td className="p-2">
                      {m.approved_for_inference ? (
                        <span className="text-emerald-400 font-sans flex items-center gap-1">
                          <CheckCircle className="w-3 h-3" /> Approved
                        </span>
                      ) : (
                        <span className="text-rose-400 font-sans">Unapproved</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Section 4: Administrative Audit Log Feed */}
      <div className="bg-surface rounded border border-surfaceBorder p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between border-b border-surfaceBorder/60 pb-3">
          <div className="flex items-center gap-2">
            <FileText className="w-4 h-4 text-gold" />
            <span className="font-semibold text-slate-200 uppercase tracking-wide">
              Cryptographic Administrative Audit Trail
            </span>
          </div>
          <span className="text-slate-400 text-[11px]">
            {auditLogs.length} Recent Log Entries
          </span>
        </div>

        <div className="overflow-x-auto rounded border border-surfaceBorder">
          <table className="w-full text-left border-collapse text-[11px]">
            <thead>
              <tr className="bg-background border-b border-surfaceBorder text-slate-400 font-sans">
                <th className="p-2">Timestamp</th>
                <th className="p-2">Actor</th>
                <th className="p-2">Action</th>
                <th className="p-2">Target</th>
                <th className="p-2">Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surfaceBorder/60 font-mono">
              {auditLogs.length === 0 ? (
                <tr>
                  <td colSpan={5} className="p-4 text-center text-slate-500 font-sans">
                    No administrative audit logs recorded yet.
                  </td>
                </tr>
              ) : (
                auditLogs.map((log) => (
                  <tr key={log.id} className="hover:bg-surfaceHover/50 transition-colors">
                    <td className="p-2 text-slate-400 text-[10px]">
                      {formatInTimezone(log.created_at, timezone, {
                        includeDate: true,
                        includeSeconds: true,
                        includeTz: true,
                      })}
                    </td>
                    <td className="p-2 text-slate-300 font-sans">{log.actor_email}</td>
                    <td className="p-2 font-bold text-gold">{log.action}</td>
                    <td className="p-2 text-slate-400">{log.target_resource}</td>
                    <td className="p-2 text-slate-300 font-sans">{log.reason}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
