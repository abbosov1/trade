"use client";

import React from "react";
import Link from "next/link";
import { QuoteData, Timeframe, WebSocketStatus, ForwardFeedHealth, DataProvenance } from "@/lib/types";
import { formatPrice } from "@/lib/chart-utils";
import { useTimezone } from "@/context/TimezoneContext";
import { SUPPORTED_TIMEZONES, TimezoneId, formatInTimezone } from "@/lib/timezone";
import { Activity, ShieldAlert, Clock, Layers, Radio, Sliders, Zap, Globe } from "lucide-react";

interface TerminalHeaderProps {
  symbol: string;
  timeframe: Timeframe;
  onTimeframeChange: (tf: Timeframe) => void;
  quote?: QuoteData;
  isLoadingQuote?: boolean;
  wsStatus?: WebSocketStatus;
  isAdminView?: boolean;
  feedHealth?: ForwardFeedHealth;
  provenance?: DataProvenance;
}

const TIMEFRAMES: Timeframe[] = ["M1", "M5", "M15", "H1", "H4"];

export function TerminalHeader({
  symbol,
  timeframe,
  onTimeframeChange,
  quote,
  isLoadingQuote,
  wsStatus,
  isAdminView = false,
  feedHealth,
  provenance,
}: TerminalHeaderProps) {
  const { timezone, setTimezone } = useTimezone();
  return (
    <header className="border-b border-surfaceBorder bg-surface px-4 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs">
      {/* Left: Instrument & Timeframe selector */}
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-gold animate-pulse" />
          <span className="font-bold text-sm tracking-wide text-gold">
            {symbol}
          </span>
          <span className="text-[11px] text-slate-400 border border-slate-700/60 rounded px-1.5 py-0.5 bg-background">
            Spot Gold / USD
          </span>
        </div>

        {/* Timeframe selector pills */}
        <div className="flex items-center rounded border border-surfaceBorder bg-background p-0.5">
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf}
              onClick={() => onTimeframeChange(tf)}
              className={`px-2 py-0.5 rounded text-[11px] font-medium transition-colors ${
                timeframe === tf
                  ? "bg-gold text-black font-semibold"
                  : "text-slate-400 hover:text-slate-200 hover:bg-surfaceHover"
              }`}
            >
              {tf}
            </button>
          ))}
        </div>
      </div>

      {/* Center: Live Quote & Bid/Ask */}
      <div className="flex items-center gap-4 tabular-nums">
        {feedHealth?.state === "DISCONNECTED" ? (
          <div className="flex items-center gap-1.5 text-slate-400">
            <Activity className="w-3 h-3 text-slate-500" />
            <span className="text-[11px] font-medium text-slate-400">Live Bid/Ask Unavailable</span>
            <span className="px-1.5 py-0.5 rounded bg-red-950/40 text-red-400 text-[9px] font-semibold border border-red-800/40">
              FEED OFFLINE
            </span>
          </div>
        ) : quote ? (
          <>
            <div className="flex items-center gap-1.5">
              <span className="text-slate-500 text-[10px]">
                {provenance === "LOCAL_SIMULATION" ? "SIM BID" : provenance === "DISPLAY_ONLY" ? "DEMO BID" : "BID"}
              </span>
              <span className="font-semibold text-tradeRed">
                {formatPrice(quote.bid)}
              </span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-slate-500 text-[10px]">
                {provenance === "LOCAL_SIMULATION" ? "SIM ASK" : provenance === "DISPLAY_ONLY" ? "DEMO ASK" : "ASK"}
              </span>
              <span className="font-semibold text-tradeGreen">
                {formatPrice(quote.ask)}
              </span>
            </div>
            <div className="flex items-center gap-1 bg-background px-2 py-0.5 rounded border border-surfaceBorder">
              <span className="text-slate-500 text-[10px]">SPREAD</span>
              <span className="font-medium text-slate-300">
                ${formatPrice(quote.spread, 2)}
              </span>
            </div>
            <div className="hidden md:flex items-center gap-1 text-slate-400 text-[11px]">
              <Clock className="w-3 h-3 text-slate-500" />
              <span>{quote.session}</span>
            </div>
            {quote.timestamp && (
              <div
                className="hidden lg:flex items-center gap-1 text-slate-400 text-[10px] font-mono border-l border-surfaceBorder pl-2"
                title="Quote timestamp in selected timezone"
              >
                <Clock className="w-3 h-3 text-gold" />
                <span>
                  {formatInTimezone(quote.timestamp, timezone, {
                    includeDate: false,
                    includeSeconds: true,
                    includeTz: true,
                  })}
                </span>
              </div>
            )}
          </>
        ) : (
          <div className="flex items-center gap-1.5 text-slate-500">
            <Activity className="w-3 h-3 animate-spin" />
            <span>{isLoadingQuote ? "Fetching market quote..." : "Quote unavailable"}</span>
          </div>
        )}
      </div>

      {/* Right: Environment, WS, Admin Links & Safety Badges */}
      <div className="flex items-center gap-2">
        {/* Timezone Selector */}
        <div
          className="flex items-center gap-1.5 bg-background border border-surfaceBorder rounded px-2 py-0.5 text-[10px]"
          title="Select display timezone (internal canonical standard remains UTC)"
        >
          <Globe className="w-3 h-3 text-gold shrink-0" />
          <select
            value={timezone}
            onChange={(e) => setTimezone(e.target.value as TimezoneId)}
            className="bg-transparent text-slate-200 text-[10px] font-medium focus:outline-none cursor-pointer pr-1"
            aria-label="Display Timezone Selector"
            data-testid="timezone-selector"
          >
            {SUPPORTED_TIMEZONES.map((tz) => (
              <option
                key={tz.id}
                value={tz.id}
                className="bg-slate-900 text-slate-200"
              >
                {tz.label}
              </option>
            ))}
          </select>
        </div>
        {wsStatus && (
          <div
            className={`flex items-center gap-1 px-2 py-0.5 rounded border text-[10px] font-mono ${
              wsStatus === "CONNECTED"
                ? "bg-emerald-950/40 border-emerald-800/50 text-emerald-300"
                : wsStatus === "CONNECTING"
                ? "bg-cyan-950/40 border-cyan-800/50 text-cyan-300"
                : wsStatus === "STALE"
                ? "bg-amber-950/40 border-amber-800/50 text-amber-300"
                : "bg-slate-800/40 border-slate-700/50 text-slate-400"
            }`}
          >
            <Radio className={`w-3 h-3 ${wsStatus === "CONNECTED" ? "animate-pulse" : ""}`} />
            <span>WS: {wsStatus}</span>
          </div>
        )}

        <Link
          href={isAdminView ? "/" : "/admin"}
          className={`flex items-center gap-1 px-2 py-0.5 rounded border text-[10px] font-semibold transition-colors ${
            isAdminView
              ? "bg-gold text-black border-gold hover:bg-goldHover"
              : "bg-surfaceHover border-surfaceBorder text-slate-300 hover:text-white"
          }`}
        >
          <Sliders className="w-3 h-3" />
          <span>{isAdminView ? "Terminal View" : "Admin Plane"}</span>
        </Link>

        {feedHealth && (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-slate-800/60 border border-slate-700/60 text-slate-300 text-[10px] font-mono">
            <Zap className="w-3 h-3 text-gold" />
            <span>{Math.round(feedHealth.receipt_latency_ms)}ms</span>
          </div>
        )}

        {feedHealth?.state === "DISCONNECTED" ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-red-950/40 border border-red-800/50 text-red-300 text-[10px] font-semibold">
            <ShieldAlert className="w-3 h-3" />
            <span>DISCONNECTED</span>
          </div>
        ) : feedHealth?.state === "STALE" ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-orange-950/40 border border-orange-800/50 text-orange-300 text-[10px] font-semibold">
            <ShieldAlert className="w-3 h-3" />
            <span>STALE FEED</span>
          </div>
        ) : provenance === "LIVE_SOURCE" ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-950/40 border border-emerald-800/50 text-emerald-300 text-[10px] font-semibold">
            <ShieldAlert className="w-3 h-3" />
            <span>LIVE SOURCE</span>
          </div>
        ) : provenance === "DISPLAY_ONLY" ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-slate-900/40 border border-slate-700/50 text-slate-400 text-[10px] font-semibold">
            <ShieldAlert className="w-3 h-3" />
            <span>DISPLAY ONLY</span>
          </div>
        ) : provenance === "HISTORICAL" ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-purple-950/40 border border-purple-800/50 text-purple-300 text-[10px] font-semibold">
            <ShieldAlert className="w-3 h-3" />
            <span>HISTORICAL</span>
          </div>
        ) : (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-amber-950/40 border border-amber-800/50 text-amber-300 text-[10px]">
            <ShieldAlert className="w-3 h-3" />
            <span>LOCAL SIMULATION ONLY</span>
          </div>
        )}
      </div>
    </header>
  );
}
