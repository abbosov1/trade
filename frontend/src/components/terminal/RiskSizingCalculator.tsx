"use client";

import React, { useEffect, useRef, useState } from "react";
import { RiskSizingPreviewResponse } from "@/lib/types";
import { previewRiskSizing } from "@/lib/api";
import { formatPrice, formatUSD } from "@/lib/chart-utils";
import {
  Calculator,
  Shield,
  AlertCircle,
  CheckCircle2,
  Lock,
} from "lucide-react";

interface RiskSizingCalculatorProps {
  currentPrice?: number;
  symbol?: string;
}

export function RiskSizingCalculator({
  currentPrice = 2650.0,
  symbol = "XAUUSD",
}: RiskSizingCalculatorProps) {
  const [entryPrice, setEntryPrice] = useState<number>(currentPrice);
  const [slPrice, setSlPrice] = useState<number>(Number((currentPrice - 10.0).toFixed(2)));
  const [equity, setEquity] = useState<number>(100000.0);
  const [riskPct, setRiskPct] = useState<number>(0.01);
  const userEditedPriceRef = useRef<boolean>(false);

  const [previewResult, setPreviewResult] = useState<RiskSizingPreviewResponse | null>(null);
  const [isCalculating, setIsCalculating] = useState<boolean>(false);
  const [calcError, setCalcError] = useState<string | null>(null);

  useEffect(() => {
    if (!userEditedPriceRef.current && currentPrice > 0) {
      setEntryPrice(Number(currentPrice.toFixed(2)));
      setSlPrice(Number((currentPrice - 10.0).toFixed(2)));
    }
  }, [currentPrice]);

  const handleCalculatePreview = async () => {
    setIsCalculating(true);
    setCalcError(null);
    try {
      const res = await previewRiskSizing({
        symbol,
        entry_price: Number(entryPrice),
        sl_price: Number(slPrice),
        account_equity: Number(equity),
        risk_pct: Number(riskPct),
      });
      setPreviewResult(res);
    } catch (err: any) {
      setCalcError(err.message || "Failed to calculate sizing preview");
    } finally {
      setIsCalculating(false);
    }
  };

  return (
    <div className="bg-surface border border-surfaceBorder rounded-lg p-3.5 flex flex-col gap-3 text-xs">
      {/* Title & Preview Badge */}
      <div className="flex items-center justify-between pb-2 border-b border-surfaceBorder">
        <div className="flex items-center gap-2">
          <Calculator className="w-4 h-4 text-gold" />
          <h2 className="font-semibold text-slate-200 uppercase tracking-wide text-[11px]">
            Risk & Position Sizing Preview
          </h2>
        </div>
        <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-300 text-[10px] font-mono">
          <Lock className="w-2.5 h-2.5 text-gold" />
          <span>NON-EXECUTING PREVIEW</span>
        </div>
      </div>

      {/* Authoritative Contract Spec & Policy Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-slate-400 bg-background/70 border border-surfaceBorder/70 rounded px-2.5 py-1.5">
        <span>
          <strong className="text-gold">{symbol}</strong> · 100 oz/lot · Tick $0.01 ($1.00) · Lots 0.01–50.00
        </span>
        <span className="text-cyanAccent">
          Max Risk Ceiling: 1.00%/trade · Paper sim assumes $5/lot comm &amp; $0.10/oz slippage (Exness Demo spec: $0/lot)
        </span>
      </div>

      {/* Input Parameters Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        <div className="flex flex-col gap-1">
          <label className="text-[10px] text-slate-400">Entry Price ($)</label>
          <input
            type="number"
            step="0.01"
            value={entryPrice}
            onChange={(e) => {
              userEditedPriceRef.current = true;
              setEntryPrice(parseFloat(e.target.value) || 0);
            }}
            className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 font-mono text-xs focus:outline-none focus:border-gold"
          />
        </div>

        <div className="flex flex-col gap-1">
          <label className="text-[10px] text-slate-400">Stop Loss ($)</label>
          <input
            type="number"
            step="0.01"
            value={slPrice}
            onChange={(e) => {
              userEditedPriceRef.current = true;
              setSlPrice(parseFloat(e.target.value) || 0);
            }}
            className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 font-mono text-xs focus:outline-none focus:border-gold"
          />
        </div>

        <div className="flex flex-col gap-1">
          <label className="text-[10px] text-slate-400">Equity ($)</label>
          <input
            type="number"
            step="1000"
            value={equity}
            onChange={(e) => setEquity(parseFloat(e.target.value) || 0)}
            className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 font-mono text-xs focus:outline-none focus:border-gold"
          />
        </div>

        <div className="flex flex-col gap-1">
          <label className="text-[10px] text-slate-400">Risk Fraction (max 0.01)</label>
          <input
            type="number"
            step="0.001"
            min="0.001"
            max="0.01"
            value={riskPct}
            onChange={(e) => setRiskPct(parseFloat(e.target.value) || 0)}
            className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 font-mono text-xs focus:outline-none focus:border-gold"
          />
        </div>
      </div>

      {/* Action Button */}
      <button
        onClick={handleCalculatePreview}
        disabled={isCalculating}
        className="w-full bg-surfaceHover hover:bg-slate-700/60 border border-surfaceBorder text-gold font-semibold py-1.5 rounded transition-colors flex items-center justify-center gap-1.5 disabled:opacity-50 text-[11px]"
      >
        <Shield className="w-3.5 h-3.5" />
        {isCalculating ? "Calculating via Backend Sizing Engine..." : "Preview Sizing & Risk Headroom"}
      </button>

      {/* Error state */}
      {calcError && (
        <div className="bg-red-950/40 border border-red-900/60 rounded p-2 text-red-300 text-[10px] flex items-center gap-1.5">
          <AlertCircle className="w-3.5 h-3.5 text-red-400 shrink-0" />
          <span>{calcError}</span>
        </div>
      )}

      {/* Results Display */}
      {previewResult && (
        <div className="bg-background border border-surfaceBorder rounded p-2.5 flex flex-col gap-2 font-mono text-[11px]">
          <div className="flex items-center justify-between border-b border-surfaceBorder pb-1 text-[10px]">
            <span className="text-slate-400 uppercase font-semibold">Backend Calculation Result</span>
            {previewResult.is_valid ? (
              <span className="text-tradeGreen flex items-center gap-1 font-bold">
                <CheckCircle2 className="w-3 h-3" /> VALID SIZING
              </span>
            ) : (
              <span className="text-tradeRed flex items-center gap-1 font-bold">
                <AlertCircle className="w-3 h-3" /> REJECTED
              </span>
            )}
          </div>

          {previewResult.is_valid ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 tabular-nums">
              <div className="bg-surface p-1.5 rounded border border-surfaceBorder">
                <span className="text-[9px] text-slate-500 block">PROPOSED VOLUME</span>
                <span className="text-sm font-bold text-gold">
                  {previewResult.rounded_lots.toFixed(2)} lots
                </span>
                <span className="text-[9px] text-slate-500 block">
                  ({previewResult.position_ounces.toFixed(0)} oz)
                </span>
              </div>

              <div className="bg-surface p-1.5 rounded border border-surfaceBorder">
                <span className="text-[9px] text-slate-500 block">EST. LOSS AT SL</span>
                <span className="text-sm font-bold text-tradeRed">
                  {formatUSD(previewResult.estimated_monetary_loss_at_sl)}
                </span>
                <span className="text-[9px] text-slate-500 block">
                  Budget: {formatUSD(previewResult.risk_budget_usd)}
                </span>
              </div>

              <div className="bg-surface p-1.5 rounded border border-surfaceBorder">
                <span className="text-[9px] text-slate-500 block">REQUIRED MARGIN</span>
                <span className="text-sm font-bold text-slate-200">
                  {formatUSD(previewResult.required_margin_usd)}
                </span>
                <span className="text-[9px] text-slate-500 block">5% initial margin</span>
              </div>

              <div className="bg-surface p-1.5 rounded border border-surfaceBorder">
                <span className="text-[9px] text-slate-500 block">PORTFOLIO HEAT</span>
                <span className="text-sm font-bold text-slate-200">
                  {(previewResult.portfolio_heat_fraction * 100).toFixed(2)}%
                </span>
                <span className="text-[9px] text-slate-500 block">Max 4.00%</span>
              </div>
            </div>
          ) : (
            <div className="text-tradeRed text-[10px] p-1.5 bg-red-950/20 rounded border border-red-900/30">
              <strong>REJECTION REASON:</strong> {previewResult.rejection_reason}
            </div>
          )}

          <div className="flex items-center justify-between text-[9px] text-slate-500 border-t border-surfaceBorder pt-1">
            <span>Spec Fingerprint: {previewResult.instrument_fingerprint}</span>
            <span>Zero reservations allocated by preview</span>
          </div>
        </div>
      )}
    </div>
  );
}
