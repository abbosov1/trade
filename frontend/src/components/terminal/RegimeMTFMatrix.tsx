"use client";

import React from "react";
import { RegimeMTFData } from "@/lib/types";
import {
  Compass,
  CheckCircle,
  MinusCircle,
  XCircle,
  AlertOctagon,
  Clock,
  ShieldAlert,
} from "lucide-react";

interface RegimeMTFMatrixProps {
  data?: RegimeMTFData;
  isLoading?: boolean;
}

export function RegimeMTFMatrix({ data, isLoading }: RegimeMTFMatrixProps) {
  if (isLoading) {
    return (
      <div className="bg-surface border border-surfaceBorder rounded-lg p-4 animate-pulse text-xs">
        <div className="h-4 bg-slate-800 rounded w-1/3 mb-3" />
        <div className="h-16 bg-slate-800 rounded w-full" />
      </div>
    );
  }

  const trend = data?.trend_state || "NEUTRAL";
  const volatility = data?.volatility_state || "NORMAL";
  const isTradeable = data?.is_tradeable ?? true;
  const quality = data?.market_quality || ["ACCEPTABLE"];

  const timeframes = data?.timeframes || {
    M5: { trend: "NEUTRAL", bars_available: 200, status: "CONFIRMED" },
    M15: { trend: "NEUTRAL", bars_available: 200, status: "CONFIRMED" },
    H1: { trend: "NEUTRAL", bars_available: 200, status: "CONFIRMED" },
    H4: { trend: "NEUTRAL", bars_available: 200, status: "CONFIRMED" },
  };

  return (
    <div className="bg-surface border border-surfaceBorder rounded-lg p-3.5 flex flex-col gap-3 text-xs">
      {/* Title */}
      <div className="flex items-center justify-between pb-2 border-b border-surfaceBorder">
        <div className="flex items-center gap-2">
          <Compass className="w-4 h-4 text-gold" />
          <h2 className="font-semibold text-slate-200 uppercase tracking-wide text-[11px]">
            3D Regime & MTF Confirmation
          </h2>
        </div>
        <span
          className={`px-2 py-0.5 rounded text-[10px] font-semibold ${
            isTradeable
              ? "bg-emerald-950/40 text-tradeGreen border border-emerald-800/40"
              : "bg-red-950/40 text-tradeRed border border-red-800/40"
          }`}
        >
          {isTradeable ? "TRADEABLE" : "NON-TRADEABLE"}
        </span>
      </div>

      {/* 3D Regime Dimensions Grid */}
      <div className="grid grid-cols-3 gap-2 text-center">
        {/* Trend Dimension */}
        <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col">
          <span className="text-slate-500 text-[9px] uppercase">Trend State</span>
          <span
            className={`text-xs font-bold mt-1 ${
              trend === "BULLISH"
                ? "text-tradeGreen"
                : trend === "BEARISH"
                ? "text-tradeRed"
                : "text-slate-300"
            }`}
          >
            {trend}
          </span>
        </div>

        {/* Volatility Dimension */}
        <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col">
          <span className="text-slate-500 text-[9px] uppercase">Volatility</span>
          <span
            className={`text-xs font-bold mt-1 ${
              volatility === "LOW" || volatility === "NORMAL"
                ? "text-tradeGreen"
                : volatility === "EXPANDING"
                ? "text-amber-400"
                : "text-tradeRed"
            }`}
          >
            {volatility}
          </span>
        </div>

        {/* Market Quality Dimension */}
        <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col">
          <span className="text-slate-500 text-[9px] uppercase">Market Quality</span>
          <div className="flex flex-wrap items-center justify-center gap-1 mt-1">
            {quality.map((q, idx) => (
              <span
                key={idx}
                className={`text-[9px] font-medium px-1 rounded ${
                  q === "ACCEPTABLE"
                    ? "bg-emerald-950 text-emerald-400"
                    : "bg-red-950 text-red-400"
                }`}
              >
                {q}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* Multi-Timeframe Matrix (M5, M15, H1, H4) */}
      <div className="bg-background border border-surfaceBorder rounded p-2 flex flex-col gap-2">
        <div className="flex items-center justify-between text-[10px] text-slate-400">
          <span className="font-semibold uppercase text-slate-400">Multi-Timeframe Alignment</span>
          <span className="text-slate-500 font-mono">Strict Point-in-Time</span>
        </div>

        <div className="grid grid-cols-4 gap-1.5 text-center">
          {(["M5", "M15", "H1", "H4"] as const).map((tf) => {
            const tfData = timeframes[tf];
            const tfTrend = tfData?.trend || "NEUTRAL";
            const tfStatus = tfData?.status || "CONFIRMED";

            let icon = <MinusCircle className="w-3 h-3 text-slate-400" />;
            if (tfStatus === "CONFIRMED") {
              if (tfTrend === "BULLISH") icon = <CheckCircle className="w-3 h-3 text-tradeGreen" />;
              else if (tfTrend === "BEARISH") icon = <CheckCircle className="w-3 h-3 text-tradeRed" />;
            } else if (tfStatus === "CONFLICTING") {
              icon = <XCircle className="w-3 h-3 text-tradeRed" />;
            } else if (tfStatus === "STALE" || tfStatus === "MISSING") {
              icon = <Clock className="w-3 h-3 text-amber-400" />;
            }

            return (
              <div
                key={tf}
                className="bg-surface border border-surfaceBorder rounded p-1.5 flex flex-col items-center gap-1"
              >
                <span className="text-slate-400 font-bold text-[10px]">{tf}</span>
                {icon}
                <span
                  className={`text-[9px] font-mono font-medium ${
                    tfTrend === "BULLISH"
                      ? "text-tradeGreen"
                      : tfTrend === "BEARISH"
                      ? "text-tradeRed"
                      : "text-slate-400"
                  }`}
                >
                  {tfTrend}
                </span>
                <span className="text-[8px] text-slate-500 uppercase">{tfStatus}</span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Rejection / Note footer */}
      {data?.rejection_reasons && data.rejection_reasons.length > 0 && (
        <div className="text-[10px] text-amber-300 font-mono flex items-center gap-1 bg-amber-950/20 p-1.5 rounded border border-amber-900/30">
          <AlertOctagon className="w-3 h-3 text-amber-400 shrink-0" />
          <span>{data.rejection_reasons[0]}</span>
        </div>
      )}
    </div>
  );
}
