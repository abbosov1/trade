"use client";

import React, { useState, useEffect, useCallback } from "react";
import {
  PaperOrderData,
  SimulatedPositionData,
  ExecutionAnalyticsData,
  ReconciliationData,
  RealtimeEventEnvelope,
  TradeSettlementData,
  PaperFlattenAuditData,
  EmergencyFlattenResponse,
  QuoteData,
} from "@/lib/types";
import * as api from "@/lib/api";
import { formatPrice, formatUSD } from "@/lib/chart-utils";
import { formatInTimezone } from "@/lib/timezone";
import {
  AlertTriangle,
  RefreshCw,
  Clock,
  DollarSign,
  TrendingUp,
  Shield,
  Layers,
  FileCheck,
  OctagonAlert,
  Plus,
  Edit3,
  X,
  CheckCircle2,
  History,
} from "lucide-react";

interface PaperExecutionMonitorProps {
  token?: string;
  lastWsEvent?: RealtimeEventEnvelope | null;
  currentPrice?: number;
  quote?: QuoteData;
  symbol?: string;
}

export function PaperExecutionMonitor({
  token,
  lastWsEvent,
  currentPrice = 2650.0,
  quote,
  symbol = "XAUUSD",
}: PaperExecutionMonitorProps) {
  const [orders, setOrders] = useState<PaperOrderData[]>([]);
  const [positions, setPositions] = useState<SimulatedPositionData[]>([]);
  const [analytics, setAnalytics] = useState<ExecutionAnalyticsData | null>(null);
  const [reconciliation, setReconciliation] = useState<ReconciliationData | null>(null);
  const [settlements, setSettlements] = useState<TradeSettlementData[]>([]);
  const [flattenAudits, setFlattenAudits] = useState<PaperFlattenAuditData[]>([]);

  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [isReconciling, setIsReconciling] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<
    "POSITIONS" | "ORDERS" | "SETTLEMENTS" | "ANALYTICS"
  >("POSITIONS");

  // Paper Order Ticket State
  const [showOrderTicket, setShowOrderTicket] = useState<boolean>(false);
  const [ticketSide, setTicketSide] = useState<"BUY" | "SELL">("BUY");
  const [ticketType, setTicketType] = useState<"MARKET" | "LIMIT">("MARKET");
  const [ticketVolume, setTicketVolume] = useState<string>("0.10");
  const [ticketEntry, setTicketEntry] = useState<string>(
    (currentPrice > 0 ? currentPrice : 2650.0).toFixed(2)
  );
  const [ticketSL, setTicketSL] = useState<string>(
    ((currentPrice > 0 ? currentPrice : 2650.0) - 10.0).toFixed(2)
  );
  const [ticketTP, setTicketTP] = useState<string>(
    ((currentPrice > 0 ? currentPrice : 2650.0) + 20.0).toFixed(2)
  );
  const [ticketAutoFill, setTicketAutoFill] = useState<boolean>(true);
  const [isSubmittingOrder, setIsSubmittingOrder] = useState<boolean>(false);

  // Per-position inline modify SL/TP state
  const [editingPosId, setEditingPosId] = useState<string | null>(null);
  const [editSL, setEditSL] = useState<string>("");
  const [editTP, setEditTP] = useState<string>("");
  const [isMutatingPosition, setIsMutatingPosition] = useState<boolean>(false);

  // Emergency Paper Flatten-All confirmation modal state
  const [isFlattenModalOpen, setIsFlattenModalOpen] = useState<boolean>(false);
  const [flattenReason, setFlattenReason] = useState<string>(
    "Manual emergency paper flatten requested from terminal"
  );
  const [confirmFlattenChecked, setConfirmFlattenChecked] = useState<boolean>(false);
  const [flattenIdempotencyKey, setFlattenIdempotencyKey] = useState<string>("");
  const [isFlattening, setIsFlattening] = useState<boolean>(false);
  const [lastFlattenResult, setLastFlattenResult] =
    useState<EmergencyFlattenResponse | null>(null);

  const resolvedBid =
    quote && quote.bid > 0
      ? quote.bid
      : currentPrice > 0
      ? Number((currentPrice - 0.12).toFixed(2))
      : 2649.88;
  const resolvedAsk =
    quote && quote.ask > 0
      ? quote.ask
      : currentPrice > 0
      ? Number((currentPrice + 0.12).toFixed(2))
      : 2650.12;
  const resolvedQuoteSource =
    quote && quote.is_live ? quote.provenance || "LIVE_SOURCE" : "TERMINAL_REFERENCE_QUOTE";

  const loadData = useCallback(async () => {
    try {
      setIsLoading(true);
      setError(null);

      let settlementsPromise: Promise<TradeSettlementData[]> = Promise.resolve([]);
      let auditsPromise: Promise<PaperFlattenAuditData[]> = Promise.resolve([]);
      try {
        if (typeof api.fetchTradeSettlements === "function") {
          settlementsPromise = api.fetchTradeSettlements(50, token).catch(() => []);
        }
      } catch {
        settlementsPromise = Promise.resolve([]);
      }
      try {
        if (typeof api.fetchFlattenAudits === "function") {
          auditsPromise = api.fetchFlattenAudits(20, token).catch(() => []);
        }
      } catch {
        auditsPromise = Promise.resolve([]);
      }

      const [ordersData, posData, analyticsData, settlementsData, auditsData] =
        await Promise.all([
          api.fetchPaperOrders(undefined, undefined, 50, token).catch(() => []),
          api.fetchPaperPositions(undefined, "OPEN", token).catch(() => []),
          api.fetchExecutionAnalytics(token).catch(() => null),
          settlementsPromise,
          auditsPromise,
        ]);
      setOrders(ordersData);
      setPositions(posData);
      setAnalytics(analyticsData);
      setSettlements(settlementsData);
      setFlattenAudits(auditsData);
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
      evtType.startsWith("ledger.") ||
      evtType.startsWith("risk.")
    ) {
      loadData();
    }
  }, [lastWsEvent, loadData]);

  const handleReconcile = async () => {
    try {
      setIsReconciling(true);
      setError(null);
      const res = await api.triggerReconciliation(true, token);
      setReconciliation(res);
      if (res.is_reconciled) {
        setNotice(
          `Ledger reconciled: ${res.orders_checked} orders, ${res.positions_checked} positions, ${res.settlements_checked} settlements verified.`
        );
      }
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Reconciliation failed");
    } finally {
      setIsReconciling(false);
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    try {
      setError(null);
      await api.cancelPaperOrder(orderId, "USER_CANCELLED", token);
      setNotice(`Paper order ${orderId.slice(0, 8)} cancelled.`);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to cancel order");
    }
  };

  const handleSubmitPaperOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    const vol = parseFloat(ticketVolume);
    const entry = parseFloat(ticketEntry);
    const sl = parseFloat(ticketSL);
    const tp = ticketTP.trim() ? parseFloat(ticketTP) : null;

    if (!Number.isFinite(vol) || vol < 0.01 || !Number.isFinite(entry) || !Number.isFinite(sl)) {
      setError("Invalid numeric order ticket inputs.");
      return;
    }
    const stopDist = Math.abs(entry - sl);
    const estRisk = Number((vol * 100 * (stopDist + 0.39)).toFixed(2));
    const estMargin = Number((vol * 100 * entry * 0.05).toFixed(2));

    try {
      setIsSubmittingOrder(true);
      const ord = await api.dispatchPaperOrder(
        {
          symbol,
          side: ticketSide,
          order_type: ticketType,
          requested_volume: vol,
          entry_price_target: entry,
          stop_loss_price: sl,
          take_profit_price: tp,
          reserved_stop_risk: estRisk,
          reserved_margin: estMargin,
          auto_fill_market: ticketType === "MARKET" && ticketAutoFill,
          bid: resolvedBid,
          ask: resolvedAsk,
          quote_source: resolvedQuoteSource,
        },
        token
      );
      setNotice(
        `Paper ${ord.order_type} ${ord.side} ${ord.requested_volume.toFixed(2)} lots ${ord.symbol} -> ${ord.status}.`
      );
      setShowOrderTicket(false);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Paper order rejected by backend risk engine");
    } finally {
      setIsSubmittingOrder(false);
    }
  };

  const handleOpenModify = (pos: SimulatedPositionData) => {
    setEditingPosId(pos.id);
    setEditSL(pos.current_stop_loss.toFixed(2));
    setEditTP(pos.current_take_profit ? pos.current_take_profit.toFixed(2) : "");
  };

  const handleSaveModify = async (posId: string) => {
    setError(null);
    const slNum = parseFloat(editSL);
    const tpNum = editTP.trim() ? parseFloat(editTP) : undefined;
    if (!Number.isFinite(slNum)) {
      setError("Valid Stop-Loss price is required.");
      return;
    }
    try {
      setIsMutatingPosition(true);
      await api.modifyPaperPosition(
        posId,
        {
          stop_loss_price: slNum,
          take_profit_price: tpNum,
        },
        token
      );
      setEditingPosId(null);
      setNotice(`Modified SL/TP on simulated position ${posId.slice(0, 8)}.`);
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to modify simulated position");
    } finally {
      setIsMutatingPosition(false);
    }
  };

  const handleCloseFraction = async (pos: SimulatedPositionData, fraction: number) => {
    setError(null);
    const volToClose =
      fraction >= 1
        ? undefined
        : Math.max(0.01, Math.floor((pos.remaining_volume * fraction) * 100) / 100);
    try {
      setIsMutatingPosition(true);
      const res = await api.closePaperPosition(
        pos.id,
        {
          bid: resolvedBid,
          ask: resolvedAsk,
          volume_to_close: volToClose,
        },
        token
      );
      setNotice(
        `Closed ${res.closed_volume.toFixed(2)} lots @ ${formatPrice(
          res.closing_price
        )} · Net P&L: ${res.net_realized_pnl >= 0 ? "+" : ""}${formatUSD(
          res.net_realized_pnl
        )}`
      );
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to close simulated position");
    } finally {
      setIsMutatingPosition(false);
    }
  };

  const openFlattenModal = () => {
    setError(null);
    setConfirmFlattenChecked(false);
    setLastFlattenResult(null);
    setFlattenIdempotencyKey(
      `paper-flatten-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    );
    setIsFlattenModalOpen(true);
  };

  const handleConfirmFlattenAll = async () => {
    if (!confirmFlattenChecked) {
      setError("Explicit confirmation is required before executing Paper Emergency Flatten-All.");
      return;
    }
    if (flattenReason.trim().length < 5) {
      setError("Please enter a brief audit reason (min 5 characters).");
      return;
    }
    try {
      setIsFlattening(true);
      setError(null);
      const res = await api.emergencyFlattenAllPaper(
        {
          idempotency_key: flattenIdempotencyKey,
          reason: flattenReason.trim(),
          confirm_flatten: true,
          bid: resolvedBid,
          ask: resolvedAsk,
          quote_source: resolvedQuoteSource,
        },
        token
      );
      setLastFlattenResult(res);
      setIsFlattenModalOpen(false);
      setNotice(
        `PAPER EMERGENCY FLATTEN COMPLETE (Audit ${res.audit_id.slice(
          0,
          8
        )}): ${res.positions_closed_count} position(s) closed, ${
          res.orders_cancelled_count
        } order(s) cancelled, Net P&L ${
          res.total_net_pnl_usd >= 0 ? "+" : ""
        }${formatUSD(res.total_net_pnl_usd)}.`
      );
      await loadData();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Paper Emergency Flatten-All failed");
    } finally {
      setIsFlattening(false);
    }
  };

  const netPnL = analytics?.net_realized_pnl ?? 0;
  const isProfitable = netPnL >= 0;

  return (
    <div className="flex flex-col h-full bg-surface border border-surfaceBorder rounded-lg overflow-hidden text-xs text-slate-200 font-mono">
      {/* Top Banner: Mandatory Safety Notice + Action Controls */}
      <div className="bg-amber-950/45 border-b border-amber-800/50 px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Shield className="w-3.5 h-3.5 text-amber-400 shrink-0" />
          <span className="font-semibold text-amber-300 tracking-wide">
            LOCAL PAPER SIMULATION ONLY
          </span>
          <span className="hidden md:inline text-slate-400 text-[10px]">
            (Zero live broker connections · Internal SQLite / PostgreSQL only)
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            onClick={() => setShowOrderTicket((v) => !v)}
            data-testid="toggle-paper-order-ticket-btn"
            className="flex items-center gap-1 bg-cyanAccent/15 hover:bg-cyanAccent/25 text-cyanAccent px-2 py-0.5 rounded border border-cyanAccent/40 text-[10px] font-semibold transition-colors"
          >
            <Plus className="w-3 h-3" />
            <span>New Paper Order</span>
          </button>

          <button
            onClick={openFlattenModal}
            data-testid="emergency-flatten-open-btn"
            className="flex items-center gap-1 bg-rose-950/80 hover:bg-rose-900 text-rose-300 px-2 py-0.5 rounded border border-rose-700/80 text-[10px] font-semibold transition-colors"
            title="Atomically close all simulated paper positions and cancel pending paper orders"
          >
            <OctagonAlert className="w-3 h-3 text-rose-400" />
            <span>Paper Flatten-All</span>
          </button>

          <button
            onClick={handleReconcile}
            disabled={isReconciling}
            className="flex items-center gap-1 bg-surfaceHover hover:bg-slate-700 text-slate-200 px-2 py-0.5 rounded border border-surfaceBorder text-[10px] transition-colors disabled:opacity-50"
          >
            <FileCheck
              className={`w-3 h-3 ${
                isReconciling ? "animate-spin text-amber-400" : "text-emerald-400"
              }`}
            />
            {isReconciling ? "Reconciling..." : "Reconcile Ledger"}
          </button>

          <button
            onClick={loadData}
            disabled={isLoading}
            className="p-1 hover:bg-surfaceHover rounded text-slate-400 hover:text-slate-200 transition-colors"
            title="Refresh"
          >
            <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* Collapsible Paper Order Ticket */}
      {showOrderTicket && (
        <form
          onSubmit={handleSubmitPaperOrder}
          data-testid="paper-order-ticket"
          className="p-2.5 bg-background border-b border-surfaceBorder space-y-2"
        >
          <div className="flex items-center justify-between">
            <span className="text-[10px] font-bold text-cyanAccent uppercase tracking-wider">
              Simulated Paper Order Ticket ({symbol} · Enforces Hard Backend Risk Limits)
            </span>
            <button
              type="button"
              onClick={() => setShowOrderTicket(false)}
              className="text-slate-400 hover:text-white"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Side</label>
              <select
                value={ticketSide}
                onChange={(e) => setTicketSide(e.target.value as "BUY" | "SELL")}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-slate-100"
              >
                <option value="BUY">BUY (Long)</option>
                <option value="SELL">SELL (Short)</option>
              </select>
            </div>
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Type</label>
              <select
                value={ticketType}
                onChange={(e) => setTicketType(e.target.value as "MARKET" | "LIMIT")}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-slate-100"
              >
                <option value="MARKET">MARKET</option>
                <option value="LIMIT">LIMIT</option>
              </select>
            </div>
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Volume (lots)</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                max="50"
                value={ticketVolume}
                onChange={(e) => setTicketVolume(e.target.value)}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-slate-100"
              />
            </div>
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Entry ($)</label>
              <input
                type="number"
                step="0.01"
                value={ticketEntry}
                onChange={(e) => setTicketEntry(e.target.value)}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-slate-100"
              />
            </div>
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Stop Loss ($)</label>
              <input
                type="number"
                step="0.01"
                value={ticketSL}
                onChange={(e) => setTicketSL(e.target.value)}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-rose-300"
              />
            </div>
            <div>
              <label className="text-[9px] text-slate-400 block mb-0.5">Take Profit ($)</label>
              <input
                type="number"
                step="0.01"
                value={ticketTP}
                onChange={(e) => setTicketTP(e.target.value)}
                className="w-full bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] text-emerald-300"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
            <div className="flex items-center gap-3 text-slate-400">
              {ticketType === "MARKET" && (
                <label className="flex items-center gap-1.5 cursor-pointer text-slate-300">
                  <input
                    type="checkbox"
                    checked={ticketAutoFill}
                    onChange={(e) => setTicketAutoFill(e.target.checked)}
                  />
                  <span>Fill immediately at simulated Bid/Ask ({formatPrice(resolvedBid)} / {formatPrice(resolvedAsk)})</span>
                </label>
              )}
              <span className="text-amber-300/80">
                Costs: $5/lot comm + $0.10/oz slippage · Overnight swap not modeled
              </span>
            </div>

            <button
              type="submit"
              disabled={isSubmittingOrder}
              className="px-3 py-1 rounded bg-gold text-black font-bold hover:bg-gold-light disabled:opacity-50"
            >
              {isSubmittingOrder ? "Validating Risk..." : `Submit Paper ${ticketSide}`}
            </button>
          </div>
        </form>
      )}

      {/* Account Metric Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 p-2 bg-background/80 border-b border-surfaceBorder tabular-nums">
        <div className="bg-surface p-2 rounded border border-surfaceBorder/80">
          <div className="text-[10px] text-slate-400 flex items-center gap-1">
            <DollarSign className="w-3 h-3 text-slate-400" />
            Net Realized PnL
          </div>
          <div
            className={`text-sm font-bold mt-0.5 ${
              isProfitable ? "text-emerald-400" : "text-rose-400"
            }`}
          >
            {isProfitable ? "+" : ""}${netPnL.toFixed(2)}
          </div>
        </div>

        <div className="bg-surface p-2 rounded border border-surfaceBorder/80">
          <div className="text-[10px] text-slate-400 flex items-center gap-1">
            <TrendingUp className="w-3 h-3 text-cyanAccent" />
            Win Rate / Fills
          </div>
          <div className="text-sm font-bold text-slate-100 mt-0.5">
            {((analytics?.win_rate ?? 0) * 100).toFixed(1)}%
            <span className="text-[10px] text-slate-400 font-normal ml-1">
              ({analytics?.winning_trades ?? 0}W / {analytics?.losing_trades ?? 0}L)
            </span>
          </div>
        </div>

        <div className="bg-surface p-2 rounded border border-surfaceBorder/80">
          <div className="text-[10px] text-slate-400 flex items-center gap-1">
            <Clock className="w-3 h-3 text-amber-400" />
            Avg Latency
          </div>
          <div className="text-sm font-bold text-slate-100 mt-0.5">
            {(analytics?.average_simulated_latency_ms ?? 100).toFixed(0)} ms
          </div>
        </div>

        <div className="bg-surface p-2 rounded border border-surfaceBorder/80">
          <div className="text-[10px] text-slate-400 flex items-center gap-1">
            <Layers className="w-3 h-3 text-gold" />
            Fill Ratio
          </div>
          <div className="text-sm font-bold text-slate-100 mt-0.5">
            {((analytics?.fill_ratio ?? 0) * 100).toFixed(1)}%
          </div>
        </div>
      </div>

      {/* Reconciliation Alert Banner if discrepancies exist */}
      {reconciliation && !reconciliation.is_reconciled && (
        <div className="bg-rose-950/80 border-b border-rose-800 px-3 py-1.5 flex items-center gap-2 text-rose-300">
          <AlertTriangle className="w-4 h-4 text-rose-400 flex-shrink-0" />
          <span>
            DISCREPANCY DETECTED: {reconciliation.discrepancies.length} accounting mismatch(es)
            found! Risk engine halted.
          </span>
        </div>
      )}

      {/* Tabs */}
      <div className="flex border-b border-surfaceBorder bg-background/70 px-2 pt-1 gap-1 overflow-x-auto">
        <button
          onClick={() => setActiveTab("POSITIONS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs whitespace-nowrap transition-colors ${
            activeTab === "POSITIONS"
              ? "bg-surface text-gold border-t-2 border-gold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Open Positions ({positions.length})
        </button>
        <button
          onClick={() => setActiveTab("ORDERS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs whitespace-nowrap transition-colors ${
            activeTab === "ORDERS"
              ? "bg-surface text-gold border-t-2 border-gold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Order Blotter ({orders.length})
        </button>
        <button
          onClick={() => setActiveTab("SETTLEMENTS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs whitespace-nowrap transition-colors flex items-center gap-1 ${
            activeTab === "SETTLEMENTS"
              ? "bg-surface text-gold border-t-2 border-gold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          <History className="w-3 h-3" />
          <span>Settlements ({settlements.length})</span>
        </button>
        <button
          onClick={() => setActiveTab("ANALYTICS")}
          className={`px-3 py-1.5 font-medium rounded-t text-xs whitespace-nowrap transition-colors ${
            activeTab === "ANALYTICS"
              ? "bg-surface text-gold border-t-2 border-gold"
              : "text-slate-400 hover:text-slate-200"
          }`}
        >
          Execution Quality
        </button>
      </div>

      {/* Tab Content */}
      <div className="flex-1 overflow-auto p-2 space-y-2">
        {notice && (
          <div className="p-2 bg-emerald-950/40 border border-emerald-800/60 rounded text-emerald-300 text-[11px] flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
              <span>{notice}</span>
            </div>
            <button onClick={() => setNotice(null)} className="text-slate-400 hover:text-white">
              <X className="w-3 h-3" />
            </button>
          </div>
        )}

        {error && (
          <div className="p-2 bg-rose-950/60 border border-rose-800 rounded text-rose-300 text-xs">
            {error}
          </div>
        )}

        {lastFlattenResult && (
          <div className="p-2 bg-amber-950/40 border border-amber-800/60 rounded text-[10px] text-amber-200 flex flex-wrap items-center justify-between gap-2">
            <span>
              Last Flatten Audit: <strong>{lastFlattenResult.audit_id.slice(0, 8)}</strong> ·{" "}
              {lastFlattenResult.positions_closed_count} closed,{" "}
              {lastFlattenResult.orders_cancelled_count} cancelled · Comm{" "}
              {formatUSD(lastFlattenResult.total_commission_usd)} · Slip{" "}
              {formatUSD(lastFlattenResult.total_slippage_usd)}
            </span>
            <span>{formatInTimezone(lastFlattenResult.executed_at_utc, "Asia/Tashkent")}</span>
          </div>
        )}

        {activeTab === "POSITIONS" && (
          <div>
            {positions.length === 0 ? (
              <div className="text-center py-8 text-slate-500">
                No open simulated positions.
              </div>
            ) : (
              <div className="space-y-1.5">
                {positions.map((pos) => (
                  <div
                    key={pos.id}
                    className="p-2 bg-background/80 rounded border border-surfaceBorder space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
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
                        <span className="font-semibold text-slate-200">{pos.symbol}</span>
                        <span className="text-slate-400 text-[11px] tabular-nums">
                          {pos.remaining_volume.toFixed(2)} lots @{" "}
                          {formatPrice(pos.volume_weighted_entry_price)}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-3 text-[11px] tabular-nums">
                        <div>
                          <span className="text-slate-500 mr-1">SL:</span>
                          <span className="text-rose-400">
                            {formatPrice(pos.current_stop_loss)}
                          </span>
                        </div>
                        {pos.current_take_profit && (
                          <div>
                            <span className="text-slate-500 mr-1">TP:</span>
                            <span className="text-emerald-400">
                              {formatPrice(pos.current_take_profit)}
                            </span>
                          </div>
                        )}
                        <div>
                          <span className="text-slate-500 mr-1">Risk:</span>
                          <span className="text-slate-300">
                            ${pos.total_committed_risk.toFixed(2)}
                          </span>
                        </div>
                        <span className="px-1.5 py-0.5 bg-cyan-950 text-cyan-400 rounded text-[10px] border border-cyan-800">
                          {pos.status}
                        </span>
                      </div>
                    </div>

                    {/* Position Action Bar: Modify SL/TP + Partial / Full Close */}
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-surfaceBorder/60 text-[10px]">
                      <span className="text-slate-500">
                        Opened: {formatInTimezone(pos.opened_at, "Asia/Tashkent")}
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          onClick={() =>
                            editingPosId === pos.id
                              ? setEditingPosId(null)
                              : handleOpenModify(pos)
                          }
                          disabled={isMutatingPosition}
                          className="flex items-center gap-1 px-2 py-0.5 rounded bg-surface hover:bg-surfaceHover border border-surfaceBorder text-slate-300"
                        >
                          <Edit3 className="w-2.5 h-2.5 text-cyanAccent" />
                          <span>Modify SL/TP</span>
                        </button>
                        {pos.remaining_volume >= 0.02 && (
                          <button
                            onClick={() => handleCloseFraction(pos, 0.5)}
                            disabled={isMutatingPosition}
                            className="px-2 py-0.5 rounded bg-amber-950/60 hover:bg-amber-900/70 border border-amber-800/70 text-amber-300"
                          >
                            Close 50%
                          </button>
                        )}
                        <button
                          onClick={() => handleCloseFraction(pos, 1.0)}
                          disabled={isMutatingPosition}
                          className="px-2 py-0.5 rounded bg-rose-950/70 hover:bg-rose-900/80 border border-rose-800/70 text-rose-300 font-semibold"
                        >
                          Close 100%
                        </button>
                      </div>
                    </div>

                    {editingPosId === pos.id && (
                      <div className="flex flex-wrap items-center gap-2 pt-1.5 border-t border-surfaceBorder/60 text-[10px]">
                        <label className="flex items-center gap-1 text-slate-400">
                          <span>New SL:</span>
                          <input
                            type="number"
                            step="0.01"
                            value={editSL}
                            onChange={(e) => setEditSL(e.target.value)}
                            className="w-24 bg-surface border border-surfaceBorder rounded px-1.5 py-0.5 text-rose-300"
                          />
                        </label>
                        <label className="flex items-center gap-1 text-slate-400">
                          <span>New TP:</span>
                          <input
                            type="number"
                            step="0.01"
                            value={editTP}
                            onChange={(e) => setEditTP(e.target.value)}
                            className="w-24 bg-surface border border-surfaceBorder rounded px-1.5 py-0.5 text-emerald-300"
                          />
                        </label>
                        <button
                          onClick={() => handleSaveModify(pos.id)}
                          disabled={isMutatingPosition}
                          className="px-2 py-0.5 rounded bg-cyanAccent/20 border border-cyanAccent/50 text-cyanAccent font-semibold"
                        >
                          Save SL/TP
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "ORDERS" && (
          <div>
            {orders.length === 0 ? (
              <div className="text-center py-8 text-slate-500">
                No paper orders recorded.
              </div>
            ) : (
              <div className="space-y-1.5">
                {orders.map((ord) => (
                  <div
                    key={ord.id}
                    className="p-2 bg-background/80 rounded border border-surfaceBorder flex flex-wrap items-center justify-between gap-2"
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
                      <span className="font-semibold text-slate-200">{ord.symbol}</span>
                      <span className="text-[10px] text-slate-500">{ord.order_type}</span>
                      <span className="text-slate-400 text-[11px] tabular-nums">
                        {ord.filled_volume.toFixed(2)} / {ord.requested_volume.toFixed(2)} lots
                      </span>
                    </div>

                    <div className="flex items-center gap-3 text-[11px] tabular-nums">
                      <div>
                        <span className="text-slate-500 mr-1">Target:</span>
                        <span className="text-slate-300">
                          {formatPrice(ord.entry_price_target)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-500 mr-1">Latency:</span>
                        <span className="text-amber-400">
                          {ord.simulated_latency_ms
                            ? `${ord.simulated_latency_ms.toFixed(0)}ms`
                            : "—"}
                        </span>
                      </div>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] border ${
                          ord.status === "FILLED"
                            ? "bg-emerald-950 text-emerald-400 border-emerald-800"
                            : ord.status === "PARTIALLY_FILLED"
                            ? "bg-blue-950 text-blue-400 border-blue-800"
                            : ord.status === "CANCELLED" || ord.status === "EXPIRED"
                            ? "bg-slate-800 text-slate-400 border-slate-700"
                            : "bg-amber-950 text-amber-400 border-amber-800"
                        }`}
                      >
                        {ord.status}
                      </span>
                      {["PENDING_RESERVATION", "RESERVED", "SUBMITTED"].includes(
                        ord.status
                      ) && (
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

        {activeTab === "SETTLEMENTS" && (
          <div className="space-y-3">
            {settlements.length === 0 ? (
              <div className="text-center py-6 text-slate-500">
                No settled paper trades recorded yet.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px] tabular-nums divide-y divide-surfaceBorder">
                  <thead className="text-slate-400 text-[10px]">
                    <tr>
                      <th className="py-1.5 pr-2">Settled (UZT)</th>
                      <th className="py-1.5 pr-2">Volume</th>
                      <th className="py-1.5 pr-2">Exit Price</th>
                      <th className="py-1.5 pr-2">Gross P&L</th>
                      <th className="py-1.5 pr-2">Commission</th>
                      <th className="py-1.5">Net P&L</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-surfaceBorder/50">
                    {settlements.map((s) => (
                      <tr key={s.settlement_id}>
                        <td className="py-1.5 pr-2 text-slate-300 whitespace-nowrap">
                          {formatInTimezone(s.settled_at_utc, "Asia/Tashkent")}
                        </td>
                        <td className="py-1.5 pr-2 text-slate-200">
                          {s.closed_volume.toFixed(2)} lots
                        </td>
                        <td className="py-1.5 pr-2 text-slate-200">
                          {formatPrice(s.closing_price)}
                        </td>
                        <td className="py-1.5 pr-2 text-slate-300">
                          {formatUSD(s.gross_realized_pnl)}
                        </td>
                        <td className="py-1.5 pr-2 text-amber-300">
                          -{formatUSD(s.commission_paid)}
                        </td>
                        <td
                          className={`py-1.5 font-semibold ${
                            s.net_realized_pnl >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }`}
                        >
                          {s.net_realized_pnl >= 0 ? "+" : ""}
                          {formatUSD(s.net_realized_pnl)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {flattenAudits.length > 0 && (
              <div className="pt-2 border-t border-surfaceBorder space-y-1.5">
                <div className="text-[10px] font-semibold text-amber-300 uppercase">
                  Emergency Paper Flatten-All Audit Log ({flattenAudits.length})
                </div>
                {flattenAudits.map((a) => (
                  <div
                    key={a.audit_id}
                    className="p-2 rounded bg-background/70 border border-surfaceBorder text-[10px] flex flex-wrap justify-between gap-2"
                  >
                    <span className="text-slate-300">
                      [{a.execution_mode}] {a.positions_closed_count} pos closed ·{" "}
                      {a.orders_cancelled_count} orders cancelled · {a.reason}
                    </span>
                    <span className="text-slate-400">
                      {formatInTimezone(a.executed_at_utc, "Asia/Tashkent")}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === "ANALYTICS" && (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <div className="p-2.5 bg-background/80 rounded border border-surfaceBorder space-y-1 tabular-nums">
                <div className="text-slate-400 font-semibold mb-1">
                  Execution Quality & Latency
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Average Simulated Latency:</span>
                  <span className="text-slate-200">
                    {(analytics?.average_simulated_latency_ms ?? 100).toFixed(1)} ms
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Fill Completion Ratio:</span>
                  <span className="text-slate-200">
                    {((analytics?.fill_ratio ?? 0) * 100).toFixed(1)}%
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Total Commissions Paid:</span>
                  <span className="text-slate-200">
                    ${(analytics?.total_commissions ?? 0).toFixed(2)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Max Peak Drawdown:</span>
                  <span className="text-rose-400">
                    ${(analytics?.max_drawdown_usd ?? 0).toFixed(2)}
                  </span>
                </div>
              </div>

              <div className="p-2.5 bg-background/80 rounded border border-surfaceBorder space-y-1 tabular-nums">
                <div className="text-slate-400 font-semibold mb-1">
                  Order Counts & Status
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Total Paper Orders:</span>
                  <span className="text-slate-200">{analytics?.total_orders ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Fully Filled Orders:</span>
                  <span className="text-emerald-400">
                    {analytics?.filled_orders ?? 0}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Partially Filled Orders:</span>
                  <span className="text-cyanAccent">
                    {analytics?.partially_filled_orders ?? 0}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">Cancelled / Expired:</span>
                  <span className="text-slate-400">
                    {analytics?.cancelled_orders ?? 0}
                  </span>
                </div>
              </div>
            </div>

            <div className="p-2 bg-background/80 rounded border border-surfaceBorder text-[11px] text-slate-400 space-y-1">
              <div>
                <span className="font-semibold text-slate-300 mr-1">
                  Risk-Adjusted Performance:
                </span>
                <span>
                  {String(
                    analytics?.risk_adjusted_performance ??
                      "METRIC_UNAVAILABLE_INSUFFICIENT_OBSERVATIONS"
                  )}
                </span>
              </div>
              <div className="text-[10px] text-amber-300/80 font-sans">
                Overnight swap / rollover financing rates are not modeled in paper simulation;
                simulated results reflect spread, commission, and slippage only.
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Explicit Confirmation Modal: Atomic Paper-Only Emergency Flatten-All */}
      {isFlattenModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-4"
          role="dialog"
          aria-modal="true"
          aria-label="Confirm Paper Emergency Flatten-All"
          data-testid="emergency-flatten-modal"
        >
          <div className="w-full max-w-md rounded-xl bg-surface border border-rose-700/80 shadow-2xl p-4 space-y-3 font-mono text-xs">
            <div className="flex items-center justify-between border-b border-surfaceBorder pb-2.5">
              <div className="flex items-center gap-2 text-rose-300 font-bold">
                <OctagonAlert className="w-4 h-4 text-rose-400" />
                <span>PAPER EMERGENCY FLATTEN-ALL</span>
              </div>
              <button
                onClick={() => setIsFlattenModalOpen(false)}
                className="text-slate-400 hover:text-white"
                aria-label="Close flatten modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-2.5 rounded bg-rose-950/45 border border-rose-800/60 text-rose-200 text-[11px] font-sans space-y-1">
              <p className="font-mono font-bold text-amber-300 text-[10px]">
                LOCAL PAPER SIMULATION ONLY — NEVER CONTACTS ANY BROKER
              </p>
              <p>
                This atomic operation will close{" "}
                <strong>{positions.length} open simulated position(s)</strong>, cancel all
                pending paper orders, apply configured execution costs, and write a permanent
                audit record.
              </p>
              <p className="text-[10px] text-slate-300 font-mono">
                Quotes: Bid {formatPrice(resolvedBid)} / Ask {formatPrice(resolvedAsk)} · Key:{" "}
                {flattenIdempotencyKey}
              </p>
            </div>

            <div className="space-y-1">
              <label className="text-[10px] text-slate-300 block">
                Audit Reason (required)
              </label>
              <input
                type="text"
                value={flattenReason}
                onChange={(e) => setFlattenReason(e.target.value)}
                className="w-full rounded bg-background border border-surfaceBorder px-2.5 py-1.5 text-slate-100 text-[11px] focus:outline-none focus:border-rose-400"
              />
            </div>

            <label className="flex items-start gap-2 text-[11px] text-slate-300 cursor-pointer font-sans">
              <input
                type="checkbox"
                checked={confirmFlattenChecked}
                onChange={(e) => setConfirmFlattenChecked(e.target.checked)}
                data-testid="confirm-flatten-checkbox"
                className="mt-0.5"
              />
              <span>
                I confirm closing all open simulated paper positions and cancelling pending
                paper orders immediately.
              </span>
            </label>

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setIsFlattenModalOpen(false)}
                className="px-3 py-1.5 rounded bg-background border border-surfaceBorder text-slate-300 hover:text-white text-[11px]"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmFlattenAll}
                disabled={isFlattening || !confirmFlattenChecked}
                data-testid="confirm-flatten-submit-btn"
                className="px-3 py-1.5 rounded bg-rose-600 hover:bg-rose-500 text-white font-semibold text-[11px] disabled:opacity-40"
              >
                {isFlattening ? "Flattening Paper Book..." : "Confirm Paper Flatten-All"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
