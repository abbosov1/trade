"use client";

import React, { useState, useEffect, useCallback } from "react";
import { SignalLifecycleData, SignalLifecycleEventData, LifecycleState, RealtimeEventEnvelope } from "@/lib/types";
import { fetchLifecycles, fetchLifecycleEvents } from "@/lib/api";
import { formatPrice } from "@/lib/chart-utils";
import { useTimezone } from "@/context/TimezoneContext";
import { formatInTimezone } from "@/lib/timezone";
import { Activity, CheckCircle, XCircle, AlertCircle, RefreshCw, Clock, Radio, ChevronRight, ChevronDown } from "lucide-react";

interface LifecycleMonitorProps {
  token?: string;
  lastWsEvent?: RealtimeEventEnvelope | null;
}

const FILTER_STATES: (LifecycleState | "ALL")[] = [
  "ALL",
  "PENDING",
  "ACTIVE",
  "HIT_TP",
  "HIT_SL",
  "EXPIRED",
  "CANCELLED",
];

export function LifecycleMonitor({ token, lastWsEvent }: LifecycleMonitorProps) {
  const { timezone } = useTimezone();
  const [lifecycles, setLifecycles] = useState<SignalLifecycleData[]>([]);
  const [selectedFilter, setSelectedFilter] = useState<LifecycleState | "ALL">("ALL");
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [eventsMap, setEventsMap] = useState<Record<string, SignalLifecycleEventData[]>>({});
  const [loadingEventsId, setLoadingEventsId] = useState<string | null>(null);

  const loadLifecycles = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);
      const filterArg = selectedFilter === "ALL" ? undefined : selectedFilter;
      const data = await fetchLifecycles(filterArg, undefined, 50, token);
      setLifecycles(data);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load signal lifecycles");
    } finally {
      setIsLoading(false);
    }
  }, [selectedFilter, token]);

  useEffect(() => {
    loadLifecycles();
  }, [loadLifecycles]);

  // Update on WebSocket lifecycle events
  useEffect(() => {
    if (!lastWsEvent) return;
    if (
      lastWsEvent.event_type === "lifecycle:created" ||
      lastWsEvent.event_type === "lifecycle:transition" ||
      lastWsEvent.event_type === "lifecycle:quote_updated"
    ) {
      loadLifecycles();
    }
  }, [lastWsEvent, loadLifecycles]);

  const toggleExpand = async (id: string) => {
    if (expandedId === id) {
      setExpandedId(null);
      return;
    }
    setExpandedId(id);
    if (!eventsMap[id]) {
      try {
        setLoadingEventsId(id);
        const events = await fetchLifecycleEvents(id, token);
        setEventsMap((prev) => ({ ...prev, [id]: events }));
      } catch (err: unknown) {
        console.error("Failed to load events for lifecycle", id, err);
      } finally {
        setLoadingEventsId(null);
      }
    }
  };

  const getStateBadge = (state: LifecycleState) => {
    switch (state) {
      case "PENDING":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-950/60 text-amber-300 border border-amber-800/60">
            <Clock className="w-3 h-3" /> PENDING
          </span>
        );
      case "ACTIVE":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-cyan-950/60 text-cyan-300 border border-cyan-800/60 animate-pulse">
            <Radio className="w-3 h-3" /> ACTIVE
          </span>
        );
      case "HIT_TP":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-950/60 text-emerald-300 border border-emerald-800/60">
            <CheckCircle className="w-3 h-3" /> HIT TP
          </span>
        );
      case "HIT_SL":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-rose-950/60 text-rose-300 border border-rose-800/60">
            <XCircle className="w-3 h-3" /> HIT SL
          </span>
        );
      case "EXPIRED":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-800 text-slate-300 border border-slate-700">
            <Clock className="w-3 h-3" /> EXPIRED
          </span>
        );
      case "CANCELLED":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-neutral-900 text-neutral-400 border border-neutral-700">
            <AlertCircle className="w-3 h-3" /> CANCELLED
          </span>
        );
    }
  };

  return (
    <div className="bg-surface rounded border border-surfaceBorder p-4 flex flex-col gap-3 text-xs">
      {/* Title & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surfaceBorder/60 pb-3">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-200 uppercase tracking-wide">
            Signal Lifecycle Monitor
          </span>
          <span className="px-2 py-0.5 rounded bg-amber-950/50 border border-amber-800/50 text-amber-300 text-[10px] font-medium">
            LOCAL SIMULATION ONLY
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={loadLifecycles}
            disabled={isLoading}
            className="flex items-center gap-1 px-2.5 py-1 rounded border border-surfaceBorder bg-background hover:bg-surfaceHover text-slate-300 transition-colors"
            title="Refresh Lifecycles"
          >
            <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin" : ""}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* State Filter Buttons */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-slate-500 text-[11px] mr-1">Filter:</span>
        {FILTER_STATES.map((state) => (
          <button
            key={state}
            onClick={() => setSelectedFilter(state)}
            className={`px-2 py-0.5 rounded text-[11px] font-medium transition-colors ${
              selectedFilter === state
                ? "bg-gold text-black font-semibold"
                : "border border-surfaceBorder bg-background text-slate-400 hover:text-slate-200 hover:bg-surfaceHover"
            }`}
          >
            {state}
          </button>
        ))}
      </div>

      {/* Disclaimers */}
      <div className="text-[11px] text-slate-400 bg-background/60 p-2 rounded border border-surfaceBorder/40">
        All pre-trade candidates are monitored purely within institutional local simulation. No broker orders are submitted, and positions exist exclusively in memory and the database audit ledger.
      </div>

      {/* Error display */}
      {error && (
        <div className="p-2 rounded bg-rose-950/40 border border-rose-800/60 text-rose-300 flex items-center gap-1.5 text-[11px]">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Lifecycles Table */}
      <div className="overflow-x-auto rounded border border-surfaceBorder">
        <table className="w-full text-left border-collapse text-[11px]">
          <thead>
            <tr className="bg-background border-b border-surfaceBorder text-slate-400">
              <th className="p-2 w-6"></th>
              <th className="p-2">Status</th>
              <th className="p-2">Symbol</th>
              <th className="p-2">Direction</th>
              <th className="p-2">Volume</th>
              <th className="p-2">Entry Ref</th>
              <th className="p-2">TP / SL</th>
              <th className="p-2">P&L ($)</th>
              <th className="p-2">Resolution</th>
              <th className="p-2">Created</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-surfaceBorder/60 font-mono">
            {lifecycles.length === 0 ? (
              <tr>
                <td colSpan={10} className="p-6 text-center text-slate-500 font-sans">
                  {isLoading ? "Loading simulated lifecycles..." : "No signal lifecycles matching filter."}
                </td>
              </tr>
            ) : (
              lifecycles.map((item) => {
                const isExpanded = expandedId === item.id;
                const events = eventsMap[item.id] || [];
                const isBuy = item.direction === "BUY";
                return (
                  <React.Fragment key={item.id}>
                    <tr
                      onClick={() => toggleExpand(item.id)}
                      className="hover:bg-surfaceHover/50 cursor-pointer transition-colors"
                    >
                      <td className="p-2 text-slate-500">
                        {isExpanded ? (
                          <ChevronDown className="w-3.5 h-3.5 text-gold" />
                        ) : (
                          <ChevronRight className="w-3.5 h-3.5" />
                        )}
                      </td>
                      <td className="p-2">{getStateBadge(item.lifecycle_state)}</td>
                      <td className="p-2 font-sans font-medium text-slate-300">{item.symbol}</td>
                      <td className="p-2 font-bold">
                        <span className={isBuy ? "text-tradeGreen" : "text-tradeRed"}>
                          {item.direction}
                        </span>
                      </td>
                      <td className="p-2 text-slate-300">{item.volume_lots.toFixed(2)} lots</td>
                      <td className="p-2 text-slate-200">{formatPrice(item.entry_reference_price)}</td>
                      <td className="p-2 text-slate-400">
                        <span className="text-tradeGreen">{formatPrice(item.take_profit_price)}</span>
                        <span className="text-slate-600 mx-1">/</span>
                        <span className="text-tradeRed">{formatPrice(item.stop_loss_price)}</span>
                      </td>
                      <td className="p-2 font-semibold">
                        {item.simulated_pnl_usd !== null && item.simulated_pnl_usd !== undefined ? (
                          <span
                            className={
                              item.simulated_pnl_usd > 0
                                ? "text-tradeGreen"
                                : item.simulated_pnl_usd < 0
                                ? "text-tradeRed"
                                : "text-slate-400"
                            }
                          >
                            {item.simulated_pnl_usd >= 0 ? "+" : ""}${item.simulated_pnl_usd.toFixed(2)}
                          </span>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                      </td>
                      <td className="p-2 font-sans text-slate-400 text-[10px]">
                        {item.resolution_method || "PENDING_EXECUTION"}
                      </td>
                      <td className="p-2 text-slate-500 text-[10px]">
                        {formatInTimezone(item.created_at, timezone, {
                          includeDate: false,
                          includeSeconds: true,
                          includeTz: true,
                        })}
                      </td>
                    </tr>

                    {/* Expanded Event Timeline */}
                    {isExpanded && (
                      <tr className="bg-background/80 font-sans">
                        <td colSpan={10} className="p-3 border-y border-surfaceBorder/80">
                          <div className="flex flex-col gap-2">
                            <div className="flex items-center justify-between">
                              <span className="font-semibold text-xs text-slate-300">
                                Lifecycle State Transitions (Audit Trail)
                              </span>
                              <span className="text-[10px] text-slate-500 font-mono">
                                ID: {item.id}
                              </span>
                            </div>

                            {loadingEventsId === item.id ? (
                              <div className="flex items-center gap-1.5 text-slate-500 text-xs py-2">
                                <Activity className="w-3.5 h-3.5 animate-spin" />
                                <span>Loading state transitions...</span>
                              </div>
                            ) : events.length === 0 ? (
                              <div className="text-xs text-slate-500 py-1">
                                No event records logged yet for this lifecycle candidate.
                              </div>
                            ) : (
                              <div className="space-y-1.5 mt-1 font-mono text-[11px]">
                                {events.map((ev) => (
                                  <div
                                    key={ev.id}
                                    className="p-2 rounded bg-surface border border-surfaceBorder flex flex-wrap items-center justify-between gap-2"
                                  >
                                    <div className="flex items-center gap-2">
                                      <span className="text-slate-400">{ev.from_state}</span>
                                      <span className="text-gold">→</span>
                                      <span className="font-semibold text-slate-200">{ev.to_state}</span>
                                      <span className="text-slate-500 text-[10px]">
                                        at price: {formatPrice(ev.market_price)}
                                      </span>
                                    </div>
                                    <div className="flex items-center gap-2 text-[10px]">
                                      <span className="text-slate-400">
                                        Trigger: {ev.trigger_reason} ({ev.resolution_method})
                                      </span>
                                      <span className="text-slate-500 font-mono text-[9px]">
                                        {formatInTimezone(ev.created_at, timezone, {
                                          includeDate: false,
                                          includeSeconds: true,
                                          includeTz: true,
                                        })}
                                      </span>
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
