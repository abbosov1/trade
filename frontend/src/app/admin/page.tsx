"use client";

import React, { useState } from "react";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { AdminControlPlane } from "@/components/terminal/AdminControlPlane";
import { useWebSocket } from "@/hooks/useWebSocket";
import { Timeframe } from "@/lib/types";
import { Terminal } from "lucide-react";

export default function AdminPage() {
  const [symbol] = useState<string>("XAUUSD");
  const [timeframe, setTimeframe] = useState<Timeframe>("M5");

  const { status: wsStatus } = useWebSocket({
    initialTopics: ["admin", "risk", "news"],
  });

  return (
    <div className="min-h-screen bg-background text-slate-200 flex flex-col font-sans">
      {/* Top Header */}
      <TerminalHeader
        symbol={symbol}
        timeframe={timeframe}
        onTimeframeChange={setTimeframe}
        wsStatus={wsStatus}
        isAdminView={true}
      />

      {/* Main Admin Content */}
      <main className="flex-1 p-4 max-w-[1920px] mx-auto w-full">
        <AdminControlPlane />
      </main>

      {/* Institutional Audit Footer */}
      <footer className="border-t border-surfaceBorder bg-surface px-4 py-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500 font-mono">
        <div className="flex items-center gap-2">
          <Terminal className="w-3.5 h-3.5 text-gold" />
          <span>XAU/USD QUANT PLATFORM · PHASE 7 ADMIN CONTROL PLANE</span>
          <span className="text-slate-600">|</span>
          <span>ROLE: ADMIN / AUDITOR</span>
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
