"use client";

import React, { useState } from "react";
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
  clearDrawings,
} from "@/lib/api";
import { DrawingItem, Timeframe } from "@/lib/types";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { ChartContainer } from "@/components/terminal/ChartContainer";
import { DecisionHUD } from "@/components/terminal/DecisionHUD";
import { RegimeMTFMatrix } from "@/components/terminal/RegimeMTFMatrix";
import { NewsMarketQualityHUD } from "@/components/terminal/NewsMarketQualityHUD";
import { RiskSizingCalculator } from "@/components/terminal/RiskSizingCalculator";
import { DrawingToolbar } from "@/components/terminal/DrawingToolbar";
import { LifecycleMonitor } from "@/components/terminal/LifecycleMonitor";
import { PaperExecutionMonitor } from "@/components/terminal/PaperExecutionMonitor";
import { useWebSocket } from "@/hooks/useWebSocket";
import { ShieldAlert, Terminal, Layers } from "lucide-react";

export default function TerminalPage() {
  const [symbol] = useState<string>("XAUUSD");
  const [timeframe, setTimeframe] = useState<Timeframe>("M5");
  const [isSavingDrawings, setIsSavingDrawings] = useState<boolean>(false);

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

  // 6. Fetch User Drawings
  const { data: drawingsData, refetch: refetchDrawings } = useQuery({
    queryKey: ["drawings", symbol, timeframe],
    queryFn: () => fetchDrawings(symbol, timeframe),
  });

  // 7. Fetch Forward Market Feed Health
  const { data: forwardHealth } = useQuery({
    queryKey: ["forwardFeedHealth"],
    queryFn: () => fetchForwardFeedHealth(),
    refetchInterval: 5000,
  });

  const drawings = drawingsData?.drawings || [];

  const handleAddDrawing = async (item: DrawingItem) => {
    setIsSavingDrawings(true);
    try {
      const updated = [...drawings, item];
      await saveDrawings(symbol, timeframe, updated);
      refetchDrawings();
    } catch (err) {
      console.error("Failed to save drawing:", err);
    } finally {
      setIsSavingDrawings(false);
    }
  };

  const handleClearDrawings = async () => {
    setIsSavingDrawings(true);
    try {
      await clearDrawings(symbol, timeframe);
      refetchDrawings();
    } catch (err) {
      console.error("Failed to clear drawings:", err);
    } finally {
      setIsSavingDrawings(false);
    }
  };

  // Determine authoritative display price and provenance without inventing disconnected quotes
  const latestCandleClose = candles.length > 0 ? candles[candles.length - 1].close : undefined;
  const isFeedOffline = forwardHealth?.state === "DISCONNECTED";
  const currentPrice = (!isFeedOffline && quote?.is_live && quote?.last_price)
    ? quote.last_price
    : (latestCandleClose ?? quote?.last_price ?? 2650.0);

  const quoteProvenance = (!isFeedOffline && quote?.is_live && quote?.provenance === "LIVE_SOURCE")
    ? "LIVE_SOURCE"
    : (candles.some((c) => c.data_source === "DISPLAY_ONLY" || c.provenance === "DISPLAY_ONLY")
        ? "DISPLAY_ONLY"
        : (forwardHealth?.provenance || "LOCAL_SIMULATION"));

  return (
    <div className="min-h-screen bg-background text-slate-200 flex flex-col font-sans">
      {/* Top Terminal Header */}
      <TerminalHeader
        symbol={symbol}
        timeframe={timeframe}
        onTimeframeChange={setTimeframe}
        quote={quote}
        isLoadingQuote={isLoadingQuote}
        wsStatus={wsStatus}
        feedHealth={forwardHealth}
        provenance={quoteProvenance}
      />

      {/* Main Grid Content */}
      <main className="flex-1 p-3 flex flex-col gap-3 max-w-[1920px] mx-auto w-full">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
          {/* Left Column (Chart & Risk Calculator): 8 cols on large screens */}
          <section className="lg:col-span-8 flex flex-col gap-3">
            {/* Drawing Annotation Toolbar */}
            <div className="relative">
              <DrawingToolbar
                symbol={symbol}
                timeframe={timeframe}
                drawings={drawings}
                onAddDrawing={handleAddDrawing}
                onClearDrawings={handleClearDrawings}
                isSaving={isSavingDrawings}
              />
            </div>

            {/* Interactive Lightweight Chart Container */}
            <div className="flex-1 min-h-[440px] flex flex-col">
              <ChartContainer
                candles={candles}
                isLoading={isLoadingCandles}
                timeframe={timeframe}
                symbol={symbol}
                decisionCandidate={decisionCandidate}
                drawings={drawings}
              />
            </div>

            {/* Interactive Risk & Position Sizing Calculator (Non-executing preview) */}
            <RiskSizingCalculator currentPrice={currentPrice} symbol={symbol} />
          </section>

          {/* Right Column (HUDs & Matrices): 4 cols on large screens */}
          <aside className="lg:col-span-4 flex flex-col gap-3">
            {/* Phase 5 Pre-Trade Decision Synthesizer HUD */}
            <DecisionHUD
              candidate={decisionCandidate}
              isLoading={isLoadingDecision}
            />

            {/* Multi-Timeframe & 3D Regime Alignment Matrix */}
            <RegimeMTFMatrix
              data={regimeMTF}
              isLoading={isLoadingRegime}
            />

            {/* Macroeconomic News Blackout & Spread Surge HUD */}
            <NewsMarketQualityHUD
              data={newsStatus}
              isLoading={isLoadingNews}
            />
          </aside>
        </div>

        {/* Phase 8: Realistic Local Paper Execution Monitor */}
        <section className="w-full">
          <PaperExecutionMonitor lastWsEvent={lastEvent} />
        </section>

        {/* Phase 7: Persistent Signal Lifecycle Monitor */}
        <section className="w-full">
          <LifecycleMonitor lastWsEvent={lastEvent} />
        </section>
      </main>

      {/* Institutional Audit Footer */}
      <footer className="border-t border-surfaceBorder bg-surface px-4 py-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500 font-mono">
        <div className="flex items-center gap-2">
          <Terminal className="w-3.5 h-3.5 text-gold" />
          <span>XAU/USD QUANT PLATFORM · PHASE 6 FRONTEND TERMINAL</span>
          <span className="text-slate-600">|</span>
          <span>BRANCH: main</span>
        </div>

        <div className="flex items-center gap-3">
          <span className="text-amber-400">
            INCIDENT CLASSIFICATION: ACCESS BOUNDARY BREACHED, DOWNSTREAM USE NOT ESTABLISHED
          </span>
          <span className="text-slate-600">|</span>
          <span className="text-slate-400">
            LIVE_TRADING_ENABLED=false · TRADING_MODE=paper
          </span>
        </div>
      </footer>
    </div>
  );
}
