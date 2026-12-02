"use client";

import React, { useMemo, useState } from "react";
import { QuoteData, ForwardFeedHealth, CandleData } from "@/lib/types";
import { formatPrice } from "@/lib/chart-utils";
import {
  TrendingUp,
  TrendingDown,
  Layers,
  Info,
  ChevronRight,
  ChevronLeft,
  Search,
  Lock,
} from "lucide-react";

interface MarketInfoSidebarProps {
  isOpen: boolean;
  onToggle: () => void;
  activeSymbol: string;
  onSelectSymbol: (symbol: string) => void;
  quote?: QuoteData;
  feedHealth?: ForwardFeedHealth;
  candles?: CandleData[];
  isMobileOverlay?: boolean;
  width?: number;
  onResizeStart?: (e: React.PointerEvent) => void;
}

interface WatchlistInstrument {
  symbol: string;
  name: string;
  subscribed: boolean;
}

const WATCHLIST_INSTRUMENTS: WatchlistInstrument[] = [
  { symbol: "XAUUSD", name: "Spot Gold / USD", subscribed: true },
  { symbol: "EURUSD", name: "Euro / US Dollar", subscribed: false },
  { symbol: "GBPUSD", name: "British Pound / USD", subscribed: false },
  { symbol: "USDJPY", name: "USD / Japanese Yen", subscribed: false },
  { symbol: "BTCUSD", name: "Bitcoin / USD", subscribed: false },
];

export function MarketInfoSidebar({
  isOpen,
  onToggle,
  activeSymbol,
  onSelectSymbol,
  quote,
  feedHealth,
  candles = [],
  isMobileOverlay = false,
  width = 300,
  onResizeStart,
}: MarketInfoSidebarProps) {
  const [activeTab, setActiveTab] = useState<"watchlist" | "specs" | "diagnostics">("watchlist");
  const [searchFilter, setSearchFilter] = useState<string>("");

  const isFeedOffline = feedHealth?.state === "DISCONNECTED";
  const hasLiveQuote = Boolean(!isFeedOffline && quote && quote.bid > 0 && quote.ask > 0);

  // Derive genuine observed session statistics directly from loaded candles (never hardcoded)
  const observedStats = useMemo(() => {
    if (!candles || candles.length === 0) {
      return { high: null, low: null, change: null, changePct: null };
    }
    let high = -Infinity;
    let low = Infinity;
    for (const c of candles) {
      if (c.high > high) high = c.high;
      if (c.low < low) low = c.low;
    }
    const firstOpen = candles[0].open;
    const latestClose = candles[candles.length - 1].close;
    const change = latestClose - firstOpen;
    const changePct = firstOpen > 0 ? (change / firstOpen) * 100 : 0;
    return {
      high: Number.isFinite(high) ? high : null,
      low: Number.isFinite(low) ? low : null,
      change,
      changePct,
    };
  }, [candles]);

  const filteredWatchlist = WATCHLIST_INSTRUMENTS.filter(
    (item) =>
      item.symbol.toLowerCase().includes(searchFilter.toLowerCase()) ||
      item.name.toLowerCase().includes(searchFilter.toLowerCase())
  );

  if (!isOpen) {
    if (isMobileOverlay) return null;
    return (
      <aside className="hidden lg:flex w-10 border-l border-surfaceBorder bg-terminal-subtle/95 flex-col items-center py-3 select-none z-20 shrink-0">
        <button
          onClick={onToggle}
          className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors"
          title="Expand Market Sidebar"
          aria-label="Expand Market Sidebar"
        >
          <ChevronLeft className="w-4 h-4" />
        </button>
        <div className="mt-10 text-[10px] text-slate-500 font-mono tracking-widest rotate-90 origin-center whitespace-nowrap">
          MARKET · FEED
        </div>
      </aside>
    );
  }

  return (
    <aside
      style={!isMobileOverlay ? { width: `${width}px` } : undefined}
      className={`${
        isMobileOverlay
          ? "fixed inset-y-0 right-0 z-50 w-80 max-w-[85vw] shadow-2xl"
          : "shrink-0 relative"
      } border-l border-surfaceBorder bg-terminal-subtle/95 backdrop-blur-md flex flex-col select-none z-20`}
    >
      {/* Left-Edge Drag Resize Handle (Desktop only) */}
      {!isMobileOverlay && onResizeStart && (
        <div
          onPointerDown={onResizeStart}
          className="absolute inset-y-0 -left-1 w-2 cursor-col-resize hover:bg-cyanAccent/40 active:bg-cyanAccent/60 transition-colors z-30"
          title="Drag to resize sidebar"
          aria-label="Resize right sidebar"
          data-testid="right-sidebar-resizer"
        />
      )}
      {/* Sidebar Header */}
      <div className="flex items-center justify-between px-3 py-2 border-b border-surfaceBorder h-10 shrink-0">
        <div className="flex items-center gap-1.5 font-mono text-[11px] font-bold tracking-wider text-slate-200 uppercase">
          <Layers className="w-3.5 h-3.5 text-cyanAccent" />
          <span>Market Overview</span>
        </div>
        <button
          onClick={onToggle}
          className="p-1 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors"
          title="Collapse Market Sidebar"
          aria-label="Collapse Market Sidebar"
        >
          <ChevronRight className="w-4 h-4" />
        </button>
      </div>

      {/* Tabs Switcher */}
      <div className="flex items-center border-b border-surfaceBorder bg-background/60 p-1 text-[11px] font-mono shrink-0">
        <button
          onClick={() => setActiveTab("watchlist")}
          className={`flex-1 py-1 text-center rounded transition-colors ${
            activeTab === "watchlist"
              ? "bg-surfaceHover text-cyanAccent font-semibold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Watchlist
        </button>
        <button
          onClick={() => setActiveTab("specs")}
          className={`flex-1 py-1 text-center rounded transition-colors ${
            activeTab === "specs"
              ? "bg-surfaceHover text-gold font-semibold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Contract
        </button>
        <button
          onClick={() => setActiveTab("diagnostics")}
          className={`flex-1 py-1 text-center rounded transition-colors ${
            activeTab === "diagnostics"
              ? "bg-surfaceHover text-emerald-400 font-semibold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Feed Health
        </button>
      </div>

      {/* Tab 1: Watchlist (Genuine XAUUSD live quote only; secondary instruments explicitly marked UNSUBSCRIBED with no fake prices) */}
      {activeTab === "watchlist" && (
        <div className="flex-1 flex flex-col overflow-hidden">
          <div className="p-2 border-b border-surfaceBorder shrink-0">
            <div className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-background/80 border border-surfaceBorder text-xs">
              <Search className="w-3.5 h-3.5 text-slate-500" />
              <input
                type="text"
                placeholder="Filter instruments..."
                value={searchFilter}
                onChange={(e) => setSearchFilter(e.target.value)}
                className="bg-transparent border-none text-slate-200 focus:outline-none w-full text-[11px]"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-surfaceBorder/70">
            {filteredWatchlist.map((item) => {
              const isSelected = item.symbol === activeSymbol;
              const isPrimary = item.symbol === "XAUUSD";

              return (
                <div
                  key={item.symbol}
                  onClick={() => {
                    if (item.subscribed) onSelectSymbol(item.symbol);
                  }}
                  className={`px-3 py-2.5 flex items-center justify-between transition-colors ${
                    isSelected
                      ? "bg-cyanAccent/10 border-l-2 border-cyanAccent"
                      : item.subscribed
                      ? "hover:bg-surfaceHover cursor-pointer"
                      : "opacity-65 cursor-default"
                  }`}
                  title={
                    item.subscribed
                      ? "Active Exness read-only market feed"
                      : "Not subscribed on Exness read-only feed (XAUUSD primary scope only)"
                  }
                >
                  <div className="flex flex-col min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="font-bold text-xs font-mono text-slate-100">
                        {item.symbol}
                      </span>
                      {isPrimary && hasLiveQuote && (
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                      )}
                      {!item.subscribed && (
                        <span className="text-[9px] px-1 py-0.5 rounded bg-slate-800/80 text-slate-400 border border-slate-700/60 font-mono">
                          UNSUBSCRIBED
                        </span>
                      )}
                    </div>
                    <span className="text-[10px] text-slate-400 truncate max-w-[135px]">
                      {item.name}
                    </span>
                  </div>

                  <div className="flex flex-col items-end tabular-nums font-mono shrink-0">
                    {isPrimary ? (
                      <>
                        <span className="text-xs font-bold text-slate-100">
                          {hasLiveQuote && quote ? formatPrice(quote.bid, 3) : "—"}
                        </span>
                        {observedStats.changePct !== null ? (
                          <span
                            className={`text-[10px] flex items-center gap-0.5 ${
                              observedStats.changePct >= 0 ? "text-tradeGreen" : "text-tradeRed"
                            }`}
                          >
                            {observedStats.changePct >= 0 ? (
                              <TrendingUp className="w-2.5 h-2.5" />
                            ) : (
                              <TrendingDown className="w-2.5 h-2.5" />
                            )}
                            {observedStats.changePct >= 0 ? "+" : ""}
                            {observedStats.changePct.toFixed(2)}%
                          </span>
                        ) : (
                          <span className="text-[10px] text-slate-500">
                            {isFeedOffline ? "OFFLINE" : "AWAITING"}
                          </span>
                        )}
                      </>
                    ) : (
                      <>
                        <span className="text-xs text-slate-500">—</span>
                        <span className="text-[9px] text-slate-500 flex items-center gap-0.5">
                          <Lock className="w-2.5 h-2.5" />
                          NO FEED
                        </span>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="p-2.5 border-t border-surfaceBorder bg-background/50 text-[10px] text-slate-400 leading-relaxed">
            Genuine market feed is strictly scoped to <strong className="text-gold font-mono">XAUUSD</strong>. Unsubscribed symbols never display synthetic quotes.
          </div>
        </div>
      )}

      {/* Tab 2: XAUUSD Contract Specifications & Real Observed Session Range */}
      {activeTab === "specs" && (
        <div className="flex-1 p-3 overflow-y-auto space-y-3 text-xs font-mono">
          <div className="p-2.5 rounded-lg bg-background/60 border border-surfaceBorder space-y-2">
            <div className="flex items-center justify-between text-slate-200 font-bold border-b border-surfaceBorder pb-1.5">
              <span>XAUUSD (Spot Gold)</span>
              <span className="text-gold font-normal text-[10px]">Exness Standard</span>
            </div>
            <div className="space-y-1.5 text-[11px] text-slate-400">
              <div className="flex justify-between">
                <span>Contract Size:</span>
                <span className="text-slate-200 font-semibold">100 Troy Oz</span>
              </div>
              <div className="flex justify-between">
                <span>Price Precision:</span>
                <span className="text-slate-200">3 Decimals ($0.001)</span>
              </div>
              <div className="flex justify-between">
                <span>Min Lot Size:</span>
                <span className="text-slate-200">0.01 Lots (1 Oz)</span>
              </div>
              <div className="flex justify-between">
                <span>Exness Demo Spec Comm:</span>
                <span className="text-slate-200">$0.00 / lot</span>
              </div>
              <div className="flex justify-between">
                <span>Paper Sim Assumption:</span>
                <span className="text-amber-300 font-semibold">$5.00 / lot</span>
              </div>
              <div className="flex justify-between">
                <span>Execution Mode:</span>
                <span className="text-amber-400 font-semibold">PAPER ONLY</span>
              </div>
            </div>
          </div>

          <div className="p-2.5 rounded-lg bg-background/60 border border-surfaceBorder space-y-2">
            <span className="font-bold text-slate-300 block border-b border-surfaceBorder pb-1 text-[11px]">
              Observed Chart Window Stats
            </span>
            <div className="space-y-1.5 text-[11px] text-slate-400 tabular-nums">
              <div className="flex justify-between">
                <span>Window High:</span>
                <span className="text-tradeGreen font-bold">
                  {observedStats.high !== null ? `$${formatPrice(observedStats.high, 3)}` : "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Window Low:</span>
                <span className="text-tradeRed font-bold">
                  {observedStats.low !== null ? `$${formatPrice(observedStats.low, 3)}` : "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Live Spread:</span>
                <span className="text-slate-200">
                  {hasLiveQuote && quote ? `$${formatPrice(quote.spread, 3)}` : "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Loaded Bars:</span>
                <span className="text-slate-200">{candles.length}</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Tab 3: Forward Market Feed Diagnostics */}
      {activeTab === "diagnostics" && (
        <div className="flex-1 p-3 overflow-y-auto space-y-3 text-xs font-mono">
          <div className="p-2.5 rounded-lg bg-background/60 border border-surfaceBorder space-y-2">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-1.5">
              <span className="font-bold text-slate-200">Connector Health</span>
              <span
                className={`px-1.5 py-0.5 rounded text-[9px] font-bold ${
                  feedHealth?.state === "HEALTHY"
                    ? "bg-emerald-950/50 text-emerald-300 border border-emerald-800/50"
                    : feedHealth?.state === "STALE"
                    ? "bg-orange-950/50 text-orange-300 border border-orange-800/50"
                    : "bg-red-950/50 text-red-300 border border-red-800/50"
                }`}
              >
                {feedHealth?.state || "AWAITING"}
              </span>
            </div>

            <div className="space-y-1.5 text-[11px] text-slate-400 tabular-nums">
              <div className="flex justify-between">
                <span>Source ID:</span>
                <span className="text-slate-200 truncate max-w-[130px]">
                  {feedHealth?.source_id || "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Provenance:</span>
                <span className="text-slate-200">{feedHealth?.provenance || "—"}</span>
              </div>
              <div className="flex justify-between">
                <span>Receipt Latency:</span>
                <span className="text-cyanAccent font-bold">
                  {feedHealth ? `${Math.round(feedHealth.receipt_latency_ms)}ms` : "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Clock Skew:</span>
                <span className="text-slate-200">
                  {feedHealth ? `${feedHealth.clock_skew_ms.toFixed(1)}ms` : "—"}
                </span>
              </div>
              <div className="flex justify-between">
                <span>Sequence #:</span>
                <span className="text-slate-200">{feedHealth?.current_sequence ?? "—"}</span>
              </div>
              <div className="flex justify-between">
                <span>Sequence Gaps:</span>
                <span className="text-slate-200">{feedHealth?.sequence_gaps ?? "—"}</span>
              </div>
              <div className="flex justify-between">
                <span>Quote Age:</span>
                <span className="text-slate-200">
                  {feedHealth ? `${feedHealth.data_age_seconds.toFixed(1)}s` : "—"}
                </span>
              </div>
            </div>
          </div>

          <div className="p-2.5 rounded-lg bg-surface/40 border border-surfaceBorder text-[10px] text-slate-400 space-y-1 font-sans">
            <div className="flex items-center gap-1 text-gold font-semibold">
              <Info className="w-3 h-3" />
              <span>Institutional Isolation</span>
            </div>
            <p className="leading-relaxed">
              Read-only Exness feed is strictly isolated from protected Phase 4 datasets and holds zero order-execution capability.
            </p>
          </div>
        </div>
      )}

      {/* Footer */}
      <div className="px-3 py-1.5 border-t border-surfaceBorder bg-background/50 text-[10px] text-slate-500 font-mono flex items-center justify-between shrink-0">
        <span>EXNESS READ-ONLY</span>
        <span className={hasLiveQuote ? "text-emerald-400" : "text-slate-500"}>
          {hasLiveQuote ? "LIVE STREAM" : "STANDBY"}
        </span>
      </div>
    </aside>
  );
}
