"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  DailyRiskMonitorData,
  RealtimeEventEnvelope,
} from "@/lib/types";
import {
  fetchDailyRiskMonitor,
  resetCircuitBreaker,
  updateTradingDayBoundary,
} from "@/lib/api";
import { formatUSD } from "@/lib/chart-utils";
import { formatInTimezone } from "@/lib/timezone";
import { RiskSizingCalculator } from "./RiskSizingCalculator";
import {
  Shield,
  ShieldAlert,
  ShieldCheck,
  AlertTriangle,
  RefreshCw,
  TrendingUp,
  TrendingDown,
  Activity,
  DollarSign,
  Percent,
  Layers,
  Clock,
  Lock,
  Unlock,
  Info,
  X,
  CheckCircle2,
  BarChart3,
  PieChart,
} from "lucide-react";

interface RiskManagementWorkspaceProps {
  currentPrice?: number;
  symbol?: string;
  token?: string;
  lastWsEvent?: RealtimeEventEnvelope | null;
}

function pctFmt(fraction: number, decimals = 2): string {
  return `${(fraction * 100).toFixed(decimals)}%`;
}

function barColor(ratio: number): string {
  if (ratio >= 0.85) return "bg-rose-500";
  if (ratio >= 0.6) return "bg-amber-400";
  return "bg-emerald-400";
}

function textTone(ratio: number): string {
  if (ratio >= 0.85) return "text-rose-400";
  if (ratio >= 0.6) return "text-amber-300";
  return "text-emerald-400";
}

export function RiskManagementWorkspace({
  currentPrice = 2650.0,
  symbol = "XAUUSD",
  token,
  lastWsEvent,
}: RiskManagementWorkspaceProps) {
  const [monitor, setMonitor] = useState<DailyRiskMonitorData | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [boundaryHour, setBoundaryHour] = useState<number>(0);
  const [isUpdatingBoundary, setIsUpdatingBoundary] = useState<boolean>(false);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);

  // Circuit breaker authorized reset modal state
  const [isResetModalOpen, setIsResetModalOpen] = useState<boolean>(false);
  const [resetReason, setResetReason] = useState<string>("");
  const [confirmReset, setConfirmReset] = useState<boolean>(false);
  const [isResetting, setIsResetting] = useState<boolean>(false);
  const [resetError, setResetError] = useState<string | null>(null);

  const loadMonitor = useCallback(
    async (hourOverride?: number) => {
      try {
        setIsLoading(true);
        setError(null);
        const h = hourOverride ?? boundaryHour;
        const data = await fetchDailyRiskMonitor(h, 0, token);
        setMonitor(data);
        if (hourOverride === undefined) {
          setBoundaryHour(data.trading_day.boundary_hour_utc);
        }
      } catch (err: unknown) {
        setError(
          err instanceof Error
            ? err.message
            : "Failed to load persistent daily risk monitor"
        );
      } finally {
        setIsLoading(false);
      }
    },
    [boundaryHour, token]
  );

  useEffect(() => {
    loadMonitor();
  }, [loadMonitor]);

  // Refresh when relevant WebSocket risk or execution events arrive
  useEffect(() => {
    if (!lastWsEvent) return;
    const t = lastWsEvent.event_type;
    if (
      t.startsWith("risk.") ||
      t.startsWith("order.") ||
      t.startsWith("position.") ||
      t.startsWith("ledger.")
    ) {
      loadMonitor();
    }
  }, [lastWsEvent, loadMonitor]);

  const handleBoundaryChange = async (nextHour: number) => {
    setBoundaryHour(nextHour);
    setStatusNotice(null);
    setIsUpdatingBoundary(true);
    try {
      await updateTradingDayBoundary(nextHour, 0, token);
      setStatusNotice(
        `Trading-day boundary updated to ${String(nextHour).padStart(2, "0")}:00 UTC.`
      );
      await loadMonitor(nextHour);
    } catch (err: unknown) {
      // Unauthenticated local viewer can still preview the boundary read-only
      await loadMonitor(nextHour);
      setStatusNotice(
        err instanceof Error
          ? `Read-only preview (${String(nextHour).padStart(2, "0")}:00 UTC). Sign in to persist boundary.`
          : null
      );
    } finally {
      setIsUpdatingBoundary(false);
    }
  };

  const handleResetSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setResetError(null);
    if (resetReason.trim().length < 8) {
      setResetError("Mandatory audit justification must be at least 8 characters.");
      return;
    }
    if (!confirmReset) {
      setResetError("Explicit confirmation checkbox must be checked.");
      return;
    }

    try {
      setIsResetting(true);
      const res = await resetCircuitBreaker(resetReason.trim(), true, token);
      setIsResetModalOpen(false);
      setResetReason("");
      setConfirmReset(false);
      setStatusNotice(
        `Circuit breaker reset by ${res.authorized_by} (re-anchored equity: ${formatUSD(
          res.reanchored_equity
        )}).`
      );
      await loadMonitor();
    } catch (err: unknown) {
      setResetError(
        err instanceof Error ? err.message : "Authorized circuit breaker reset failed"
      );
    } finally {
      setIsResetting(false);
    }
  };

  // Helper: render SVG Equity Curve from real settlements
  const renderEquityCurve = (data: DailyRiskMonitorData) => {
    const pts = data.charts.equity_curve;
    const hasHistory = data.charts.total_settlements > 0 && pts.length >= 2;
    if (!hasHistory) {
      return (
        <div
          className="h-44 flex flex-col items-center justify-center text-center px-4 rounded bg-background/60 border border-dashed border-surfaceBorder"
          data-testid="equity-curve-empty"
        >
          <TrendingUp className="w-6 h-6 text-cyanAccent/50 mb-1.5" />
          <p className="text-[11px] font-semibold text-slate-300">
            No Settled Paper Trades Recorded
          </p>
          <p className="text-[10px] text-slate-500 max-w-xs mt-0.5 font-sans">
            Starting baseline is {formatUSD(data.equity_metrics.starting_equity)}. The equity
            curve renders strictly from persisted ledger settlements — zero synthetic curves.
          </p>
        </div>
      );
    }

    const w = 440;
    const h = 160;
    const padX = 12;
    const padY = 16;
    const values = pts.map((p) => p.equity);
    const minVal = Math.min(...values);
    const maxVal = Math.max(...values);
    const span = Math.max(maxVal - minVal, 1);

    const coords = pts.map((p, idx) => {
      const x =
        padX + (idx / Math.max(pts.length - 1, 1)) * (w - padX * 2);
      const y = h - padY - ((p.equity - minVal) / span) * (h - padY * 2);
      return { x, y, pt: p };
    });

    const linePath = coords
      .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
      .join(" ");
    const areaPath = `${linePath} L${coords[coords.length - 1].x.toFixed(1)},${
      h - padY
    } L${coords[0].x.toFixed(1)},${h - padY} Z`;

    const isPositive = values[values.length - 1] >= values[0];
    const stroke = isPositive ? "#22D3EE" : "#FB7185";
    const fillId = isPositive ? "eqGradPos" : "eqGradNeg";

    return (
      <div className="space-y-1.5" data-testid="equity-curve-chart">
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-44 overflow-visible">
          <defs>
            <linearGradient id={fillId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
              <stop offset="100%" stopColor={stroke} stopOpacity="0.02" />
            </linearGradient>
          </defs>
          <line
            x1={padX}
            y1={h - padY}
            x2={w - padX}
            y2={h - padY}
            stroke="#1E2B3C"
            strokeDasharray="3 3"
          />
          <path d={areaPath} fill={`url(#${fillId})`} />
          <path d={linePath} fill="none" stroke={stroke} strokeWidth="2" />
          {coords.map((c, i) => (
            <circle key={i} cx={c.x} cy={c.y} r="2.8" fill={stroke}>
              <title>
                {`${formatInTimezone(c.pt.timestamp_utc)} · Equity: ${formatUSD(
                  c.pt.equity
                )}`}
              </title>
            </circle>
          ))}
        </svg>
        <div className="flex items-center justify-between text-[10px] text-slate-400 font-mono tabular-nums px-1">
          <span>Min: {formatUSD(minVal)}</span>
          <span>{data.charts.total_settlements} settled trades</span>
          <span>Max: {formatUSD(maxVal)}</span>
        </div>
      </div>
    );
  };

  // Helper: render SVG Daily P&L Bar Chart
  const renderDailyPnlChart = (data: DailyRiskMonitorData) => {
    const series = data.charts.daily_pnl_series;
    if (!series || series.length === 0) {
      return (
        <div
          className="h-44 flex flex-col items-center justify-center text-center px-4 rounded bg-background/60 border border-dashed border-surfaceBorder"
          data-testid="daily-pnl-empty"
        >
          <BarChart3 className="w-6 h-6 text-gold/50 mb-1.5" />
          <p className="text-[11px] font-semibold text-slate-300">
            No Daily Realized P&L Bars Yet
          </p>
          <p className="text-[10px] text-slate-500 max-w-xs mt-0.5 font-sans">
            Closed paper positions aggregate by canonical UTC trading day here.
          </p>
        </div>
      );
    }

    const w = 440;
    const h = 160;
    const padX = 18;
    const padY = 18;
    const maxAbs = Math.max(...series.map((d) => Math.abs(d.realized_pnl_usd)), 1);
    const midY = h / 2;
    const maxBarH = h / 2 - padY;
    const barSlot = (w - padX * 2) / Math.max(series.length, 1);
    const barW = Math.min(34, Math.max(10, barSlot * 0.6));

    return (
      <div className="space-y-1.5" data-testid="daily-pnl-chart">
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-44">
          <line
            x1={padX}
            y1={midY}
            x2={w - padX}
            y2={midY}
            stroke="#334155"
            strokeWidth="1"
          />
          {series.map((d, idx) => {
            const x = padX + idx * barSlot + (barSlot - barW) / 2;
            const barH = Math.max(2, (Math.abs(d.realized_pnl_usd) / maxAbs) * maxBarH);
            const isPos = d.realized_pnl_usd >= 0;
            const y = isPos ? midY - barH : midY;
            return (
              <g key={d.date_utc}>
                <rect
                  x={x}
                  y={y}
                  width={barW}
                  height={barH}
                  rx="2"
                  fill={isPos ? "#10B981" : "#F43F5E"}
                >
                  <title>{`${d.date_utc}: ${isPos ? "+" : ""}${formatUSD(
                    d.realized_pnl_usd
                  )} (${d.trade_count} trades)`}</title>
                </rect>
                <text
                  x={x + barW / 2}
                  y={h - 4}
                  textAnchor="middle"
                  fill="#94A3B8"
                  fontSize="9"
                >
                  {d.date_utc.slice(5)}
                </text>
              </g>
            );
          })}
        </svg>
        <div className="flex items-center justify-between text-[10px] text-slate-400 font-mono tabular-nums px-1">
          <span>{series.length} active trading day(s)</span>
          <span>
            Today:{" "}
            <strong
              className={
                data.equity_metrics.daily_realized_pnl >= 0
                  ? "text-emerald-400"
                  : "text-rose-400"
              }
            >
              {data.equity_metrics.daily_realized_pnl >= 0 ? "+" : ""}
              {formatUSD(data.equity_metrics.daily_realized_pnl)}
            </strong>
          </span>
        </div>
      </div>
    );
  };

  // Helper: render SVG Drawdown Underwater Chart
  const renderDrawdownChart = (data: DailyRiskMonitorData) => {
    const pts = data.charts.drawdown_curve;
    const hasHistory = data.charts.total_settlements > 0 && pts.length >= 2;
    if (!hasHistory) {
      return (
        <div
          className="h-36 flex flex-col items-center justify-center text-center px-4 rounded bg-background/60 border border-dashed border-surfaceBorder"
          data-testid="drawdown-chart-empty"
        >
          <TrendingDown className="w-5 h-5 text-rose-400/50 mb-1" />
          <p className="text-[11px] font-semibold text-slate-300">
            0.00% Realized Underwater Drawdown
          </p>
          <p className="text-[10px] text-slate-500 max-w-xs mt-0.5 font-sans">
            Peak-to-trough underwater curve updates from persisted ledger settlements.
          </p>
        </div>
      );
    }

    const w = 440;
    const h = 132;
    const padX = 12;
    const padY = 14;
    const maxDdPct = Math.max(
      ...pts.map((p) => p.drawdown_pct),
      data.risk_limits.max_daily_drawdown_pct,
      0.01
    );

    const coords = pts.map((p, idx) => {
      const x =
        padX + (idx / Math.max(pts.length - 1, 1)) * (w - padX * 2);
      const y = padY + (p.drawdown_pct / maxDdPct) * (h - padY * 2);
      return { x, y, pt: p };
    });

    const linePath = coords
      .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
      .join(" ");
    const areaPath = `${linePath} L${coords[coords.length - 1].x.toFixed(
      1
    )},${padY} L${coords[0].x.toFixed(1)},${padY} Z`;

    const limitY =
      padY +
      (data.risk_limits.max_daily_drawdown_pct / maxDdPct) * (h - padY * 2);

    return (
      <div className="space-y-1.5" data-testid="drawdown-chart">
        <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-36">
          <line
            x1={padX}
            y1={padY}
            x2={w - padX}
            y2={padY}
            stroke="#334155"
            strokeWidth="1"
          />
          <line
            x1={padX}
            y1={limitY}
            x2={w - padX}
            y2={limitY}
            stroke="#F43F5E"
            strokeDasharray="4 3"
            strokeOpacity="0.65"
          />
          <path d={areaPath} fill="rgba(244, 63, 94, 0.22)" />
          <path d={linePath} fill="none" stroke="#FB7185" strokeWidth="2" />
        </svg>
        <div className="flex items-center justify-between text-[10px] text-slate-400 font-mono tabular-nums px-1">
          <span>
            Current DD: {pctFmt(data.equity_metrics.current_drawdown_pct)}
          </span>
          <span className="text-rose-400">
            Daily Halt Limit: {pctFmt(data.risk_limits.max_daily_drawdown_pct)}
          </span>
        </div>
      </div>
    );
  };

  if (isLoading && !monitor) {
    return (
      <div className="flex-1 overflow-y-auto p-4 max-w-7xl mx-auto w-full space-y-3 font-mono text-xs">
        <div className="h-14 rounded-lg bg-surface border border-surfaceBorder animate-pulse" />
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {Array.from({ length: 8 }).map((_, i) => (
            <div
              key={i}
              className="h-20 rounded-lg bg-surface border border-surfaceBorder animate-pulse"
            />
          ))}
        </div>
      </div>
    );
  }

  if (error && !monitor) {
    return (
      <div className="flex-1 overflow-y-auto p-4 max-w-4xl mx-auto w-full font-mono text-xs">
        <div className="p-4 rounded-lg bg-rose-950/40 border border-rose-800/60 text-rose-200 space-y-2">
          <div className="flex items-center gap-2 font-bold">
            <AlertTriangle className="w-4 h-4 text-rose-400" />
            <span>Risk Monitor Unavailable (Fail-Closed)</span>
          </div>
          <p className="text-[11px] text-rose-300/90">{error}</p>
          <button
            onClick={() => loadMonitor()}
            className="px-3 py-1.5 rounded bg-surface hover:bg-surfaceHover border border-surfaceBorder text-slate-200 text-[11px]"
          >
            Retry Telemetry Fetch
          </button>
        </div>
      </div>
    );
  }

  if (!monitor) return null;

  const eq = monitor.equity_metrics;
  const lim = monitor.risk_limits;
  const cb = monitor.circuit_breaker;
  const spec = monitor.instrument_spec;
  const cost = monitor.cost_model;

  const dailyRealizedLossRatio =
    lim.max_daily_realized_loss_pct > 0
      ? Math.min(1, eq.daily_realized_loss_pct / lim.max_daily_realized_loss_pct)
      : 0;
  const drawdownRatio =
    lim.max_daily_drawdown_pct > 0
      ? Math.min(1, eq.current_drawdown_pct / lim.max_daily_drawdown_pct)
      : 0;
  const openRiskRatio =
    lim.max_open_risk_pct > 0
      ? Math.min(1, lim.open_risk_pct / lim.max_open_risk_pct)
      : 0;
  const positionsRatio =
    lim.max_concurrent_positions > 0
      ? Math.min(1, lim.open_positions_count / lim.max_concurrent_positions)
      : 0;
  const exposureRatio =
    lim.max_instrument_exposure_oz > 0
      ? Math.min(1, lim.gross_exposure_oz / lim.max_instrument_exposure_oz)
      : 0;
  const marginRatio =
    lim.max_margin_utilization_pct > 0
      ? Math.min(1, lim.margin_utilization_pct / lim.max_margin_utilization_pct)
      : 0;

  const freeEquityUsd = Math.max(0, eq.current_equity - lim.margin_used_usd);
  const freeEquityPct =
    eq.current_equity > 0 ? freeEquityUsd / eq.current_equity : 1;

  return (
    <div
      className="flex-1 overflow-y-auto min-h-0 px-3 py-3 md:px-5 md:py-4 space-y-4 font-mono text-xs"
      data-testid="risk-management-workspace"
    >
      <div className="max-w-7xl mx-auto w-full space-y-4">
        {/* 1. Header & Trading-Day Boundary Controls */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-surfaceBorder pb-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-cyanAccent/10 border border-cyanAccent/30 flex items-center justify-center shrink-0">
              <Shield className="w-4 h-4 text-cyanAccent" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm md:text-base font-bold text-slate-100 tracking-wide uppercase truncate">
                {spec.symbol} Institutional Risk Engine & Daily Monitor
              </h2>
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10px] text-slate-400">
                <span>
                  Trading Day: <strong className="text-slate-200">{monitor.trading_day.trading_day_key}</strong>
                </span>
                <span>·</span>
                <span title={`Canonical UTC Start: ${monitor.trading_day.day_start_utc}`}>
                  Session Start:{" "}
                  <strong className="text-cyanAccent">
                    {formatInTimezone(monitor.trading_day.day_start_utc, "Asia/Tashkent", {
                      includeDate: true,
                      includeSeconds: false,
                      includeTz: true,
                    })}
                  </strong>
                </span>
                <span>·</span>
                <span>
                  Evaluated:{" "}
                  {formatInTimezone(monitor.trading_day.evaluated_at_utc, "Asia/Tashkent", {
                    includeDate: false,
                    includeSeconds: true,
                    includeTz: true,
                  })}
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span className="px-2 py-1 rounded bg-amber-950/50 text-amber-300 border border-amber-700/50 text-[10px] font-semibold">
              LOCAL SIMULATION ONLY · ZERO BROKER ACCESS
            </span>

            <label className="flex items-center gap-1.5 bg-surface border border-surfaceBorder rounded px-2 py-1 text-[10px] text-slate-300">
              <Clock className="w-3 h-3 text-cyanAccent" />
              <span>Day Boundary (UTC):</span>
              <select
                value={boundaryHour}
                disabled={isUpdatingBoundary}
                onChange={(e) => handleBoundaryChange(Number(e.target.value))}
                className="bg-background border border-surfaceBorder rounded px-1 py-0.5 text-[10px] text-slate-100 focus:outline-none focus:border-cyanAccent"
                aria-label="Trading Day Boundary UTC Hour"
              >
                {[0, 1, 2, 4, 6, 8, 12, 17, 21, 22, 23].map((h) => (
                  <option key={h} value={h}>
                    {String(h).padStart(2, "0")}:00 UTC
                  </option>
                ))}
              </select>
            </label>

            <button
              onClick={() => loadMonitor()}
              disabled={isLoading}
              className="flex items-center gap-1 px-2.5 py-1 rounded bg-surface hover:bg-surfaceHover border border-surfaceBorder text-slate-200 text-[10px] transition-colors"
              title="Refresh Daily Risk Telemetry"
            >
              <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin text-cyanAccent" : ""}`} />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        {statusNotice && (
          <div className="px-3 py-2 rounded-lg bg-cyan-950/40 border border-cyan-800/60 text-cyan-200 text-[11px] flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-3.5 h-3.5 text-cyanAccent shrink-0" />
              <span>{statusNotice}</span>
            </div>
            <button
              onClick={() => setStatusNotice(null)}
              className="text-slate-400 hover:text-white"
              aria-label="Dismiss notice"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* 2. Paper-Only Risk Circuit Breaker Status Banner */}
        <div
          data-testid="circuit-breaker-banner"
          className={`rounded-lg border p-3.5 flex flex-wrap items-center justify-between gap-3 transition-colors ${
            cb.active
              ? "bg-rose-950/50 border-rose-700/80"
              : cb.risk_status === "WARNING"
              ? "bg-amber-950/40 border-amber-700/70"
              : "bg-emerald-950/25 border-emerald-800/50"
          }`}
        >
          <div className="flex items-start gap-3 min-w-0">
            {cb.active ? (
              <ShieldAlert className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
            ) : (
              <ShieldCheck
                className={`w-5 h-5 shrink-0 mt-0.5 ${
                  cb.risk_status === "WARNING" ? "text-amber-400" : "text-emerald-400"
                }`}
              />
            )}
            <div className="space-y-1 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`font-bold uppercase tracking-wide text-xs ${
                    cb.active
                      ? "text-rose-300"
                      : cb.risk_status === "WARNING"
                      ? "text-amber-300"
                      : "text-emerald-300"
                  }`}
                >
                  {cb.active
                    ? "PAPER RISK CIRCUIT BREAKER TRIPPED — NEW ENTRIES BLOCKED"
                    : cb.risk_status === "WARNING"
                    ? "RISK CIRCUIT BREAKER ARMED · ELEVATED UTILIZATION WARNING"
                    : "PAPER RISK CIRCUIT BREAKER ARMED · STATUS NORMAL"}
                </span>
                <span className="px-1.5 py-0.5 rounded bg-background/70 border border-surfaceBorder text-[10px] text-slate-300">
                  PERSISTENT · NO AUTO-RESUME ON RESTART
                </span>
              </div>

              {cb.active ? (
                <div className="text-[11px] text-rose-200/90 space-y-0.5 font-sans">
                  <p>
                    <strong className="font-mono text-rose-300">
                      [{cb.breached_limit_type || "LIMIT_BREACH"}]
                    </strong>{" "}
                    {cb.breach_reason ||
                      "Configured daily risk limit breached. Simulated entries are halted."}
                  </p>
                  <p className="text-[10px] text-rose-300/80 font-mono">
                    Tripped at:{" "}
                    {cb.tripped_at_utc
                      ? formatInTimezone(cb.tripped_at_utc, "Asia/Tashkent")
                      : "Recorded"}{" "}
                    · Open simulated positions are preserved and remain manageable/closable.
                  </p>
                </div>
              ) : (
                <p className="text-[11px] text-slate-400 font-sans">
                  Backend risk engine enforces hard per-trade ({pctFmt(lim.max_per_trade_risk_pct)}),
                  daily realized loss ({pctFmt(lim.max_daily_realized_loss_pct)}), daily equity
                  drawdown ({pctFmt(lim.max_daily_drawdown_pct)}), exposure ({lim.max_instrument_exposure_oz}{" "}
                  oz), and margin ({pctFmt(lim.max_margin_utilization_pct)}) ceilings before order
                  admission.
                </p>
              )}
            </div>
          </div>

          {cb.active && (
            <button
              onClick={() => {
                setResetError(null);
                setIsResetModalOpen(true);
              }}
              data-testid="open-circuit-breaker-reset-btn"
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-rose-600 hover:bg-rose-500 text-white font-semibold text-[11px] transition-colors shrink-0"
            >
              <Unlock className="w-3.5 h-3.5" />
              <span>Authorized Reset</span>
            </button>
          )}
        </div>

        {/* 3. Daily Risk Monitor KPI Grid */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 tabular-nums">
          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>STARTING EQUITY</span>
              <DollarSign className="w-3.5 h-3.5 text-slate-500" />
            </div>
            <div className="text-base font-bold text-slate-100 mt-1">
              {formatUSD(eq.starting_equity)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Peak: {formatUSD(eq.peak_equity)}
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>CURRENT EQUITY</span>
              <Activity className="w-3.5 h-3.5 text-cyanAccent" />
            </div>
            <div className="text-base font-bold text-cyanAccent mt-1">
              {formatUSD(eq.current_equity)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Settled: {formatUSD(eq.settled_balance)}
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>DAILY REALIZED P&L</span>
              <TrendingUp className="w-3.5 h-3.5 text-emerald-400" />
            </div>
            <div
              className={`text-base font-bold mt-1 ${
                eq.daily_realized_pnl >= 0 ? "text-emerald-400" : "text-rose-400"
              }`}
            >
              {eq.daily_realized_pnl >= 0 ? "+" : ""}
              {formatUSD(eq.daily_realized_pnl)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Cumulative: {eq.realized_pnl >= 0 ? "+" : ""}
              {formatUSD(eq.realized_pnl)}
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>UNREALIZED P&L</span>
              <Layers className="w-3.5 h-3.5 text-gold" />
            </div>
            <div
              className={`text-base font-bold mt-1 ${
                eq.unrealized_pnl >= 0 ? "text-emerald-400" : "text-rose-400"
              }`}
            >
              {eq.unrealized_pnl >= 0 ? "+" : ""}
              {formatUSD(eq.unrealized_pnl)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5 truncate">
              Quote: {cost.quote_available ? cost.quote_source : "UNAVAILABLE"}
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>DAILY LOSS ($ / %)</span>
              <TrendingDown className="w-3.5 h-3.5 text-rose-400" />
            </div>
            <div
              className={`text-base font-bold mt-1 ${
                eq.daily_loss_usd > 0 ? "text-rose-400" : "text-slate-100"
              }`}
            >
              {formatUSD(eq.daily_loss_usd)}{" "}
              <span className="text-xs font-normal text-slate-400">
                ({pctFmt(eq.daily_loss_pct)})
              </span>
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Realized Loss: {pctFmt(eq.daily_realized_loss_pct)} /{" "}
              {pctFmt(lim.max_daily_realized_loss_pct)}
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>REMAINING DAILY ALLOWANCE</span>
              <ShieldCheck className="w-3.5 h-3.5 text-emerald-400" />
            </div>
            <div className="text-base font-bold text-emerald-400 mt-1">
              {formatUSD(eq.remaining_daily_risk_allowance_usd)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Before {pctFmt(lim.max_daily_realized_loss_pct)} realized halt
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>CURRENT DRAWDOWN</span>
              <Percent className="w-3.5 h-3.5 text-amber-400" />
            </div>
            <div className={`text-base font-bold mt-1 ${textTone(drawdownRatio)}`}>
              {pctFmt(eq.current_drawdown_pct)}
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              {formatUSD(eq.current_drawdown_usd)} below peak
            </div>
          </div>

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder">
            <div className="text-[10px] text-slate-400 flex items-center justify-between">
              <span>OPEN POSITION RISK (HEAT)</span>
              <Shield className="w-3.5 h-3.5 text-gold" />
            </div>
            <div className={`text-base font-bold mt-1 ${textTone(openRiskRatio)}`}>
              {pctFmt(lim.open_risk_pct)}{" "}
              <span className="text-xs font-normal text-slate-400">
                ({formatUSD(lim.open_risk_usd)})
              </span>
            </div>
            <div className="text-[10px] text-slate-500 mt-0.5">
              Ceiling: {pctFmt(lim.max_open_risk_pct)} · {lim.open_positions_count}/
              {lim.max_concurrent_positions} pos
            </div>
          </div>
        </div>

        {/* 4. Backend-Enforced Risk Limits & Exposure Distribution */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
          {/* 7 Hard Risk Limit Meters */}
          <div className="lg:col-span-2 p-3.5 rounded-lg bg-surface border border-surfaceBorder space-y-3">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-2">
              <div className="flex items-center gap-2">
                <Lock className="w-4 h-4 text-cyanAccent" />
                <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide">
                  Backend-Enforced Risk Allocation Limits
                </h3>
              </div>
              <span className="text-[10px] text-slate-400">
                Max Per-Trade Risk Ceiling:{" "}
                <strong className="text-gold">{pctFmt(lim.max_per_trade_risk_pct)}</strong>
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 tabular-nums">
              {[
                {
                  label: "Daily Realized Loss",
                  current: pctFmt(eq.daily_realized_loss_pct),
                  limit: pctFmt(lim.max_daily_realized_loss_pct),
                  sub: `${formatUSD(eq.daily_realized_loss_usd)} realized loss`,
                  ratio: dailyRealizedLossRatio,
                },
                {
                  label: "Daily Equity Drawdown",
                  current: pctFmt(eq.current_drawdown_pct),
                  limit: pctFmt(lim.max_daily_drawdown_pct),
                  sub: `${formatUSD(eq.current_drawdown_usd)} peak-to-trough`,
                  ratio: drawdownRatio,
                },
                {
                  label: "Aggregate Open-Position Risk",
                  current: pctFmt(lim.open_risk_pct),
                  limit: pctFmt(lim.max_open_risk_pct),
                  sub: `${formatUSD(lim.open_risk_usd)} committed SL risk`,
                  ratio: openRiskRatio,
                },
                {
                  label: "Simultaneous Open Positions",
                  current: `${lim.open_positions_count}`,
                  limit: `${lim.max_concurrent_positions} max`,
                  sub: "Concurrent simulated entries",
                  ratio: positionsRatio,
                },
                {
                  label: `${spec.symbol} Instrument Exposure`,
                  current: `${lim.gross_exposure_oz.toFixed(1)} oz`,
                  limit: `${lim.max_instrument_exposure_oz.toFixed(0)} oz`,
                  sub: `Net: ${lim.net_exposure_oz >= 0 ? "+" : ""}${lim.net_exposure_oz.toFixed(1)} oz`,
                  ratio: exposureRatio,
                },
                {
                  label: "Margin Utilization",
                  current: pctFmt(lim.margin_utilization_pct),
                  limit: pctFmt(lim.max_margin_utilization_pct),
                  sub: `${formatUSD(lim.margin_used_usd)} margin allocated`,
                  ratio: marginRatio,
                },
              ].map((m) => (
                <div
                  key={m.label}
                  className="p-2.5 rounded bg-background/70 border border-surfaceBorder/80 space-y-1.5"
                >
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-slate-300 font-medium">{m.label}</span>
                    <span className={`font-bold ${textTone(m.ratio)}`}>
                      {m.current}{" "}
                      <span className="text-slate-500 font-normal">/ {m.limit}</span>
                    </span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-slate-800 overflow-hidden">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${barColor(
                        m.ratio
                      )}`}
                      style={{ width: `${Math.max(m.ratio * 100, m.ratio > 0 ? 2 : 0)}%` }}
                    />
                  </div>
                  <div className="text-[10px] text-slate-500">{m.sub}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Capital & Exposure Distribution Panel */}
          <div className="p-3.5 rounded-lg bg-surface border border-surfaceBorder flex flex-col justify-between gap-3">
            <div className="space-y-3">
              <div className="flex items-center gap-2 border-b border-surfaceBorder pb-2">
                <PieChart className="w-4 h-4 text-gold" />
                <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide">
                  Capital & Exposure Distribution
                </h3>
              </div>

              {/* Stacked Capital Bar */}
              <div className="space-y-1.5">
                <div className="flex justify-between text-[10px] text-slate-400">
                  <span>Equity Capital Allocation</span>
                  <span>{formatUSD(eq.current_equity)}</span>
                </div>
                <div className="h-3 w-full rounded-full bg-slate-800 overflow-hidden flex">
                  <div
                    className="h-full bg-gold transition-all duration-300"
                    style={{ width: `${Math.min(100, lim.margin_utilization_pct * 100)}%` }}
                    title={`Margin Used: ${formatUSD(lim.margin_used_usd)}`}
                  />
                  <div
                    className="h-full bg-cyanAccent/70 transition-all duration-300"
                    style={{ width: `${Math.min(100, lim.open_risk_pct * 100)}%` }}
                    title={`Committed Risk: ${formatUSD(lim.open_risk_usd)}`}
                  />
                  <div
                    className="h-full bg-emerald-500/40 flex-1"
                    title={`Unencumbered Equity: ${formatUSD(freeEquityUsd)}`}
                  />
                </div>
              </div>

              <div className="space-y-1.5 text-[11px] tabular-nums">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-slate-400">
                    <span className="w-2 h-2 rounded-full bg-gold" />
                    Margin Allocated
                  </span>
                  <span className="text-slate-200 font-semibold">
                    {formatUSD(lim.margin_used_usd)} ({pctFmt(lim.margin_utilization_pct)})
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-slate-400">
                    <span className="w-2 h-2 rounded-full bg-cyanAccent" />
                    Committed Stop Risk
                  </span>
                  <span className="text-slate-200 font-semibold">
                    {formatUSD(lim.open_risk_usd)} ({pctFmt(lim.open_risk_pct)})
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1.5 text-slate-400">
                    <span className="w-2 h-2 rounded-full bg-emerald-500/70" />
                    Free Equity Headroom
                  </span>
                  <span className="text-emerald-400 font-semibold">
                    {formatUSD(freeEquityUsd)} ({pctFmt(freeEquityPct)})
                  </span>
                </div>
              </div>
            </div>

            {/* Net Directional Exposure */}
            <div className="p-2.5 rounded bg-background/70 border border-surfaceBorder/80 space-y-1 text-[10px]">
              <div className="flex justify-between text-slate-400">
                <span>Instrument Focus</span>
                <span className="text-gold font-bold">{spec.symbol} (Spot Gold)</span>
              </div>
              <div className="flex justify-between text-slate-400">
                <span>Gross / Net Exposure</span>
                <span className="text-slate-200 tabular-nums">
                  {lim.gross_exposure_oz.toFixed(1)} oz /{" "}
                  {lim.net_exposure_oz >= 0 ? "+" : ""}
                  {lim.net_exposure_oz.toFixed(1)} oz
                </span>
              </div>
              <div className="flex justify-between text-slate-400">
                <span>Account / Portfolio</span>
                <span className="text-slate-300 truncate max-w-[140px]">
                  {monitor.account_id}
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* 5. Real DB-Backed Charts: Equity Curve, Daily P&L, Drawdown */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          <div className="p-3.5 rounded-lg bg-surface border border-surfaceBorder space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide flex items-center gap-1.5">
                <TrendingUp className="w-3.5 h-3.5 text-cyanAccent" />
                Paper Account Equity Curve
              </h3>
              <span className="text-[10px] text-slate-500">Ledger-Verified</span>
            </div>
            {renderEquityCurve(monitor)}
          </div>

          <div className="p-3.5 rounded-lg bg-surface border border-surfaceBorder space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide flex items-center gap-1.5">
                <BarChart3 className="w-3.5 h-3.5 text-gold" />
                Daily Realized P&L Distribution
              </h3>
              <span className="text-[10px] text-slate-500">Canonical UTC Days</span>
            </div>
            {renderDailyPnlChart(monitor)}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          {/* Drawdown Underwater Chart */}
          <div className="p-3.5 rounded-lg bg-surface border border-surfaceBorder space-y-2">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide flex items-center gap-1.5">
                <TrendingDown className="w-3.5 h-3.5 text-rose-400" />
                Equity Drawdown Curve
              </h3>
              <span className="text-[10px] text-slate-500">
                Halt Threshold: {pctFmt(lim.max_daily_drawdown_pct)}
              </span>
            </div>
            {renderDrawdownChart(monitor)}
          </div>

          {/* Contract Specification & Transaction Cost Assumptions */}
          <div className="p-3.5 rounded-lg bg-surface border border-surfaceBorder space-y-2.5">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-1.5">
              <h3 className="font-bold text-slate-200 uppercase text-[11px] tracking-wide flex items-center gap-1.5">
                <Info className="w-3.5 h-3.5 text-cyanAccent" />
                {spec.symbol} Contract Spec & Cost Model Assumptions
              </h3>
              <span className="text-[10px] text-slate-500">{cost.name}</span>
            </div>

            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[11px] tabular-nums">
              <div className="flex justify-between">
                <span className="text-slate-400">Contract Size:</span>
                <span className="text-slate-100">
                  {spec.contract_size} {spec.contract_unit}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Tick Size / Value:</span>
                <span className="text-slate-100">
                  ${spec.tick_size.toFixed(2)} / ${spec.tick_value_usd.toFixed(2)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Volume Bounds:</span>
                <span className="text-slate-100">
                  {spec.min_volume}–{spec.max_volume} lots
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Min Stop Distance:</span>
                <span className="text-slate-100">
                  ${spec.min_stop_distance_usd.toFixed(2)}/oz
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Commission Model:</span>
                <span className="text-slate-100">
                  ${cost.commission_per_lot_usd.toFixed(2)}/lot
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Slippage Reserve:</span>
                <span className="text-slate-100">
                  ${cost.slippage_per_ounce_usd.toFixed(2)}/oz
                </span>
              </div>
            </div>

            {/* Explicit Overnight Financing / Swap Limitation Disclosure */}
            <div
              data-testid="financing-limitation-notice"
              className="p-2 rounded bg-amber-950/35 border border-amber-800/50 text-amber-200/90 text-[10px] font-sans flex items-start gap-2"
            >
              <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
              <div>
                <strong className="font-mono text-amber-300 uppercase">
                  Financing / Swap Limitation:
                </strong>{" "}
                {cost.financing_limitation_note}
              </div>
            </div>
          </div>
        </div>

        {/* 6. Embedded Non-Executing Position Sizing Preview */}
        <RiskSizingCalculator currentPrice={currentPrice || 2650.0} symbol={symbol} />
      </div>

      {/* Authorized Circuit Breaker Reset Confirmation Modal */}
      {isResetModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Authorized Circuit Breaker Reset"
          data-testid="circuit-breaker-reset-modal"
        >
          <div className="w-full max-w-md rounded-xl bg-surface border border-rose-700/70 shadow-2xl p-4 space-y-3 font-mono text-xs">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-2.5">
              <div className="flex items-center gap-2 text-rose-300 font-bold">
                <ShieldAlert className="w-4 h-4 text-rose-400" />
                <span>AUTHORIZED CIRCUIT BREAKER RESET</span>
              </div>
              <button
                onClick={() => setIsResetModalOpen(false)}
                className="text-slate-400 hover:text-white"
                aria-label="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-2.5 rounded bg-rose-950/40 border border-rose-800/60 text-rose-200 text-[11px] font-sans space-y-1">
              <p>
                <strong>Breached Threshold:</strong>{" "}
                {cb.breached_limit_type || "DAILY_RISK_LIMIT"}
              </p>
              <p>{cb.breach_reason}</p>
              <p className="text-[10px] text-rose-300/80">
                Resetting re-anchors today&apos;s paper baseline to current equity (
                {formatUSD(eq.current_equity)}) and writes an immutable audit event.
              </p>
            </div>

            <form onSubmit={handleResetSubmit} className="space-y-3">
              <div className="space-y-1">
                <label className="text-[10px] text-slate-300 block">
                  Mandatory Audit Reason (min 8 chars)
                </label>
                <textarea
                  rows={3}
                  value={resetReason}
                  onChange={(e) => setResetReason(e.target.value)}
                  placeholder="Reviewed realized losses and confirmed paper simulation parameters..."
                  className="w-full rounded bg-background border border-surfaceBorder px-2.5 py-1.5 text-slate-100 text-[11px] focus:outline-none focus:border-cyanAccent"
                  required
                />
              </div>

              <label className="flex items-start gap-2 text-[11px] text-slate-300 cursor-pointer font-sans">
                <input
                  type="checkbox"
                  checked={confirmReset}
                  onChange={(e) => setConfirmReset(e.target.checked)}
                  className="mt-0.5 rounded border-surfaceBorder bg-background"
                />
                <span>
                  I authorize releasing the local paper-only risk halt and acknowledge
                  all prior daily losses remain permanently recorded in the ledger.
                </span>
              </label>

              {resetError && (
                <div className="p-2 rounded bg-rose-950/60 border border-rose-800 text-rose-300 text-[10px]">
                  {resetError}
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setIsResetModalOpen(false)}
                  className="px-3 py-1.5 rounded bg-background border border-surfaceBorder text-slate-300 hover:text-white text-[11px]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isResetting}
                  className="px-3 py-1.5 rounded bg-rose-600 hover:bg-rose-500 text-white font-semibold text-[11px] disabled:opacity-50"
                >
                  {isResetting ? "Resetting..." : "Confirm Authorized Reset"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
