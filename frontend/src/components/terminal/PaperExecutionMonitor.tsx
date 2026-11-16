"use client";

import React, { useState, useEffect, useCallback } from "react";
import {
  PaperOrderData,
  SimulatedPositionData,
  ExecutionAnalyticsData,
  ReconciliationData,
  RealtimeEventEnvelope,
} from "@/lib/types";
import {
  fetchPaperOrders,
  fetchPaperPositions,
  fetchExecutionAnalytics,
  triggerReconciliation,
  cancelPaperOrder,
} from "@/lib/api";
import { formatPrice } from "@/lib/chart-utils";
import {
  Activity,
  CheckCircle,
  XCircle,
  AlertTriangle,
  RefreshCw,
  Clock,
  DollarSign,
  TrendingUp,
  TrendingDown,
  Shield,
  Layers,
  FileCheck,
} from "lucide-react";

interface PaperExecutionMonitorProps {
  token?: string;
  lastWsEvent?: RealtimeEventEnvelope | null;
}

export function PaperExecutionMonitor({ token, lastWsEvent }: PaperExecutionMonitorProps) {
  const [orders, setOrders] = useState<PaperOrderData[]>([]);
  const [positions, setPositions] = useState<SimulatedPositionData[]>([]);
  const [analytics, setAnalytics] = useState<ExecutionAnalyticsData | null>(null);
  const [reconciliation, setReconciliation] = useState<ReconciliationData | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isReconciling, setIsReconciling] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"POSITIONS" | "ORDERS" | "ANALYTICS">("POSITIONS");

  const loadData = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);
      const [ordersData, posData, analyticsData] = await Promise.all([
        fetchPaperOrders(undefined, undefined, 50, token).catch(() => []),
        fetchPaperPositions(undefined, "OPEN", token).catch(() => []),
        fetchExecutionAnalytics(token).catch(() => null),
      ]);
      setOrders(ordersData);
      setPositions(posData);
      setAnalytics(analyticsData);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load execution data");
    } finally {
      setIsLoading(false);
    }
  }, [token]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Reactive updates on WebSocket execution events
  useEffect(() => {
    if (!lastWsEvent) return;
    const evtType = lastWsEvent.event_type;
    if (
      evtType.startsWith("order.") ||
      evtType.startsWith("position.") ||
      evtType.startsWith("fill.") ||
      evtType.startsWith("ledger.")
    ) {
      loadData();
    }
  }, [lastWsEvent, loadData]);

  const handleReconcile = async () => {
    try {
      setIsReconciling(true);
      const res = await triggerReconciliation(true, token);
      setReconciliation(res);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Reconciliation failed");
    } finally {
      setIsReconciling(false);
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    try {
      await cancelPaperOrder(orderId, "USER_CANCELLED", token);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to cancel order");
    }
  };

  const netPnL = analytics?.net_realized_pnl ?? 0;
  const isProfitable = netPnL >= 0;

  return (
    <div className="flex flex-col h-full bg-[#1e222d] border border-gray-800 rounded-lg overflow-hidden text-xs text-gray-200">
      {/* Top Banner: Mandatory Safety Notice */}
      <div className="bg-amber-950/60 border-b border-amber-800/60 px-3 py-1.5 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Shield className="w-3.5 h-3.5 text-amber-400" />
          <span className="font-semibold text-amber-300 tracking-wide">
            LOCAL PAPER SIMULATION ONLY
          </span>
          <span className="text-gray-400 text-[10px]">
            (Zero live broker connections · Internal SQLite / PostgreSQL only)
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={handleReconcile}
            disabled={isReconciling}
            className="flex items-center gap-1 bg-gray-800 hover:bg-gray-700 text-gray-300 px-2 py-0.5 rounded border border-gray-700 text-[10px] transition-colors disabled:opacity-50"
          >
            <FileCheck className={`w-3 h-3 ${isReconciling ? "animate-spin text-amber-400" : "text-emerald-400"}`} />
            {isReconciling ? "Reconciling..." : "Reconcile Ledger"}
          </button>
          <button
            onClick={loadData}
            disabled={isLoading}
            className="p-1 hover:bg-gray-800 rounded text-gray-400 hover:text-gray-200 transition-colors"
            title="Refresh"
          >
            <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Account Metric Strip */}
      <div className="grid grid-cols-4 gap-2 p-2 bg-[#171b26] border-b border-gray-800">
        <div className="bg-[#1e222d] p-2 rounded border border-gray-800/80">
          <div className="text-[10px] text-gray-400 flex items-center gap-1">
            <DollarSign className="w-3 h-3 text-gray-400" />
            Net Realized PnL
          </div>
          <div className={`text-sm font-bold mt-0.5 ${isProfitable ? "text-emerald-400" : "text-rose-400"}`}>
            {isProfitable ? "+" : ""}${netPnL.toFixed(2)}
          </div>
        </div>

        <div className="bg-[#1e222d] p-2 rounded border border-gray-800/80">
          <div className="text-[10px] text-gray-400 flex items-center gap-1">
            <TrendingUp className="w-3 h-3 text-cyan-400" />
            Win Rate / Fills
          </div>
          <div className="text-sm font-bold text-gray-100 mt-0.5">
            {((analytics?.win_rate ?? 0) * 100).toFixed(1)}%
            <span className="text-[10px] text-gray-400 font-normal ml-1">
              ({analytics?.winning_trades ?? 0}W / {analytics?.losing_trades ?? 0}L)
            </span>
          </div>
        </div>

        <div className="bg-[#1e222d] p-2 rounded border border-gray-800/80">
          <div className="text-[10px] text-gray-400 flex items-center gap-1">
            <Clock className="w-3 h-3 text-amber-400" />
            Avg Latency
          </div>
          <div className="text-sm font-bold text-gray-100 mt-0.5">
            {(analytics?.average_simulated_latency_ms ?? 100).toFixed(0)} ms
          </div>
        </div>

        <div className="bg-[#1e222d] p-2 rounded border border-gray-800/80">
          <div className="text-[10px] text-gray-400 flex items-center gap-1">
            <Layers className="w-3 h-3 text-purple-400" />
            Fill Ratio
          </div>
          <div className="text-sm font-bold text-gray-100 mt-0.5">
            {((analytics?.fill_ratio ?? 0) * 100).toFixed(1)}%
          </div>
        </div>
      </div>

      {/* Reconciliation Alert Banner if discrepancies exist */}
      {reconciliation && !reconciliation.is_reconciled && (
        <div className="bg-rose-950/80 border-b border-rose-800 px-3 py-1.5 flex items-center gap-2 text-rose-300">
          <AlertTriangle className="w-4 h-4 text-rose-400 flex-shrink-0" />
          <span>
            DISCREPANCY DETECTED: {reconciliation.discrepancies.length} accounting mismatch(es) found! Risk engine halted.
          </span>
        </div>
      )}

      {/* Tabs */}
      <div className="flex border-b border-gray-800 bg-[#171b26] px-2 pt-1 gap-1">
        <button
          onClick={() => setActiveTab("POSITIONS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs transition-colors ${
            activeTab === "POSITIONS"
              ? "bg-[#1e222d] text-amber-400 border-t-2 border-amber-400"
              : "text-gray-400 hover:text-gray-200"
          }`}
        >
          Open Positions ({positions.length})
        </button>
        <button
          onClick={() => setActiveTab("ORDERS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs transition-colors ${
            activeTab === "ORDERS"
              ? "bg-[#1e222d] text-amber-400 border-t-2 border-amber-400"
              : "text-gray-400 hover:text-gray-200"
          }`}
        >
          Order Blotter ({orders.length})
        </button>
        <button
          onClick={() => setActiveTab("ANALYTICS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs transition-colors ${
            activeTab === "ANALYTICS"
              ? "bg-[#1e222d] text-amber-400 border-t-2 border-amber-400"
              : "text-gray-400 hover:text-gray-200"
          }`}
        >
          Execution Quality
        </button>
      </div>

      {/* Tab Content */}
      <div className="flex-1 overflow-auto p-2">
        {error && (
          <div className="mb-2 p-2 bg-rose-950/60 border border-rose-800 rounded text-rose-300 text-xs">
            {error}
          </div>
        )}

        {activeTab === "POSITIONS" && (
          <div>
            {positions.length === 0 ? (
              <div className="text-center py-8 text-gray-500">
                No open simulated positions.
              </div>
            ) : (
              <div className="space-y-1.5">
                {positions.map((pos) => (
                  <div
                    key={pos.id}
                    className="p-2 bg-[#171b26] rounded border border-gray-800 flex items-center justify-between"
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                          pos.side === "BUY"
                            ? "bg-emerald-950 text-emerald-400 border border-emerald-800"
                            : "bg-rose-950 text-rose-400 border border-rose-800"
                        }`}
                      >
                        {pos.side}
                      </span>
                      <span className="font-semibold text-gray-200">{pos.symbol}</span>
                      <span className="text-gray-400 text-[11px]">
                        {pos.remaining_volume.toFixed(2)} lots @ {formatPrice(pos.volume_weighted_entry_price)}
                      </span>
                    </div>

                    <div className="flex items-center gap-4 text-[11px]">
                      <div>
                        <span className="text-gray-500 mr-1">SL:</span>
                        <span className="text-rose-400">{formatPrice(pos.current_stop_loss)}</span>
                      </div>
                      {pos.current_take_profit && (
                        <div>
                          <span className="text-gray-500 mr-1">TP:</span>
                          <span className="text-emerald-400">{formatPrice(pos.current_take_profit)}</span>
                        </div>
                      )}
                      <div>
                        <span className="text-gray-500 mr-1">Risk:</span>
                        <span className="text-gray-300">${pos.total_committed_risk.toFixed(2)}</span>
                      </div>
                      <span className="px-1.5 py-0.5 bg-cyan-950 text-cyan-400 rounded text-[10px] border border-cyan-800">
                        {pos.status}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "ORDERS" && (
          <div>
            {orders.length === 0 ? (
              <div className="text-center py-8 text-gray-500">
                No paper orders recorded.
              </div>
            ) : (
              <div className="space-y-1.5">
                {orders.map((ord) => (
                  <div
                    key={ord.id}
                    className="p-2 bg-[#171b26] rounded border border-gray-800 flex items-center justify-between"
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                          ord.side === "BUY"
                            ? "bg-emerald-950 text-emerald-400 border border-emerald-800"
                            : "bg-rose-950 text-rose-400 border border-rose-800"
                        }`}
                      >
                        {ord.side}
                      </span>
                      <span className="font-semibold text-gray-200">{ord.symbol}</span>
                      <span className="text-gray-400 text-[11px]">
                        {ord.filled_volume.toFixed(2)} / {ord.requested_volume.toFixed(2)} lots
                      </span>
                    </div>

                    <div className="flex items-center gap-3 text-[11px]">
                      <div>
                        <span className="text-gray-500 mr-1">Target:</span>
                        <span className="text-gray-300">{formatPrice(ord.entry_price_target)}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 mr-1">Latency:</span>
                        <span className="text-amber-400">
                          {ord.simulated_latency_ms ? `${ord.simulated_latency_ms.toFixed(0)}ms` : "—"}
                        </span>
                      </div>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] border ${
                          ord.status === "FILLED"
                            ? "bg-emerald-950 text-emerald-400 border-emerald-800"
                            : ord.status === "PARTIALLY_FILLED"
                            ? "bg-blue-950 text-blue-400 border-blue-800"
                            : ord.status === "CANCELLED" || ord.status === "EXPIRED"
                            ? "bg-gray-800 text-gray-400 border-gray-700"
                            : "bg-amber-950 text-amber-400 border-amber-800"
                        }`}
                      >
                        {ord.status}
                      </span>
                      {["PENDING_RESERVATION", "RESERVED", "SUBMITTED"].includes(ord.status) && (
                        <button
                          onClick={() => handleCancelOrder(ord.id)}
                          className="px-1.5 py-0.5 bg-rose-950 hover:bg-rose-900 text-rose-300 rounded text-[10px] border border-rose-800 transition-colors"
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "ANALYTICS" && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              <div className="p-2.5 bg-[#171b26] rounded border border-gray-800 space-y-1">
                <div className="text-gray-400 font-semibold mb-1">Execution Quality & Latency</div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Average Simulated Latency:</span>
                  <span className="text-gray-200">{(analytics?.average_simulated_latency_ms ?? 100).toFixed(1)} ms</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Fill Completion Ratio:</span>
                  <span className="text-gray-200">{((analytics?.fill_ratio ?? 0) * 100).toFixed(1)}%</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Total Commissions Paid:</span>
                  <span className="text-gray-200">${(analytics?.total_commissions ?? 0).toFixed(2)}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Max Peak Drawdown:</span>
                  <span className="text-rose-400">${(analytics?.max_drawdown_usd ?? 0).toFixed(2)}</span>
                </div>
              </div>

              <div className="p-2.5 bg-[#171b26] rounded border border-gray-800 space-y-1">
                <div className="text-gray-400 font-semibold mb-1">Order Counts & Status</div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Total Paper Orders:</span>
                  <span className="text-gray-200">{analytics?.total_orders ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Fully Filled Orders:</span>
                  <span className="text-emerald-400">{analytics?.filled_orders ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Partially Filled Orders:</span>
                  <span className="text-cyan-400">{analytics?.partially_filled_orders ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Cancelled / Expired:</span>
                  <span className="text-gray-400">{analytics?.cancelled_orders ?? 0}</span>
                </div>
              </div>
            </div>

            <div className="p-2 bg-[#171b26] rounded border border-gray-800 text-[11px] text-gray-400">
              <span className="font-semibold text-gray-300 mr-1">Risk-Adjusted Performance:</span>
              <span>{String(analytics?.risk_adjusted_performance ?? "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS")}</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
