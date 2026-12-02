"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  fetchAllowlistedDatasets,
  fetchCandles,
  fetchCurrentUser,
  fetchDecisionCandidate,
  fetchDrawings,
  fetchExperiments,
  fetchNewsStatus,
  fetchQuote,
  fetchRegimeMTF,
  fetchForwardFeedHealth,
  saveDrawings,
} from "@/lib/api";
import { AuthUserData, DrawingItem, DrawingToolMode, Timeframe } from "@/lib/types";
import {
  createDrawingHistory,
  DrawingHistoryState,
  loadLocalDrawings,
  pushDrawingHistory,
  redoDrawingHistory,
  saveLocalDrawings,
  undoDrawingHistory,
} from "@/lib/drawings";
import { AppShell } from "@/components/terminal/AppShell";
import { ChartContainer } from "@/components/terminal/ChartContainer";
import { DrawingToolbar } from "@/components/terminal/DrawingToolbar";
import { NavItemKey } from "@/components/terminal/NavigationRail";
import { RiskManagementWorkspace } from "@/components/terminal/RiskManagementWorkspace";
import { ExperimentManagementWorkspace } from "@/components/terminal/ExperimentManagementWorkspace";
import { ValidationWorkspace } from "@/components/terminal/ValidationWorkspace";
import { MLResearchWorkspace } from "@/components/terminal/MLResearchWorkspace";
import { PaperExecutionMonitor } from "@/components/terminal/PaperExecutionMonitor";
import { RiskSizingCalculator } from "@/components/terminal/RiskSizingCalculator";
import { AuthModal } from "@/components/terminal/AuthModal";
import { useWebSocket } from "@/hooks/useWebSocket";
import {
  Database,
  FileCheck2,
  Layers,
  ArrowRight,
} from "lucide-react";

export default function TerminalPage() {
  const queryClient = useQueryClient();
  const [symbol, setSymbol] = useState<string>("XAUUSD");
  const [timeframe, setTimeframe] = useState<Timeframe>("M5");
  const [activeNav, setActiveNav] = useState<NavItemKey>("trading");
  const [isSavingDrawings, setIsSavingDrawings] = useState<boolean>(false);
  const [authUser, setAuthUser] = useState<AuthUserData | null>(null);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState<boolean>(false);

  // Hydrate authenticated user profile if auth_token exists in localStorage
  useEffect(() => {
    const token =
      typeof window !== "undefined" ? window.localStorage.getItem("auth_token") || undefined : undefined;
    if (!token) return;
    fetchCurrentUser(token)
      .then((user) => setAuthUser(user))
      .catch(() => {
        if (typeof window !== "undefined") {
          window.localStorage.removeItem("auth_token");
        }
        setAuthUser(null);
      });
  }, []);

  const handleAuthenticated = useCallback(
    (_token: string, user: AuthUserData) => {
      setAuthUser(user);
      queryClient.invalidateQueries();
    },
    [queryClient]
  );

  const handleSignOut = useCallback(() => {
    if (typeof window !== "undefined") {
      window.localStorage.removeItem("auth_token");
    }
    setAuthUser(null);
    queryClient.invalidateQueries();
  }, [queryClient]);

  // Phase 15.2 Interactive Drawing & Undo/Redo State (symbol-scoped across all timeframes)
  const [drawingHistory, setDrawingHistory] = useState<DrawingHistoryState>(() =>
    createDrawingHistory([])
  );
  const [activeTool, setActiveTool] = useState<DrawingToolMode>("select");
  const [selectedDrawingId, setSelectedDrawingId] = useState<string | null>(null);

  // Real-time WebSocket connection
  const { status: wsStatus, lastEvent } = useWebSocket({
    initialTopics: ["market", "signals", "lifecycle", "risk", "news"],
  });

  // 1. Fetch Candlesticks
  const { data: candles = [], isLoading: isLoadingCandles } = useQuery({
    queryKey: ["candles", symbol, timeframe],
    queryFn: () => fetchCandles(symbol, timeframe, 150),
    refetchInterval: 10000,
  });

  // 2. Fetch Latest Quote
  const { data: quote, isLoading: isLoadingQuote } = useQuery({
    queryKey: ["quote", symbol],
    queryFn: () => fetchQuote(symbol),
    refetchInterval: 4000,
  });

  // 3. Fetch Phase 5 Decision Candidate
  const { data: decisionCandidate, isLoading: isLoadingDecision } = useQuery({
    queryKey: ["decisionCandidate", symbol],
    queryFn: () => fetchDecisionCandidate(symbol),
    refetchInterval: 6000,
  });

  // 4. Fetch Regime & MTF Confirmation
  const { data: regimeMTF, isLoading: isLoadingRegime } = useQuery({
    queryKey: ["regimeMTF", symbol],
    queryFn: () => fetchRegimeMTF(symbol),
    refetchInterval: 6000,
  });

  // 5. Fetch News Blackout & Spread Surge Status
  const { data: newsStatus, isLoading: isLoadingNews } = useQuery({
    queryKey: ["newsStatus", symbol],
    queryFn: () => fetchNewsStatus(symbol),
    refetchInterval: 10000,
  });

  // 6. Hydrate symbol-scoped drawings from localStorage + optional authenticated backend sync
  useEffect(() => {
    const localItems = loadLocalDrawings(symbol);
    setDrawingHistory(createDrawingHistory(localItems));
    setSelectedDrawingId(null);

    const token =
      typeof window !== "undefined" ? window.localStorage.getItem("auth_token") || undefined : undefined;
    if (token) {
      fetchDrawings(symbol, "M5", token)
        .then((res) => {
          if (res?.drawings && res.drawings.length > 0 && localItems.length === 0) {
            setDrawingHistory(createDrawingHistory(res.drawings));
            saveLocalDrawings(symbol, res.drawings);
          }
        })
        .catch(() => {
          // Graceful fallback to local persistence when unauthenticated
        });
    }
  }, [symbol]);

  // 7. Fetch Forward Market Feed Health
  const { data: forwardHealth } = useQuery({
    queryKey: ["forwardFeedHealth"],
    queryFn: () => fetchForwardFeedHealth(),
    refetchInterval: 5000,
  });

  // 8. Fetch Live Allowlisted Research Datasets & Registered Experiments (Phase 16.2.4.2)
  const {
    data: allowlistedDatasets = [],
    isLoading: isLoadingDatasets,
    isError: isDatasetsError,
  } = useQuery({
    queryKey: ["allowlistedDatasets"],
    queryFn: () => fetchAllowlistedDatasets(),
    enabled: activeNav === "research" || activeNav === "reports",
    staleTime: 30000,
  });

  const { data: registeredExperiments = [], isLoading: isLoadingExperiments } = useQuery({
    queryKey: ["registeredExperimentsSummary"],
    queryFn: () => fetchExperiments(undefined, 100),
    enabled: activeNav === "reports",
    staleTime: 30000,
  });

  const drawings = drawingHistory.present;

  const persistDrawingsList = useCallback(
    async (nextList: DrawingItem[]) => {
      saveLocalDrawings(symbol, nextList);
      const token =
        typeof window !== "undefined" ? window.localStorage.getItem("auth_token") || undefined : undefined;
      if (!token) return;
      setIsSavingDrawings(true);
      try {
        await saveDrawings(symbol, "M5", nextList, token);
      } catch {
        // Keep local persistence authoritative if backend token expired
      } finally {
        setIsSavingDrawings(false);
      }
    },
    [symbol]
  );

  const handleAddDrawing = useCallback(
    (item: DrawingItem) => {
      setDrawingHistory((prev) => {
        const nextList = [...prev.present, item];
        persistDrawingsList(nextList);
        return pushDrawingHistory(prev, nextList);
      });
    },
    [persistDrawingsList]
  );

  const handleUpdateDrawing = useCallback(
    (updated: DrawingItem, commitHistory = true) => {
      setDrawingHistory((prev) => {
        const nextList = prev.present.map((d) => (d.id === updated.id ? updated : d));
        if (commitHistory) {
          persistDrawingsList(nextList);
          return pushDrawingHistory(prev, nextList);
        }
        return { ...prev, present: nextList };
      });
    },
    [persistDrawingsList]
  );

  const handleDeleteDrawing = useCallback(
    (id: string) => {
      setDrawingHistory((prev) => {
        const nextList = prev.present.filter((d) => d.id !== id);
        persistDrawingsList(nextList);
        return pushDrawingHistory(prev, nextList);
      });
      setSelectedDrawingId((cur) => (cur === id ? null : cur));
    },
    [persistDrawingsList]
  );

  const handleClearDrawings = useCallback(() => {
    setDrawingHistory((prev) => {
      if (prev.present.length === 0) return prev;
      persistDrawingsList([]);
      return pushDrawingHistory(prev, []);
    });
    setSelectedDrawingId(null);
  }, [persistDrawingsList]);

  const handleUndo = useCallback(() => {
    setDrawingHistory((prev) => {
      const next = undoDrawingHistory(prev);
      if (next !== prev) persistDrawingsList(next.present);
      return next;
    });
  }, [persistDrawingsList]);

  const handleRedo = useCallback(() => {
    setDrawingHistory((prev) => {
      const next = redoDrawingHistory(prev);
      if (next !== prev) persistDrawingsList(next.present);
      return next;
    });
  }, [persistDrawingsList]);

  // Global Charting & Drawing Keyboard Shortcuts
  useEffect(() => {
    const tfOrder: Timeframe[] = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

      const mod = e.ctrlKey || e.metaKey;
      const lower = e.key.toLowerCase();

      if (mod && lower === "z" && !e.shiftKey) {
        e.preventDefault();
        handleUndo();
        return;
      }
      if ((mod && lower === "y") || (mod && e.shiftKey && lower === "z")) {
        e.preventDefault();
        handleRedo();
        return;
      }
      if ((e.key === "Delete" || e.key === "Backspace") && selectedDrawingId) {
        e.preventDefault();
        handleDeleteDrawing(selectedDrawingId);
        return;
      }
      if (e.key === "Escape") {
        setActiveTool("select");
        setSelectedDrawingId(null);
        return;
      }
      if (e.altKey) {
        if (lower === "h") { e.preventDefault(); setActiveTool("horizontal_line"); }
        else if (lower === "v") { e.preventDefault(); setActiveTool("vertical_line"); }
        else if (lower === "t") { e.preventDefault(); setActiveTool("trendline"); }
        else if (lower === "y") { e.preventDefault(); setActiveTool("ray"); }
        else if (lower === "b") { e.preventDefault(); setActiveTool("rectangle"); }
        else if (lower === "f") { e.preventDefault(); setActiveTool("fibonacci"); }
        else if (lower === "m") { e.preventDefault(); setActiveTool("price_range"); }
        else if (lower === "d") { e.preventDefault(); setActiveTool("time_range"); }
        else if (e.key >= "1" && e.key <= "7") {
          e.preventDefault();
          const idx = Number(e.key) - 1;
          if (tfOrder[idx]) setTimeframe(tfOrder[idx]);
        }
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleUndo, handleRedo, handleDeleteDrawing, selectedDrawingId]);

  // Authoritative live quote price and independent header provenance
  const isFeedOffline =
    forwardHealth?.state === "DISCONNECTED" ||
    (!isLoadingQuote && quote?.feed_state === "DISCONNECTED");
  const currentPrice =
    !isFeedOffline && quote?.is_live && quote?.last_price && quote.last_price > 0
      ? quote.last_price
      : candles.length > 0
      ? candles[candles.length - 1].close
      : 0;

  const headerProvenance =
    !isFeedOffline && (quote?.provenance === "LIVE_SOURCE" || forwardHealth?.provenance === "LIVE_SOURCE")
      ? "LIVE_SOURCE"
      : isFeedOffline
      ? "UNAVAILABLE"
      : forwardHealth?.provenance || (isLoadingQuote ? "UNAVAILABLE" : "UNAVAILABLE");

  return (
    <>
    <AppShell
      symbol={symbol}
      onSymbolChange={setSymbol}
      timeframe={timeframe}
      onTimeframeChange={setTimeframe}
      quote={quote}
      candles={candles}
      isLoadingQuote={isLoadingQuote}
      wsStatus={wsStatus}
      feedHealth={forwardHealth}
      provenance={headerProvenance as any}
      currentPrice={currentPrice}
      decisionCandidate={decisionCandidate}
      isLoadingDecision={isLoadingDecision}
      regimeMTF={regimeMTF}
      isLoadingRegime={isLoadingRegime}
      newsStatus={newsStatus}
      isLoadingNews={isLoadingNews}
      lastWsEvent={lastEvent}
      activeNav={activeNav}
      onSelectNav={setActiveNav}
      authUser={authUser}
      onOpenAuthModal={() => setIsAuthModalOpen(true)}
      onSignOut={handleSignOut}
    >
      {/* View Router based on Active Navigation Rail Tab */}
      {activeNav === "trading" && (
        <div className="flex-1 flex flex-col gap-1.5 min-h-0">
          {/* Chart Annotations Bar */}
          <DrawingToolbar
            symbol={symbol}
            timeframe={timeframe}
            drawings={drawings}
            onAddDrawing={handleAddDrawing}
            onClearDrawings={handleClearDrawings}
            isSaving={isSavingDrawings}
            activeTool={activeTool}
            onSelectTool={setActiveTool}
            canUndo={drawingHistory.past.length > 0}
            canRedo={drawingHistory.future.length > 0}
            onUndo={handleUndo}
            onRedo={handleRedo}
            currentPrice={currentPrice}
            confirmClear={true}
          />

          {/* Interactive Chart Canvas */}
          <div className="flex-1 min-h-0 flex flex-col">
            <ChartContainer
              candles={candles}
              isLoading={isLoadingCandles}
              timeframe={timeframe}
              symbol={symbol}
              decisionCandidate={decisionCandidate}
              drawings={drawings}
              onTimeframeChange={setTimeframe}
              activeTool={activeTool}
              selectedDrawingId={selectedDrawingId}
              onSelectDrawing={setSelectedDrawingId}
              onCompleteTool={() => setActiveTool("select")}
              onAddDrawing={handleAddDrawing}
              onUpdateDrawing={handleUpdateDrawing}
              onDeleteDrawing={handleDeleteDrawing}
            />
          </div>
        </div>
      )}

      {/* Research Datasets Workspace (Live Backend Catalog - Zero Hardcoded Stats) */}
      {activeNav === "research" && (
        <div className="flex-1 p-4 max-w-5xl mx-auto w-full space-y-4 font-mono text-xs overflow-y-auto">
          <div className="flex items-center justify-between border-b border-surfaceBorder pb-3">
            <div className="flex items-center gap-2">
              <Database className="w-5 h-5 text-cyanAccent" />
              <h2 className="text-base font-bold text-slate-100 uppercase tracking-wide">
                Institutional Research Datasets Catalog
              </h2>
            </div>
            <span className="px-2 py-0.5 rounded bg-blue-950/40 text-blue-300 border border-blue-800/40 font-semibold text-[11px]">
              {isLoadingDatasets
                ? "SYNCING CATALOG..."
                : `ALLOWLISTED ENTRIES: ${allowlistedDatasets.length}`}
            </span>
          </div>

          {isDatasetsError ? (
            <div className="p-4 rounded-lg bg-red-950/30 border border-red-800/50 text-red-200 text-xs">
              UNAVAILABLE: Unable to load allowlisted dataset manifests from{" "}
              <code>/api/v1/experiments/catalog/datasets</code>. Verify backend availability.
            </div>
          ) : isLoadingDatasets ? (
            <div className="p-4 rounded-lg bg-surface border border-surfaceBorder text-slate-400">
              Loading verified dataset manifests from ResearchDatasetCatalog...
            </div>
          ) : allowlistedDatasets.length === 0 ? (
            <div className="p-4 rounded-lg bg-surface border border-surfaceBorder text-slate-400">
              No allowlisted research datasets returned by catalog service.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg bg-surface border border-surfaceBorder p-3">
              <table className="w-full text-left text-[11px] divide-y divide-surfaceBorder">
                <thead>
                  <tr className="text-slate-400">
                    <th className="py-2 pr-3">Dataset ID</th>
                    <th className="pr-3">Rev</th>
                    <th className="pr-3">Timeframe</th>
                    <th className="pr-3">Eligible Bars</th>
                    <th className="pr-3">Quality Status</th>
                    <th className="pr-3">Eligibility</th>
                    <th>SHA-256 Prefix</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-surfaceBorder/50 text-slate-300">
                  {allowlistedDatasets.map((ds) => (
                    <tr key={`${ds.dataset_id}_v${ds.dataset_revision}`}>
                      <td className="py-2 pr-3 text-cyanAccent font-semibold">{ds.dataset_id}</td>
                      <td className="pr-3">v{ds.dataset_revision}</td>
                      <td className="pr-3">{ds.timeframe}</td>
                      <td className="pr-3 tabular-nums">{ds.eligible_bars_retained}</td>
                      <td className="pr-3">{ds.data_quality_status}</td>
                      <td className="pr-3">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                            ds.confirmatory_evaluation_eligible
                              ? "bg-emerald-950/40 text-emerald-300 border border-emerald-800/40"
                              : "bg-amber-950/40 text-amber-300 border border-amber-800/40"
                          }`}
                        >
                          {ds.eligibility_status}
                        </span>
                      </td>
                      <td className="text-slate-400 font-mono">
                        {ds.dataset_sha256.slice(0, 12)}...
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="p-3 rounded-lg bg-surface border border-surfaceBorder text-[11px] text-slate-400 font-sans">
            Statistical readiness note (Phase 16.2): Existing 15m–30m diagnostic datasets remain strictly{" "}
            <strong className="text-amber-300">UNSUITABLE / RESEARCH_ONLY</strong> for full ML training or
            confirmatory evaluation; the Phase 16.2.2 four-hour collection campaign awaits explicit authorization.
          </div>
        </div>
      )}

      {/* Phase 15.4.3 Institutional Experiment Management Workspace */}
      {activeNav === "strategy" && <ExperimentManagementWorkspace />}

      {/* Phase 15.4.4 Institutional Walk-Forward Validation & Leakage Prevention Workspace */}
      {activeNav === "validation" && <ValidationWorkspace />}

      {/* Phase 16.0 XAU/USD ML Research Infrastructure Workspace */}
      {activeNav === "ml_research" && <MLResearchWorkspace />}

      {/* Risk & Governance Workspace (Phase 15.3 Live Persistent Engine) */}
      {activeNav === "risk" && (
        <RiskManagementWorkspace
          currentPrice={currentPrice}
          symbol={symbol}
          lastWsEvent={lastEvent}
        />
      )}

      {/* Dedicated Paper Execution Desk (Phase 15.3) */}
      {activeNav === "paper" && (
        <div className="flex-1 overflow-y-auto min-h-0 px-3 py-3 md:px-5 md:py-4 space-y-4">
          <div className="max-w-7xl mx-auto w-full space-y-4">
            <div className="min-h-[420px]">
              <PaperExecutionMonitor
                lastWsEvent={lastEvent}
                currentPrice={currentPrice}
                quote={quote}
                symbol={symbol}
              />
            </div>
            <RiskSizingCalculator currentPrice={currentPrice || 2650.0} symbol={symbol} />
          </div>
        </div>
      )}

      {/* Reports & Audits Workspace (Reconciled Governance Status) */}
      {activeNav === "reports" && (
        <div className="flex-1 p-4 max-w-5xl mx-auto w-full space-y-4 font-mono text-xs overflow-y-auto">
          <div className="flex items-center justify-between border-b border-surfaceBorder pb-3">
            <div className="flex items-center gap-2">
              <FileCheck2 className="w-5 h-5 text-cyanAccent" />
              <h2 className="text-base font-bold text-slate-100 uppercase tracking-wide">
                Governance Audits &amp; Program Position
              </h2>
            </div>
            <span className="px-2 py-0.5 rounded bg-surfaceHover text-slate-300 border border-surfaceBorder font-semibold text-[11px]">
              PHASE 16.2.4.2 RECONCILED
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Allowlisted Research Datasets</span>
                <span className="text-[11px] text-slate-400">Live count from ResearchDatasetCatalog</span>
              </div>
              <span className="text-sm font-bold text-cyanAccent tabular-nums">
                {isLoadingDatasets ? "..." : allowlistedDatasets.length}
              </span>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Registered Research Experiments</span>
                <span className="text-[11px] text-slate-400">Live count from Experiment Management API</span>
              </div>
              <span className="text-sm font-bold text-gold tabular-nums">
                {isLoadingExperiments ? "..." : registeredExperiments.length}
              </span>
            </div>
          </div>

          <div className="space-y-2">
            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 14.2.8 — Legacy Collection Schedule</span>
                <span className="text-[11px] text-slate-400">
                  Superseded by Phase 16.2.2 four-hour collection plan (0/8 legacy windows executed)
                </span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-amber-950/40 text-amber-300 border border-amber-800/40 font-bold">
                SUPERSEDED
              </span>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 15 &amp; 16.0–16.2.4.1 — Research Infrastructure &amp; Collector Hardening</span>
                <span className="text-[11px] text-slate-400">
                  Experiment management, validation framework, ML scaffolding, collector reliability &amp; preflight verified
                </span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-950/40 text-emerald-300 border border-emerald-800/40 font-bold">
                COMPLETE
              </span>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 16.2.2 Batch A — 4-Hour Forward Collection</span>
                <span className="text-[11px] text-slate-400">
                  Next gated milestone; awaits explicit authorization after Phase 16.2.4.2 stabilization
                </span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 font-bold">
                AWAITING AUTH
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Fallback for other tabs: Return to Trading button */}
      {["watchlist", "overview"].includes(activeNav) && (
        <div className="flex-1 flex flex-col items-center justify-center p-8 text-center space-y-3 font-mono">
          <Layers className="w-10 h-10 text-cyanAccent/60" />
          <h3 className="text-sm font-bold text-slate-200 uppercase">
            {activeNav.toUpperCase()} VIEW ACTIVE
          </h3>
          <p className="text-xs text-slate-400 max-w-md font-sans">
            This module is seamlessly integrated into the right sidebar and bottom drawer.
          </p>
          <button
            onClick={() => setActiveNav("trading")}
            className="px-3 py-1.5 rounded-md bg-gold text-black font-semibold text-xs flex items-center gap-1.5 hover:bg-gold-light transition-colors"
          >
            <span>Return to Chart Workspace</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </AppShell>
    <AuthModal
      isOpen={isAuthModalOpen}
      onClose={() => setIsAuthModalOpen(false)}
      onAuthenticated={handleAuthenticated}
    />
    </>
  );
}
