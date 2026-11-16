"use client";

import React from "react";
import { TradeDecisionCandidate } from "@/lib/types";
import { formatPrice } from "@/lib/chart-utils";
import {
  CheckCircle2,
  Clock,
  XCircle,
  AlertTriangle,
  Fingerprint,
  Cpu,
  TrendingUp,
  TrendingDown,
  PauseCircle,
  ShieldCheck,
  Info,
} from "lucide-react";

interface DecisionHUDProps {
  candidate?: TradeDecisionCandidate;
  isLoading?: boolean;
}

export function DecisionHUD({ candidate, isLoading }: DecisionHUDProps) {
  if (isLoading) {
    return (
      <div className="bg-surface border border-surfaceBorder rounded-lg p-4 animate-pulse text-xs">
        <div className="h-4 bg-slate-800 rounded w-1/3 mb-3" />
        <div className="h-8 bg-slate-800 rounded w-full mb-3" />
        <div className="h-16 bg-slate-800 rounded w-full" />
      </div>
    );
  }

  if (!candidate) {
    return (
      <div className="bg-surface border border-surfaceBorder rounded-lg p-4 text-xs text-slate-500 text-center">
        No pre-trade decision candidate available.
      </div>
    );
  }

  const status = candidate.decision_status;
  const direction = candidate.direction || "WAIT";

  const pBuy = (candidate.model_probabilities?.p_buy ?? 0.3333) * 100;
  const pSell = (candidate.model_probabilities?.p_sell ?? 0.3333) * 100;
  const pWait = (candidate.model_probabilities?.p_wait ?? 0.3334) * 100;

  const isEvJustified = candidate.ev_calculation?.is_justified ?? false;
  const netEv = candidate.ev_calculation?.net_ev_usd_per_oz ?? 0.0;

  return (
    <div className="bg-surface border border-surfaceBorder rounded-lg p-3.5 flex flex-col gap-3 text-xs">
      {/* Header with Title and Decision Status */}
      <div className="flex items-center justify-between pb-2 border-b border-surfaceBorder">
        <div className="flex items-center gap-2">
          <Cpu className="w-4 h-4 text-gold" />
          <h2 className="font-semibold text-slate-200 uppercase tracking-wide text-[11px]">
            Phase 5 Pre-Trade Decision HUD
          </h2>
        </div>

        {/* Status Badge */}
        <div className="flex items-center gap-1.5">
          {status === "APPROVED" && (
            <span className="flex items-center gap-1 px-2 py-0.5 rounded font-semibold text-[11px] bg-tradeGreen-subtle text-tradeGreen border border-emerald-500/40">
              <CheckCircle2 className="w-3.5 h-3.5" />
              APPROVED
            </span>
          )}
          {status === "WAIT" && (
            <span className="flex items-center gap-1 px-2 py-0.5 rounded font-semibold text-[11px] bg-tradeAmber-subtle text-tradeAmber border border-amber-500/40">
              <Clock className="w-3.5 h-3.5" />
              WAIT
            </span>
          )}
          {status === "REJECTED" && (
            <span className="flex items-center gap-1 px-2 py-0.5 rounded font-semibold text-[11px] bg-tradeRed-subtle text-tradeRed border border-red-500/40">
              <XCircle className="w-3.5 h-3.5" />
              REJECTED
            </span>
          )}
        </div>
      </div>

      {/* Direction & Net Expected Value Cards */}
      <div className="grid grid-cols-2 gap-2">
        {/* Direction Card */}
        <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col justify-between">
          <span className="text-slate-500 text-[10px] uppercase">Recommended Direction</span>
          <div className="flex items-center gap-1.5 mt-1">
            {direction === "BUY" && (
              <>
                <TrendingUp className="w-4 h-4 text-tradeGreen" />
                <span className="text-sm font-bold text-tradeGreen">BUY</span>
              </>
            )}
            {direction === "SELL" && (
              <>
                <TrendingDown className="w-4 h-4 text-tradeRed" />
                <span className="text-sm font-bold text-tradeRed">SELL</span>
              </>
            )}
            {direction === "WAIT" && (
              <>
                <PauseCircle className="w-4 h-4 text-tradeAmber" />
                <span className="text-sm font-bold text-tradeAmber">WAIT</span>
              </>
            )}
          </div>
        </div>

        {/* Expected Value Card */}
        <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-slate-500 text-[10px] uppercase">Net Expected Value</span>
            {!isEvJustified && (
              <span className="text-[9px] text-amber-400 font-mono px-1 rounded bg-amber-950/50">
                UNJUSTIFIED
              </span>
            )}
          </div>
          <div className="flex items-baseline gap-1 mt-1 font-mono">
            <span
              className={`text-sm font-bold tabular-nums ${
                netEv > 0 ? "text-tradeGreen" : netEv < 0 ? "text-tradeRed" : "text-slate-400"
              }`}
            >
              {netEv > 0 ? `+$${formatPrice(netEv, 2)}` : `$${formatPrice(netEv, 2)}`}
            </span>
            <span className="text-[10px] text-slate-500">/ oz</span>
          </div>
        </div>
      </div>

      {/* Calibrated Model Probabilities */}
      <div className="bg-background border border-surfaceBorder rounded p-2.5 flex flex-col gap-1.5">
        <div className="flex items-center justify-between text-[10px] text-slate-400">
          <span className="uppercase font-semibold text-slate-400">Calibrated ML Probabilities</span>
          <span className="font-mono text-slate-500">3-Class Softmax</span>
        </div>

        {/* Visual Probability Bar */}
        <div className="h-2 w-full rounded bg-slate-900 flex overflow-hidden">
          <div
            style={{ width: `${pBuy}%` }}
            className="bg-emerald-500 transition-all duration-300"
            title={`BUY: ${pBuy.toFixed(1)}%`}
          />
          <div
            style={{ width: `${pWait}%` }}
            className="bg-amber-500 transition-all duration-300"
            title={`WAIT: ${pWait.toFixed(1)}%`}
          />
          <div
            style={{ width: `${pSell}%` }}
            className="bg-red-500 transition-all duration-300"
            title={`SELL: ${pSell.toFixed(1)}%`}
          />
        </div>

        {/* Values Breakdown */}
        <div className="grid grid-cols-3 gap-1 pt-1 text-center font-mono text-[10px] tabular-nums">
          <div className="rounded bg-surface px-1.5 py-0.5">
            <span className="text-slate-500 block text-[9px]">P(BUY)</span>
            <span className="text-tradeGreen font-semibold">{pBuy.toFixed(1)}%</span>
          </div>
          <div className="rounded bg-surface px-1.5 py-0.5">
            <span className="text-slate-500 block text-[9px]">P(WAIT)</span>
            <span className="text-tradeAmber font-semibold">{pWait.toFixed(1)}%</span>
          </div>
          <div className="rounded bg-surface px-1.5 py-0.5">
            <span className="text-slate-500 block text-[9px]">P(SELL)</span>
            <span className="text-tradeRed font-semibold">{pSell.toFixed(1)}%</span>
          </div>
        </div>
      </div>

      {/* Rejection / Gate Failure Callouts */}
      {candidate.rejection_reasons && candidate.rejection_reasons.length > 0 && (
        <div className="rounded border border-amber-900/60 bg-amber-950/20 p-2.5 flex flex-col gap-1">
          <div className="flex items-center gap-1.5 text-amber-300 text-[10px] font-semibold uppercase">
            <AlertTriangle className="w-3 h-3 text-amber-400" />
            <span>Active Gates & Rejection Reasons</span>
          </div>
          <ul className="list-disc list-inside space-y-0.5 text-[10px] text-amber-200/80 font-mono">
            {candidate.rejection_reasons.map((r, idx) => (
              <li key={idx} className="leading-tight">
                {r}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Model Provenance & Fingerprint Audit */}
      <div className="border-t border-surfaceBorder pt-2 flex flex-col gap-1.5 text-[10px] text-slate-400">
        <div className="flex items-center justify-between font-mono">
          <span className="text-slate-500">Model Provenance:</span>
          <span className="text-slate-300">
            {candidate.model_provenance?.model_version || "lightgbm_v4.1"} ·{" "}
            {candidate.model_provenance?.calibration_version || "isotonic_v1"}
          </span>
        </div>

        <div className="flex items-center justify-between font-mono">
          <div className="flex items-center gap-1 text-slate-500">
            <Fingerprint className="w-3 h-3 text-gold" />
            <span>Decision Fingerprint:</span>
          </div>
          <span className="text-gold font-semibold tracking-wider">
            {candidate.decision_fingerprint}
          </span>
        </div>

        {candidate.reservation_reference ? (
          <div className="flex items-center justify-between font-mono text-emerald-400">
            <span className="text-slate-500">Headroom Reservation:</span>
            <span>{candidate.reservation_reference}</span>
          </div>
        ) : (
          <div className="flex items-center justify-between font-mono text-slate-500">
            <span>Headroom Reservation:</span>
            <span>NONE (Zero allocated)</span>
          </div>
        )}
      </div>

      {/* Regulatory & Safety Notice */}
      <div className="rounded bg-background border border-surfaceBorder p-2 text-[9px] text-slate-500 flex items-start gap-1.5 leading-snug">
        <ShieldCheck className="w-3.5 h-3.5 text-slate-400 shrink-0 mt-0.5" />
        <span>
          <strong>Pre-Trade Simulation Only:</strong> An APPROVED status signifies that local quantitative risk gates and EV hurdles were cleared. Zero broker orders have been submitted.
        </span>
      </div>
    </div>
  );
}
