"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  fetchCandles,
  fetchDecisionCandidate,
  fetchDrawings,
  fetchNewsStatus,
  fetchQuote,
  fetchRegimeMTF,
  fetchForwardFeedHealth,
  saveDrawings,
} from "@/lib/api";
import { DrawingItem, DrawingToolMode, Timeframe } from "@/lib/types";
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
import { useWebSocket } from "@/hooks/useWebSocket";
import {
  Database,
  FileCheck2,
  Layers,
  ArrowRight,
} from "lucide-react";

export default function TerminalPage() {
  const [symbol, setSymbol] = useState<string>("XAUUSD");
  const [timeframe, setTimeframe] = useState<Timeframe>("M5");
  const [activeNav, setActiveNav] = useState<NavItemKey>("trading");
  const [isSavingDrawings, setIsSavingDrawings] = useState<boolean>(false);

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

      {/* Research Datasets Workspace */}
      {activeNav === "research" && (
        <div className="flex-1 p-4 max-w-5xl mx-auto w-full space-y-4 font-mono text-xs">
          <div className="flex items-center justify-between border-b border-surfaceBorder pb-3">
            <div className="flex items-center gap-2">
              <Database className="w-5 h-5 text-cyanAccent" />
              <h2 className="text-base font-bold text-slate-100 uppercase tracking-wide">
                Institutional Research Datasets
              </h2>
            </div>
            <span className="px-2 py-0.5 rounded bg-blue-950/40 text-blue-300 border border-blue-800/40 font-semibold text-[11px]">
              DATASET REGISTRY: REVISION 3 ACTIVE
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder space-y-2">
              <div className="flex items-center justify-between text-slate-300 font-bold">
                <span>Revision 1</span>
                <span className="text-[10px] text-emerald-400">PASSED</span>
              </div>
              <p className="text-[11px] text-slate-400 font-sans">
                Baseline historical research dataset with verified OHLC and M5 resampled bars.
              </p>
              <div className="text-[10px] text-slate-500 pt-1 border-t border-surfaceBorder">
                Status: Immutable Benchmark
              </div>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder space-y-2">
              <div className="flex items-center justify-between text-slate-300 font-bold">
                <span>Revision 2</span>
                <span className="text-[10px] text-emerald-400">PASSED</span>
              </div>
              <p className="text-[11px] text-slate-400 font-sans">
                Point-in-time multi-timeframe regime annotations (M5, M15, H1, H4) without lookahead bias.
              </p>
              <div className="text-[10px] text-slate-500 pt-1 border-t border-surfaceBorder">
                Status: Feature Pipeline Reference
              </div>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-cyanAccent/40 space-y-2">
              <div className="flex items-center justify-between text-slate-200 font-bold">
                <span>Revision 3</span>
                <span className="text-[10px] text-cyanAccent font-bold">CANONICAL CURRENT</span>
              </div>
              <p className="text-[11px] text-slate-400 font-sans">
                Exness forward tick integration, spread regime metadata, and causal bar resampler.
              </p>
              <div className="text-[10px] text-cyanAccent/80 pt-1 border-t border-surfaceBorder">
                Checksum: Verified SHA-256
              </div>
            </div>
          </div>

          <div className="p-4 rounded-lg bg-surface border border-surfaceBorder space-y-3">
            <h3 className="font-bold text-slate-200 text-xs">Exness Forward Market Sessions Archive</h3>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[11px] divide-y divide-surfaceBorder">
                <thead>
                  <tr className="text-slate-400">
                    <th className="py-2">Session Identifier</th>
                    <th>Date (UTC)</th>
                    <th>Duration</th>
                    <th>Quotes</th>
                    <th>Quality Audit</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-surfaceBorder/50 text-slate-300">
                  <tr>
                    <td className="py-2 text-cyanAccent">fwd_exness_xauusd_20261130_105007_24fbb8</td>
                    <td>2026-11-30</td>
                    <td>1,800s (30m)</td>
                    <td>2,367</td>
                    <td><span className="text-emerald-400 font-bold">PASS (Phase 14.2.6)</span></td>
                  </tr>
                  <tr>
                    <td className="py-2 text-slate-400">fwd_exness_xauusd_20261126_090446_5e986e</td>
                    <td>2026-11-26</td>
                    <td>1,800s</td>
                    <td>2,140</td>
                    <td><span className="text-slate-400">Archived</span></td>
                  </tr>
                  <tr>
                    <td className="py-2 text-slate-400">fwd_exness_xauusd_20261124_110031_20804d</td>
                    <td>2026-11-24</td>
                    <td>1,800s</td>
                    <td>2,280</td>
                    <td><span className="text-slate-400">Archived</span></td>
                  </tr>
                </tbody>
              </table>
            </div>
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

      {/* Reports & Audits Workspace */}
      {activeNav === "reports" && (
        <div className="flex-1 p-4 max-w-5xl mx-auto w-full space-y-4 font-mono text-xs">
          <div className="flex items-center justify-between border-b border-surfaceBorder pb-3">
            <div className="flex items-center gap-2">
              <FileCheck2 className="w-5 h-5 text-cyanAccent" />
              <h2 className="text-base font-bold text-slate-100 uppercase tracking-wide">
                Institutional Audit Reports & Reliability Plans
              </h2>
            </div>
            <span className="px-2 py-0.5 rounded bg-surfaceHover text-slate-300 border border-surfaceBorder font-semibold text-[11px]">
              PHASE 14 & 15 VERIFICATION
            </span>
          </div>

          <div className="space-y-2">
            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 14.2.7.2 — Final Sampling Protocol</span>
                <span className="text-[11px] text-slate-400">8-session winter schedule matrix, UTC+0 alignment, and spread regime testing</span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-950/40 text-emerald-300 border border-emerald-800/40 font-bold">
                RATIFIED
              </span>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 14.2.6 — Independent Quality Audit</span>
                <span className="text-[11px] text-slate-400">Verification of session 24fbb8 (2,367 quotes, 0 inversions, 359 M5 bars)</span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-950/40 text-emerald-300 border border-emerald-800/40 font-bold">
                AUDIT PASS
              </span>
            </div>

            <div className="p-3 rounded-lg bg-surface border border-surfaceBorder flex items-center justify-between">
              <div>
                <span className="font-bold text-slate-200 block text-xs">Phase 15.0 — Parallel Development Program</span>
                <span className="text-[11px] text-slate-400">Independent track roadmap for Visual Redesign, Indicators, and Chart Engine</span>
              </div>
              <span className="text-[10px] px-2 py-0.5 rounded bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 font-bold">
                IN PROGRESS (15.1)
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
  );
}
