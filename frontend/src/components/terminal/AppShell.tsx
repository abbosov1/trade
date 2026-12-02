"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  QuoteData,
  Timeframe,
  WebSocketStatus,
  ForwardFeedHealth,
  DataProvenance,
  TradeDecisionCandidate,
  RegimeMTFData,
  NewsBlackoutStatus,
  CandleData,
  WorkspaceLayoutPreset,
  AuthUserData,
} from "@/lib/types";
import {
  DEFAULT_WORKSPACE_PREFERENCES,
  loadWorkspacePreferences,
  saveWorkspacePreferences,
  WorkspacePreferences,
} from "@/lib/workspace-prefs";
import { TerminalHeader } from "./TerminalHeader";
import { NavigationRail, NavItemKey } from "./NavigationRail";
import { MarketInfoSidebar } from "./MarketInfoSidebar";
import { BottomWorkspace } from "./BottomWorkspace";
import { Terminal } from "lucide-react";

interface AppShellProps {
  symbol: string;
  onSymbolChange?: (symbol: string) => void;
  timeframe: Timeframe;
  onTimeframeChange: (tf: Timeframe) => void;
  quote?: QuoteData;
  candles?: CandleData[];
  isLoadingQuote?: boolean;
  wsStatus?: WebSocketStatus;
  feedHealth?: ForwardFeedHealth;
  provenance?: DataProvenance;
  currentPrice: number;
  decisionCandidate?: TradeDecisionCandidate;
  isLoadingDecision?: boolean;
  regimeMTF?: RegimeMTFData;
  isLoadingRegime?: boolean;
  newsStatus?: NewsBlackoutStatus;
  isLoadingNews?: boolean;
  lastWsEvent?: any;
  activeNav: NavItemKey;
  onSelectNav: (key: NavItemKey) => void;
  authUser?: AuthUserData | null;
  onOpenAuthModal?: () => void;
  onSignOut?: () => void;
  children: React.ReactNode;
}

export function AppShell({
  symbol,
  onSymbolChange,
  timeframe,
  onTimeframeChange,
  quote,
  candles = [],
  isLoadingQuote,
  wsStatus,
  feedHealth,
  provenance,
  currentPrice,
  decisionCandidate,
  isLoadingDecision,
  regimeMTF,
  isLoadingRegime,
  newsStatus,
  isLoadingNews,
  lastWsEvent,
  activeNav,
  onSelectNav,
  authUser,
  onOpenAuthModal,
  onSignOut,
  children,
}: AppShellProps) {
  const [isMobileViewport, setIsMobileViewport] = useState<boolean>(false);
  const [isLeftNavOpen, setIsLeftNavOpen] = useState<boolean>(true);
  const [isRightSidebarOpen, setIsRightSidebarOpen] = useState<boolean>(true);
  const [isBottomWorkspaceOpen, setIsBottomWorkspaceOpen] = useState<boolean>(true);
  const [wsPrefs, setWsPrefs] = useState<WorkspacePreferences>(DEFAULT_WORKSPACE_PREFERENCES);

  const applyLayoutPreset = useCallback((preset: WorkspaceLayoutPreset, viewportWidth?: number) => {
    const w = viewportWidth ?? (typeof window !== "undefined" ? window.innerWidth : 1440);
    if (w < 1024) {
      setIsLeftNavOpen(false);
      setIsRightSidebarOpen(false);
      setIsBottomWorkspaceOpen(false);
      return;
    }

    if (preset === "focus") {
      setIsLeftNavOpen(false);
      setIsRightSidebarOpen(false);
      setIsBottomWorkspaceOpen(false);
    } else if (preset === "analysis") {
      setIsLeftNavOpen(false);
      setIsRightSidebarOpen(true);
      setIsBottomWorkspaceOpen(true);
      setWsPrefs((prev) => {
        const next = { ...prev, layoutPreset: preset, bottomDrawerHeight: Math.max(prev.bottomDrawerHeight, 320) };
        saveWorkspacePreferences(next);
        return next;
      });
      return;
    } else {
      // standard
      setIsLeftNavOpen(w >= 1400);
      setIsRightSidebarOpen(true);
      setIsBottomWorkspaceOpen(true);
    }

    setWsPrefs((prev) => {
      const next = { ...prev, layoutPreset: preset };
      saveWorkspacePreferences(next);
      return next;
    });
  }, []);

  // Hydrate persisted workspace prefs & adapt to viewport size
  useEffect(() => {
    const loaded = loadWorkspacePreferences();
    setWsPrefs(loaded);

    const syncViewport = () => {
      const w = window.innerWidth;
      const mobile = w < 1024;
      setIsMobileViewport(mobile);
      if (mobile) {
        setIsLeftNavOpen(false);
        setIsRightSidebarOpen(false);
        setIsBottomWorkspaceOpen(false);
      } else if (loaded.layoutPreset === "focus") {
        setIsLeftNavOpen(false);
        setIsRightSidebarOpen(false);
        setIsBottomWorkspaceOpen(false);
      } else if (w < 1400) {
        setIsLeftNavOpen(false);
        setIsRightSidebarOpen(true);
        setIsBottomWorkspaceOpen(true);
      } else {
        setIsLeftNavOpen(loaded.layoutPreset !== "analysis");
        setIsRightSidebarOpen(true);
        setIsBottomWorkspaceOpen(true);
      }
    };

    syncViewport();
    window.addEventListener("resize", syncViewport);
    return () => window.removeEventListener("resize", syncViewport);
  }, []);

  // Drag Resize: Right Sidebar (240px - 480px)
  const handleRightSidebarResizeStart = (e: React.PointerEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = wsPrefs.rightSidebarWidth;
    let latestWidth = startWidth;

    const onMove = (ev: PointerEvent) => {
      const delta = startX - ev.clientX;
      latestWidth = Math.min(480, Math.max(240, Math.round(startWidth + delta)));
      setWsPrefs((prev) => ({ ...prev, rightSidebarWidth: latestWidth }));
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setWsPrefs((prev) => {
        const next = { ...prev, rightSidebarWidth: latestWidth };
        saveWorkspacePreferences(next);
        return next;
      });
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  // Drag Resize: Bottom Workspace Drawer (160px - 520px)
  const handleBottomDrawerResizeStart = (e: React.PointerEvent) => {
    e.preventDefault();
    const startY = e.clientY;
    const startHeight = wsPrefs.bottomDrawerHeight;
    let latestHeight = startHeight;

    const onMove = (ev: PointerEvent) => {
      const delta = startY - ev.clientY;
      latestHeight = Math.min(520, Math.max(160, Math.round(startHeight + delta)));
      setWsPrefs((prev) => ({ ...prev, bottomDrawerHeight: latestHeight }));
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setWsPrefs((prev) => {
        const next = { ...prev, bottomDrawerHeight: latestHeight };
        saveWorkspacePreferences(next);
        return next;
      });
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const showMobileBackdrop = isMobileViewport && (isLeftNavOpen || isRightSidebarOpen);

  return (
    <div className="h-screen bg-background text-slate-200 flex flex-col font-sans overflow-hidden">
      {/* 1. Global Institutional Top Bar */}
      <TerminalHeader
        symbol={symbol}
        timeframe={timeframe}
        onTimeframeChange={onTimeframeChange}
        quote={quote}
        isLoadingQuote={isLoadingQuote}
        wsStatus={wsStatus}
        feedHealth={feedHealth}
        provenance={provenance}
        authUser={authUser}
        onOpenAuthModal={onOpenAuthModal}
        onSignOut={onSignOut}
        isLeftNavOpen={isLeftNavOpen}
        onToggleLeftNav={() => setIsLeftNavOpen((v) => !v)}
        isRightSidebarOpen={isRightSidebarOpen}
        onToggleRightSidebar={() => setIsRightSidebarOpen((v) => !v)}
        isBottomWorkspaceOpen={isBottomWorkspaceOpen}
        onToggleBottomWorkspace={() => setIsBottomWorkspaceOpen((v) => !v)}
        layoutPreset={wsPrefs.layoutPreset}
        onLayoutPresetChange={(p) => applyLayoutPreset(p)}
      />

      {/* 2. Middle Central Workspace */}
      <div className="flex-1 flex overflow-hidden relative min-h-0">
        {showMobileBackdrop && (
          <div
            onClick={() => {
              setIsLeftNavOpen(false);
              setIsRightSidebarOpen(false);
            }}
            className="fixed inset-0 bg-black/60 backdrop-blur-xs z-40 lg:hidden"
            aria-hidden="true"
          />
        )}

        <NavigationRail
          isOpen={isLeftNavOpen}
          onToggle={() => setIsLeftNavOpen((v) => !v)}
          activeItem={activeNav}
          onSelectItem={onSelectNav}
          isMobileOverlay={isMobileViewport}
        />

        <main className="flex-1 flex flex-col overflow-hidden bg-background relative min-w-0 min-h-0">
          <div className="flex-1 flex flex-col p-2 gap-1.5 overflow-hidden min-h-0">
            {children}
          </div>

          <BottomWorkspace
            isOpen={isBottomWorkspaceOpen}
            onToggle={() => setIsBottomWorkspaceOpen((v) => !v)}
            currentPrice={currentPrice}
            symbol={symbol}
            quote={quote}
            decisionCandidate={decisionCandidate}
            isLoadingDecision={isLoadingDecision}
            regimeMTF={regimeMTF}
            isLoadingRegime={isLoadingRegime}
            newsStatus={newsStatus}
            isLoadingNews={isLoadingNews}
            lastWsEvent={lastWsEvent}
            height={wsPrefs.bottomDrawerHeight}
            onResizeStart={handleBottomDrawerResizeStart}
          />
        </main>

        <MarketInfoSidebar
          isOpen={isRightSidebarOpen}
          onToggle={() => setIsRightSidebarOpen((v) => !v)}
          activeSymbol={symbol}
          onSelectSymbol={onSymbolChange || (() => {})}
          quote={quote}
          feedHealth={feedHealth}
          candles={candles}
          isMobileOverlay={isMobileViewport}
          width={wsPrefs.rightSidebarWidth}
          onResizeStart={handleRightSidebarResizeStart}
        />
      </div>

      {/* 3. Institutional Governance Footer */}
      <footer className="border-t border-surfaceBorder bg-terminal-subtle px-3 py-1 flex items-center justify-between gap-2 text-[10px] text-slate-500 font-mono select-none z-30 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <Terminal className="w-3 h-3 text-gold shrink-0" />
          <span className="truncate">XAU/USD QUANT DESK · PHASE 15.3</span>
          <span className="hidden sm:inline text-slate-700">|</span>
          <span className="hidden sm:inline">BRANCH: main</span>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          <span className="hidden xl:inline text-amber-400/90 font-medium">
            INCIDENT CLASSIFICATION: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED
          </span>
          <span className="hidden xl:inline text-slate-700">|</span>
          <span className="text-slate-400 whitespace-nowrap">
            LIVE_TRADING_ENABLED=false · TRADING_MODE=paper
          </span>
        </div>
      </footer>
    </div>
  );
}
