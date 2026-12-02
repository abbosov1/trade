"use client";

import React, { useState } from "react";
import {
  ChevronUp,
  ChevronDown,
  Maximize2,
  Minimize2,
  Clock,
  Layers,
  Zap,
  Briefcase,
  Scale,
} from "lucide-react";
import { TradeDecisionCandidate, RegimeMTFData, NewsBlackoutStatus, QuoteData } from "@/lib/types";
import { DecisionHUD } from "./DecisionHUD";
import { RegimeMTFMatrix } from "./RegimeMTFMatrix";
import { NewsMarketQualityHUD } from "./NewsMarketQualityHUD";
import { RiskSizingCalculator } from "./RiskSizingCalculator";
import { PaperExecutionMonitor } from "./PaperExecutionMonitor";
import { LifecycleMonitor } from "./LifecycleMonitor";

export type BottomWorkspaceTab =
  | "execution"
  | "risk"
  | "decisions"
  | "macro"
  | "lifecycle";

interface BottomWorkspaceProps {
  isOpen: boolean;
  onToggle: () => void;
  currentPrice: number;
  symbol: string;
  quote?: QuoteData;
  decisionCandidate?: TradeDecisionCandidate;
  isLoadingDecision?: boolean;
  regimeMTF?: RegimeMTFData;
  isLoadingRegime?: boolean;
  newsStatus?: NewsBlackoutStatus;
  isLoadingNews?: boolean;
  lastWsEvent?: any;
  height?: number;
  onResizeStart?: (e: React.PointerEvent) => void;
}

export function BottomWorkspace({
  isOpen,
  onToggle,
  currentPrice,
  symbol,
  quote,
  decisionCandidate,
  isLoadingDecision,
  regimeMTF,
  isLoadingRegime,
  newsStatus,
  isLoadingNews,
  lastWsEvent,
  height = 255,
  onResizeStart,
}: BottomWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<BottomWorkspaceTab>("execution");
  const [isExpanded, setIsExpanded] = useState<boolean>(false);

  const tabs: {
    key: BottomWorkspaceTab;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
  }[] = [
    { key: "execution", label: "Paper Execution", icon: Briefcase },
    { key: "risk", label: "Risk & Sizer", icon: Scale },
    { key: "decisions", label: "Decisions & Regimes", icon: Layers },
    { key: "macro", label: "Macro & News", icon: Zap },
    { key: "lifecycle", label: "Signal Lifecycle", icon: Clock },
  ];

  if (!isOpen) {
    return (
      <div className="border-t border-surfaceBorder bg-terminal-subtle/95 px-3 py-1 flex items-center justify-between text-xs select-none z-20 shrink-0">
        <div className="flex items-center gap-2 overflow-x-auto">
          <button
            onClick={onToggle}
            className="flex items-center gap-1.5 px-2.5 py-1 rounded bg-surfaceHover border border-surfaceBorder text-slate-200 hover:text-white transition-colors whitespace-nowrap shrink-0"
          >
            <ChevronUp className="w-3.5 h-3.5 text-cyanAccent" />
            <span className="font-mono text-[11px] font-semibold">Terminal Workspace</span>
          </button>
          <span className="hidden md:inline text-[10px] text-slate-500 font-mono whitespace-nowrap">
            Execution · Risk Sizer · Decisions · Macro · Lifecycle
          </span>
        </div>

        <div className="flex items-center gap-1.5 text-[10px] text-slate-400 font-mono whitespace-nowrap shrink-0">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
          <span>PAPER MODE</span>
        </div>
      </div>
    );
  }

  return (
    <div
      style={{ height: isExpanded ? "440px" : `${height}px` }}
      className="relative border-t border-surfaceBorder bg-terminal-subtle/95 backdrop-blur-md flex flex-col select-none z-20 shrink-0"
    >
      {/* Top-Edge Vertical Drag Resize Handle */}
      {onResizeStart && !isExpanded && (
        <div
          onPointerDown={onResizeStart}
          className="absolute inset-x-0 -top-1 h-2 cursor-row-resize hover:bg-cyanAccent/40 active:bg-cyanAccent/60 transition-colors z-30"
          title="Drag to resize bottom workspace"
          aria-label="Resize bottom panel"
          data-testid="bottom-drawer-resizer"
        />
      )}
      {/* Drawer Tab Header Bar */}
      <div className="flex items-center justify-between px-2.5 py-1 border-b border-surfaceBorder bg-background/60 gap-2 shrink-0">
        <div className="flex items-center gap-1 overflow-x-auto min-w-0">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                onClick={() => setActiveTab(tab.key)}
                className={`flex items-center gap-1.5 px-2.5 py-1 rounded text-[11px] font-mono transition-colors whitespace-nowrap shrink-0 ${
                  isActive
                    ? "bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/40 font-semibold"
                    : "text-slate-400 hover:text-slate-200 hover:bg-surfaceHover border border-transparent"
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={() => setIsExpanded(!isExpanded)}
            className="p-1 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors"
            title={isExpanded ? "Restore Height" : "Maximize Drawer"}
            aria-label={isExpanded ? "Restore Drawer Height" : "Maximize Drawer"}
          >
            {isExpanded ? (
              <Minimize2 className="w-3.5 h-3.5" />
            ) : (
              <Maximize2 className="w-3.5 h-3.5" />
            )}
          </button>
          <button
            onClick={onToggle}
            className="p-1 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors"
            title="Collapse Drawer"
            aria-label="Collapse Drawer"
          >
            <ChevronDown className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Drawer Content Body */}
      <div className="flex-1 overflow-y-auto p-2.5 min-h-0">
        {activeTab === "execution" && (
          <div className="w-full">
            <PaperExecutionMonitor
              lastWsEvent={lastWsEvent}
              currentPrice={currentPrice}
              quote={quote}
              symbol={symbol}
            />
          </div>
        )}

        {activeTab === "risk" && (
          <div className="max-w-4xl mx-auto w-full">
            <RiskSizingCalculator currentPrice={currentPrice} symbol={symbol} />
          </div>
        )}

        {activeTab === "decisions" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 max-w-6xl mx-auto w-full">
            <DecisionHUD candidate={decisionCandidate} isLoading={isLoadingDecision} />
            <RegimeMTFMatrix data={regimeMTF} isLoading={isLoadingRegime} />
          </div>
        )}

        {activeTab === "macro" && (
          <div className="max-w-4xl mx-auto w-full">
            <NewsMarketQualityHUD data={newsStatus} isLoading={isLoadingNews} />
          </div>
        )}

        {activeTab === "lifecycle" && (
          <div className="w-full">
            <LifecycleMonitor lastWsEvent={lastWsEvent} />
          </div>
        )}
      </div>
    </div>
  );
}
