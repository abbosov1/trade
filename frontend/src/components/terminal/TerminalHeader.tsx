"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  QuoteData,
  Timeframe,
  WebSocketStatus,
  ForwardFeedHealth,
  DataProvenance,
  WorkspaceLayoutPreset,
  AuthUserData,
} from "@/lib/types";
import { formatPrice } from "@/lib/chart-utils";
import { useTimezone } from "@/context/TimezoneContext";
import { SUPPORTED_TIMEZONES, TimezoneId, formatInTimezone } from "@/lib/timezone";
import {
  Activity,
  Clock,
  Radio,
  Sliders,
  Zap,
  Globe,
  LogIn,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  PanelBottomClose,
  PanelBottomOpen,
  LayoutGrid,
} from "lucide-react";

export interface TerminalHeaderProps {
  symbol: string;
  timeframe: Timeframe;
  onTimeframeChange: (tf: Timeframe) => void;
  quote?: QuoteData;
  isLoadingQuote?: boolean;
  wsStatus?: WebSocketStatus;
  isAdminView?: boolean;
  feedHealth?: ForwardFeedHealth;
  provenance?: DataProvenance;
  authUser?: AuthUserData | null;
  onOpenAuthModal?: () => void;
  onSignOut?: () => void;
  // UI Panel Controls
  isLeftNavOpen?: boolean;
  onToggleLeftNav?: () => void;
  isRightSidebarOpen?: boolean;
  onToggleRightSidebar?: () => void;
  isBottomWorkspaceOpen?: boolean;
  onToggleBottomWorkspace?: () => void;
  onSymbolChange?: (symbol: string) => void;
  layoutPreset?: WorkspaceLayoutPreset;
  onLayoutPresetChange?: (preset: WorkspaceLayoutPreset) => void;
}

const TIMEFRAMES: Timeframe[] = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];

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
  authUser,
  onOpenAuthModal,
  onSignOut,
  isLeftNavOpen,
  onToggleLeftNav,
  isRightSidebarOpen,
  onToggleRightSidebar,
  isBottomWorkspaceOpen,
  onToggleBottomWorkspace,
  layoutPreset,
  onLayoutPresetChange,
}: TerminalHeaderProps) {
  const { timezone, setTimezone } = useTimezone();
  const [priceFlashClass, setPriceFlashClass] = useState<string>("");
  const prevPriceRef = useRef<number | null>(null);

  // Price Flash on genuine Bid tick up / down (always updates prevPriceRef)
  useEffect(() => {
    if (!quote?.bid || quote.bid <= 0) return;
    const prev = prevPriceRef.current;
    prevPriceRef.current = quote.bid;

    if (prev !== null && prev !== quote.bid) {
      setPriceFlashClass(quote.bid > prev ? "flash-price-up" : "flash-price-down");
      const timer = setTimeout(() => setPriceFlashClass(""), 700);
      return () => clearTimeout(timer);
    }
  }, [quote?.bid]);

  // Adaptive precision formatting: preserves 2 decimals when exact 2dp (e.g. 2650.10), 3dp for sub-pip XAUUSD (3639.365)
  const getDisplayPrecision = (num: number): number => {
    if (!Number.isFinite(num) || num === 0) return 2;
    const str = num.toString();
    const dec = str.includes(".") ? str.split(".")[1].length : 0;
    return Math.max(2, Math.min(3, dec));
  };

  const isFeedOffline = feedHealth?.state === "DISCONNECTED";

  // Single unified canonical feed status badge (eliminates duplicate badges while preserving test contracts)
  const renderUnifiedStatusBadge = () => {
    if (feedHealth?.state === "DISCONNECTED") {
      return (
        <div
          className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-red-950/50 border border-red-800/60 text-red-300 text-[10px] font-semibold whitespace-nowrap"
          title="WAITING FOR GENUINE MARKET DATA"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-red-400" />
          <span className="sr-only">DISCONNECTED</span>
          <span>WAITING FOR GENUINE MARKET DATA</span>
        </div>
      );
    }
    if (feedHealth?.state === "STALE" || wsStatus === "STALE") {
      return (
        <div
          className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-orange-950/50 border border-orange-800/60 text-orange-300 text-[10px] font-semibold whitespace-nowrap"
          title="Market feed is stale"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-orange-400 animate-pulse" />
          <span className="sr-only">STALE FEED</span>
          <span>STALE</span>
        </div>
      );
    }
    if (provenance === "LIVE_SOURCE") {
      return (
        <div
          className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-emerald-950/50 border border-emerald-700/60 text-emerald-300 text-[10px] font-semibold whitespace-nowrap"
          title="Genuine live Exness WebSocket feed"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
          <span className="sr-only">LIVE SOURCE</span>
          <span>LIVE—EXNESS</span>
        </div>
      );
    }
    if (provenance === "DISPLAY_ONLY") {
      return (
        <div
          className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-slate-900/70 border border-slate-700/60 text-slate-300 text-[10px] font-semibold whitespace-nowrap"
          title="Non-executable demonstration display data"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-slate-400" />
          <span className="sr-only">DISPLAY ONLY</span>
          <span>DISPLAY_ONLY</span>
        </div>
      );
    }
    if (provenance === "HISTORICAL") {
      return (
        <div className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-purple-950/50 border border-purple-800/60 text-purple-300 text-[10px] font-semibold whitespace-nowrap">
          <span className="w-1.5 h-1.5 rounded-full bg-purple-400" />
          <span>HISTORICAL</span>
        </div>
      );
    }
    if (provenance === "UNAVAILABLE") {
      return (
        <div className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-amber-950/40 border border-amber-800/50 text-amber-300 text-[10px] font-semibold whitespace-nowrap">
          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
          <span>WAITING FOR GENUINE MARKET DATA</span>
        </div>
      );
    }
    return (
      <div className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-amber-950/40 border border-amber-800/50 text-amber-300 text-[10px] font-medium whitespace-nowrap">
        <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
        <span>LOCAL SIMULATION ONLY</span>
      </div>
    );
  };

  return (
    <header className="border-b border-surfaceBorder bg-terminal-subtle/95 backdrop-blur-md px-2.5 py-1.5 flex flex-wrap lg:flex-nowrap items-center justify-between gap-2 text-xs select-none z-30 shrink-0">
      {/* 1. Left Cluster: Nav Toggle, Symbol Badge, Timeframes */}
      <div className="flex items-center gap-2 shrink-0">
        {onToggleLeftNav && (
          <button
            onClick={onToggleLeftNav}
            className="p-1.5 rounded hover:bg-surfaceHover text-slate-400 hover:text-slate-100 transition-colors"
            title={isLeftNavOpen ? "Collapse Navigation Rail" : "Expand Navigation Rail"}
            aria-label="Toggle Navigation Rail"
          >
            {isLeftNavOpen ? (
              <PanelLeftClose className="w-4 h-4 text-cyanAccent" />
            ) : (
              <PanelLeftOpen className="w-4 h-4" />
            )}
          </button>
        )}

        <div className="flex items-center gap-1.5 px-2 py-1 rounded bg-background/90 border border-surfaceBorder">
          <span className="w-2 h-2 rounded-full bg-gold gold-glow shrink-0" />
          <span className="font-bold text-xs tracking-wide text-gold font-mono">
            {symbol}
          </span>
          <span className="hidden 2xl:inline text-[10px] text-slate-400 border-l border-surfaceBorder pl-1.5 whitespace-nowrap">
            Spot Gold
          </span>
        </div>

        <div className="flex items-center rounded-md border border-surfaceBorder bg-background/90 p-0.5">
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf}
              onClick={() => onTimeframeChange(tf)}
              className={`px-1.5 sm:px-2 py-0.5 rounded text-[11px] font-mono font-medium transition-colors ${
                timeframe === tf
                  ? "bg-gold text-black font-semibold"
                  : "text-slate-400 hover:text-slate-100 hover:bg-surfaceHover"
              }`}
            >
              {tf}
            </button>
          ))}
        </div>
      </div>

      {/* 2. Center Cluster: Live Bid / Ask / Spread / Session */}
      <div
        className={`flex items-center gap-2 tabular-nums font-mono px-1.5 py-0.5 rounded transition-colors min-w-0 ${priceFlashClass}`}
      >
        {isFeedOffline ? (
          <div className="flex items-center gap-1.5 text-slate-400 whitespace-nowrap">
            <Activity className="w-3.5 h-3.5 text-slate-500" />
            <span className="text-[11px] font-medium text-slate-400 font-sans">
              Live Bid/Ask Unavailable
            </span>
            <span className="px-1.5 py-0.5 rounded bg-red-950/40 text-red-400 text-[9px] font-semibold border border-red-800/40">
              FEED OFFLINE
            </span>
          </div>
        ) : quote && quote.bid > 0 ? (
          <>
            <div className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-background/70 border border-surfaceBorder whitespace-nowrap">
              <span className="text-slate-500 text-[9px] font-sans font-semibold uppercase">
                {provenance === "LOCAL_SIMULATION"
                  ? "SIM BID"
                  : provenance === "DISPLAY_ONLY"
                  ? "DEMO BID"
                  : "BID"}
              </span>
              <span className="font-bold text-tradeRed text-xs tracking-tight">
                {formatPrice(quote.bid, getDisplayPrecision(quote.bid))}
              </span>
            </div>

            <div className="flex items-center gap-1.5 px-2 py-0.5 rounded bg-background/70 border border-surfaceBorder whitespace-nowrap">
              <span className="text-slate-500 text-[9px] font-sans font-semibold uppercase">
                {provenance === "LOCAL_SIMULATION"
                  ? "SIM ASK"
                  : provenance === "DISPLAY_ONLY"
                  ? "DEMO ASK"
                  : "ASK"}
              </span>
              <span className="font-bold text-tradeGreen text-xs tracking-tight">
                {formatPrice(quote.ask, getDisplayPrecision(quote.ask))}
              </span>
            </div>

            <div className="hidden xl:flex items-center gap-1 bg-background/70 px-2 py-0.5 rounded border border-surfaceBorder whitespace-nowrap">
              <span className="text-slate-500 text-[9px] font-sans font-semibold">SPRD</span>
              <span className="font-semibold text-slate-200 text-xs">
                ${formatPrice(quote.spread, getDisplayPrecision(quote.spread))}
              </span>
            </div>

            {quote.session && (
              <div
                className="hidden 2xl:flex items-center gap-1 text-slate-400 text-[11px] font-sans max-w-[190px]"
                title={quote.session}
              >
                <Clock className="w-3 h-3 text-slate-500 shrink-0" />
                <span className="truncate">{quote.session}</span>
              </div>
            )}

            {quote.timestamp && (
              <div
                className="hidden 2xl:flex items-center gap-1 text-slate-400 text-[10px] font-mono border-l border-surfaceBorder pl-2 whitespace-nowrap"
                title="Quote timestamp in selected timezone"
              >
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
          <div className="flex items-center gap-1.5 text-slate-400 text-[11px] font-sans whitespace-nowrap">
            <Activity className="w-3 h-3 animate-spin text-cyanAccent" />
            <span>{isLoadingQuote ? "Fetching market quote..." : "Quote unavailable"}</span>
          </div>
        )}
      </div>

      {/* 3. Right Cluster: Timezone, WS, Latency, Single Canonical Status Badge, Controls */}
      <div className="flex items-center gap-1.5 shrink-0">
        {/* Timezone Selector */}
        <div
          className="hidden md:flex items-center gap-1 bg-background/90 border border-surfaceBorder rounded px-1.5 py-0.5 text-[10px]"
          title="Select display timezone (internal canonical standard remains UTC)"
        >
          <Globe className="w-3 h-3 text-gold shrink-0" />
          <select
            value={timezone}
            onChange={(e) => setTimezone(e.target.value as TimezoneId)}
            className="bg-transparent text-slate-200 text-[10px] font-medium focus:outline-none cursor-pointer max-w-[95px] 2xl:max-w-none"
            aria-label="Display Timezone Selector"
            data-testid="timezone-selector"
          >
            {SUPPORTED_TIMEZONES.map((tz) => (
              <option key={tz.id} value={tz.id} className="bg-slate-900 text-slate-200">
                {tz.label}
              </option>
            ))}
          </select>
        </div>

        {/* WebSocket Connection Status */}
        {wsStatus && (
          <div
            className={`hidden sm:flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-mono whitespace-nowrap ${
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
            <span className="hidden xl:inline">WS:</span>
            <span>{wsStatus}</span>
          </div>
        )}

        {/* Latency */}
        {feedHealth && (
          <div
            className="hidden lg:flex items-center gap-1 px-1.5 py-0.5 rounded bg-background/80 border border-surfaceBorder text-slate-300 text-[10px] font-mono whitespace-nowrap tabular-nums"
            title="Feed Receipt Latency"
          >
            <Zap className="w-3 h-3 text-cyanAccent" />
            <span>{Math.round(feedHealth.receipt_latency_ms)}ms</span>
          </div>
        )}

        {/* Single Unified Canonical Feed Status Badge */}
        {renderUnifiedStatusBadge()}

        {/* Session Authentication Controls */}
        {authUser ? (
          <div className="flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-950/40 border border-emerald-800/50 text-emerald-200 text-[10px] font-mono whitespace-nowrap">
            <span className="max-w-[110px] truncate" title={authUser.email}>
              {authUser.email}
            </span>
            <span className="text-emerald-400 font-bold uppercase">({authUser.role})</span>
            {onSignOut && (
              <button
                type="button"
                onClick={onSignOut}
                className="ml-1 text-slate-300 hover:text-white"
                title="Sign Out"
                aria-label="Sign Out"
              >
                <LogOut className="w-3 h-3" />
              </button>
            )}
          </div>
        ) : (
          onOpenAuthModal && (
            <button
              type="button"
              onClick={onOpenAuthModal}
              className="flex items-center gap-1 px-2 py-0.5 rounded border border-gold/50 bg-gold/10 text-gold hover:bg-gold/20 text-[10px] font-semibold transition-colors whitespace-nowrap"
              data-testid="btn-open-signin"
            >
              <LogIn className="w-3 h-3" />
              <span>Sign In</span>
            </button>
          )
        )}

        {/* Admin Plane Link */}
        <Link
          href={isAdminView ? "/" : "/admin"}
          className={`hidden sm:flex items-center gap-1 px-2 py-0.5 rounded border text-[10px] font-semibold transition-colors whitespace-nowrap ${
            isAdminView
              ? "bg-gold text-black border-gold hover:bg-gold-light"
              : "bg-surfaceHover border-surfaceBorder text-slate-300 hover:text-white"
          }`}
        >
          <Sliders className="w-3 h-3" />
          <span className="hidden xl:inline">{isAdminView ? "Terminal View" : "Admin Plane"}</span>
        </Link>

        {/* Layout Preset Switcher */}
        {layoutPreset && onLayoutPresetChange && (
          <button
            onClick={() => {
              const order: WorkspaceLayoutPreset[] = ["standard", "focus", "analysis"];
              const next = order[(order.indexOf(layoutPreset) + 1) % order.length];
              onLayoutPresetChange(next);
            }}
            className={`hidden xl:flex items-center gap-1 px-1.5 py-0.5 rounded border text-[10px] font-mono transition-colors ${
              layoutPreset === "focus"
                ? "bg-gold/15 border-gold/40 text-gold"
                : "bg-surfaceHover border-surfaceBorder text-slate-300 hover:text-white"
            }`}
            title={`Switch Workspace Layout (Current: ${layoutPreset})`}
            aria-label="Switch Workspace Layout"
            data-testid="btn-layout-preset"
          >
            <LayoutGrid className="w-3 h-3" />
            <span className="capitalize">{layoutPreset}</span>
          </button>
        )}

        {/* Bottom Drawer Toggle */}
        {onToggleBottomWorkspace && (
          <button
            onClick={onToggleBottomWorkspace}
            className={`p-1 rounded border transition-colors ${
              isBottomWorkspaceOpen
                ? "bg-cyanAccent/15 border-cyanAccent/40 text-cyanAccent"
                : "bg-surfaceHover border-surfaceBorder text-slate-400 hover:text-slate-100"
            }`}
            title={isBottomWorkspaceOpen ? "Hide Bottom Workspace" : "Show Bottom Workspace"}
            aria-label="Toggle Bottom Workspace"
          >
            {isBottomWorkspaceOpen ? (
              <PanelBottomClose className="w-3.5 h-3.5" />
            ) : (
              <PanelBottomOpen className="w-3.5 h-3.5" />
            )}
          </button>
        )}

        {/* Right Market Sidebar Toggle */}
        {onToggleRightSidebar && (
          <button
            onClick={onToggleRightSidebar}
            className={`p-1 rounded border transition-colors ${
              isRightSidebarOpen
                ? "bg-cyanAccent/15 border-cyanAccent/40 text-cyanAccent"
                : "bg-surfaceHover border-surfaceBorder text-slate-400 hover:text-slate-100"
            }`}
            title={isRightSidebarOpen ? "Hide Market Sidebar" : "Show Market Sidebar"}
            aria-label="Toggle Market Sidebar"
          >
            {isRightSidebarOpen ? (
              <PanelRightClose className="w-3.5 h-3.5" />
            ) : (
              <PanelRightOpen className="w-3.5 h-3.5" />
            )}
          </button>
        )}
      </div>
    </header>
  );
}
