"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  createChart,
  IChartApi,
  ISeriesApi,
  ColorType,
  LineStyle,
} from "lightweight-charts";
import { CandleData, DrawingItem, Timeframe, TradeDecisionCandidate } from "@/lib/types";
import { formatPrice, mapCandlesToChart } from "@/lib/chart-utils";
import { useTimezone } from "@/context/TimezoneContext";
import {
  formatInTimezone,
  getChartTickFormatter,
  getChartTooltipFormatter,
} from "@/lib/timezone";
import { Info, Database, AlertCircle, ShieldAlert } from "lucide-react";

interface ChartContainerProps {
  candles: CandleData[];
  isLoading: boolean;
  timeframe: Timeframe;
  symbol: string;
  decisionCandidate?: TradeDecisionCandidate;
  drawings?: DrawingItem[];
}

export function ChartContainer({
  candles,
  isLoading,
  timeframe,
  symbol,
  decisionCandidate,
  drawings = [],
}: ChartContainerProps) {
  const { timezone } = useTimezone();
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartInstanceRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const priceLinesRef = useRef<any[]>([]);

  const [hoveredCandle, setHoveredCandle] = useState<CandleData | null>(null);

  // Determine provenance classification of candle dataset
  const isDemo = candles.some(
    (c) => c.data_source === "DISPLAY_ONLY" || c.provenance === "DISPLAY_ONLY"
  );
  const isLive = candles.some(
    (c) => c.data_source === "EXNESS_RESAMPLER" || c.provenance === "LIVE_SOURCE"
  );
  const isHistoricalGenuine = candles.some(
    (c) => c.data_source === "EXNESS_REST" || c.provenance === "HISTORICAL_GENUINE"
  );

  const chartProvenanceLabel = isDemo
    ? "DISPLAY_ONLY — DEMO"
    : isLive
    ? "LIVE EXNESS BARS"
    : isHistoricalGenuine
    ? "HISTORICAL EXNESS"
    : candles.length === 0
    ? "AWAITING GENUINE FEED"
    : "HISTORICAL";

  useEffect(() => {
    if (!chartContainerRef.current) return;

    const initialWidth =
      chartContainerRef.current.clientWidth > 0
        ? chartContainerRef.current.clientWidth
        : 600;
    const initialHeight =
      chartContainerRef.current.clientHeight > 0
        ? chartContainerRef.current.clientHeight
        : 480;

    // Initialize Lightweight Chart with zero-width protection
    const chart = createChart(chartContainerRef.current, {
      width: initialWidth,
      height: initialHeight,
      layout: {
        background: { type: ColorType.Solid, color: "#080b11" },
        textColor: "#94a3b8",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#111622" },
        horzLines: { color: "#111622" },
      },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: "#1e2638",
        tickMarkFormatter: getChartTickFormatter(timezone),
      },
      localization: {
        timeFormatter: getChartTooltipFormatter(timezone),
      },
      rightPriceScale: {
        borderColor: "#1e2638",
        autoScale: true,
      },
      crosshair: {
        vertLine: { color: "#334155", width: 1, style: LineStyle.Dashed },
        horzLine: { color: "#334155", width: 1, style: LineStyle.Dashed },
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    const volumeSeries = chart.addHistogramSeries({
      color: "#334155",
      priceFormat: { type: "volume" },
      priceScaleId: "", // Overlay on chart
    });

    volumeSeries.priceScale().applyOptions({
      scaleMargins: {
        top: 0.82,
        bottom: 0,
      },
    });

    chartInstanceRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;

    // Initial data population: populate immediately on chart creation to avoid unmounted blank state
    if (candles && candles.length > 0) {
      const { candlesticks, volumes } = mapCandlesToChart(candles);
      candleSeries.setData(candlesticks);
      volumeSeries.setData(volumes);
    }

    // Handle crosshair move for tooltip
    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.time || !param.seriesData) {
        setHoveredCandle(null);
        return;
      }
      const data = param.seriesData.get(candleSeries) as any;
      if (data) {
        setHoveredCandle({
          symbol,
          timeframe,
          timestamp: new Date(Number(param.time) * 1000).toISOString(),
          open: data.open,
          high: data.high,
          low: data.low,
          close: data.close,
          volume: 0,
        });
      }
    });

    // Resize observer for responsive layout with positive dimensions guard
    const resizeObserver = new ResizeObserver((entries) => {
      if (!entries || entries.length === 0 || !chartContainerRef.current) return;
      const { width, height } = entries[0].contentRect;
      if (width > 0) {
        chart.applyOptions({ width, height: height > 0 ? height : 480 });
      }
    });
    resizeObserver.observe(chartContainerRef.current);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
      chartInstanceRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      priceLinesRef.current = [];
    };
  }, []);

  // Update chart timezone formatters when user changes display timezone
  useEffect(() => {
    if (!chartInstanceRef.current) return;
    chartInstanceRef.current.applyOptions({
      timeScale: {
        tickMarkFormatter: getChartTickFormatter(timezone),
      },
      localization: {
        timeFormatter: getChartTooltipFormatter(timezone),
      },
    });
  }, [timezone]);

  // Update candle and volume data when candles change; retain previous view during loading
  useEffect(() => {
    if (!candleSeriesRef.current || !volumeSeriesRef.current) return;

    if (candles && candles.length > 0) {
      const { candlesticks, volumes } = mapCandlesToChart(candles);
      candleSeriesRef.current.setData(candlesticks);
      volumeSeriesRef.current.setData(volumes);
    } else if (!isLoading && (!candles || candles.length === 0)) {
      candleSeriesRef.current.setData([]);
      volumeSeriesRef.current.setData([]);
    }
  }, [candles, isLoading]);

  // Update dynamic barriers and user drawing overlays with price scale distortion guard
  useEffect(() => {
    const candleSeries = candleSeriesRef.current;
    if (!candleSeries) return;

    // Clear existing price lines
    priceLinesRef.current.forEach((line) => {
      try {
        candleSeries.removePriceLine(line);
      } catch {
        // ignore removal errors
      }
    });
    priceLinesRef.current = [];

    const latestCandlePrice = candles && candles.length > 0 ? candles[candles.length - 1].close : undefined;

    const isPriceDistorted = (price: number): boolean => {
      if (!latestCandlePrice || latestCandlePrice <= 0) return false;
      // Guard against squashing chart vertical scale: suppress lines differing by > 15% from genuine price
      return Math.abs(price - latestCandlePrice) / latestCandlePrice > 0.15;
    };

    // 1. Dynamic Barrier Overlays from Phase 5 Decision Candidate
    if (decisionCandidate?.barrier_details) {
      const b = decisionCandidate.barrier_details;

      if (b.entry_reference_price && !isPriceDistorted(b.entry_reference_price)) {
        const entryLine = candleSeries.createPriceLine({
          price: b.entry_reference_price,
          color: "#94a3b8",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: "ENTRY REF",
        });
        priceLinesRef.current.push(entryLine);
      }

      if (b.take_profit_price && !isPriceDistorted(b.take_profit_price)) {
        const tpLine = candleSeries.createPriceLine({
          price: b.take_profit_price,
          color: "#10b981",
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: "TARGET (TP)",
        });
        priceLinesRef.current.push(tpLine);
      }

      if (b.stop_loss_price && !isPriceDistorted(b.stop_loss_price)) {
        const slLine = candleSeries.createPriceLine({
          price: b.stop_loss_price,
          color: "#ef4444",
          lineWidth: 2,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: "RISK (SL)",
        });
        priceLinesRef.current.push(slLine);
      }
    }

    // 2. User Drawings (Horizontal price levels)
    drawings.forEach((draw) => {
      if (draw.type === "horizontal_line" && draw.coordinates?.price) {
        const p = Number(draw.coordinates.price);
        if (!isPriceDistorted(p)) {
          const line = candleSeries.createPriceLine({
            price: p,
            color: (draw.style?.color as string) || "#d4af37",
            lineWidth: 1,
            lineStyle: LineStyle.Solid,
            axisLabelVisible: true,
            title: draw.text || "LEVEL",
          });
          priceLinesRef.current.push(line);
        }
      }
    });
  }, [decisionCandidate, drawings, candles]);

  const latestCandle = candles[candles.length - 1];
  const activeCandle = hoveredCandle || latestCandle;

  return (
    <div className="relative flex flex-col h-full w-full bg-background border border-surfaceBorder rounded-lg overflow-hidden">
      {/* Top Chart Toolbar & OHLC Bar */}
      <div className="flex flex-wrap items-center justify-between px-3 py-2 border-b border-surfaceBorder bg-surface/50 text-[11px] text-slate-400 gap-2">
        <div className="flex items-center gap-3">
          <span className="font-semibold text-slate-200">
            {symbol} · {timeframe}
          </span>
          {activeCandle ? (
            <div className="flex items-center gap-2.5 font-mono text-[11px] tabular-nums">
              <span className="text-slate-400 border-r border-slate-700/60 pr-2">
                {formatInTimezone(activeCandle.timestamp, timezone, {
                  includeDate: true,
                  includeSeconds: false,
                  includeTz: true,
                })}
              </span>
              <span>
                O: <span className="text-slate-200">{formatPrice(activeCandle.open)}</span>
              </span>
              <span>
                H: <span className="text-slate-200">{formatPrice(activeCandle.high)}</span>
              </span>
              <span>
                L: <span className="text-slate-200">{formatPrice(activeCandle.low)}</span>
              </span>
              <span>
                C:{" "}
                <span
                  className={
                    activeCandle.close >= activeCandle.open
                      ? "text-tradeGreen font-semibold"
                      : "text-tradeRed font-semibold"
                  }
                >
                  {formatPrice(activeCandle.close)}
                </span>
              </span>
            </div>
          ) : (
            <span className="text-slate-500">Awaiting market observations...</span>
          )}
        </div>

        {/* Provenance Metadata Indicator (Independent of Header) */}
        <div className="flex items-center gap-2 text-[10px] text-slate-400">
          <Database className="w-3 h-3 text-slate-400" />
          <span>
            {candles.length} bars ({timeframe}) · Source:
          </span>
          <span
            className={`px-1.5 py-0.5 rounded font-semibold border ${
              isLive
                ? "bg-emerald-950/40 text-emerald-400 border-emerald-800/40"
                : isHistoricalGenuine
                ? "bg-blue-950/40 text-blue-400 border-blue-800/40"
                : isDemo
                ? "bg-amber-950/40 text-amber-400 border-amber-800/40"
                : "bg-slate-800 text-slate-400 border-slate-700"
            }`}
          >
            {chartProvenanceLabel}
          </span>
        </div>
      </div>

      {/* Main Chart Canvas */}
      <div className="relative flex-1 min-h-[380px] w-full" ref={chartContainerRef}>
        {isLoading && (
          <div className="absolute inset-0 bg-background/80 flex items-center justify-center z-10">
            <div className="flex items-center gap-2 text-slate-400 text-xs">
              <div className="w-3 h-3 border-2 border-gold border-t-transparent rounded-full animate-spin" />
              <span>Loading {symbol} candlesticks...</span>
            </div>
          </div>
        )}

        {!isLoading && candles.length === 0 && (
          <div className="absolute inset-0 flex flex-col items-center justify-center text-slate-500 gap-2 p-4 text-center z-10 bg-background/90">
            <AlertCircle className="w-8 h-8 text-amber-500/80 animate-pulse" />
            <span className="text-xs font-semibold text-slate-300">
              WAITING FOR GENUINE MARKET DATA
            </span>
            <p className="text-[11px] max-w-md text-slate-400">
              Awaiting validated streaming forward bars or historical Exness feed for {symbol} ({timeframe}).
              Synthetic demonstration candles are disabled in genuine mode.
            </p>
          </div>
        )}
      </div>

      {/* Dynamic Barrier Status Footer */}
      {decisionCandidate?.barrier_details && (
        <div className="px-3 py-1.5 border-t border-surfaceBorder bg-surface/30 flex flex-wrap items-center justify-between text-[10px] text-slate-400">
          <div className="flex items-center gap-3">
            <span className="text-slate-500 uppercase font-semibold">Active Barrier:</span>
            {decisionCandidate.barrier_details.entry_reference_price && (
              <span>
                Ref: <strong className="text-slate-300 font-mono">${formatPrice(decisionCandidate.barrier_details.entry_reference_price)}</strong>
              </span>
            )}
            {decisionCandidate.barrier_details.take_profit_price && (
              <span>
                TP: <strong className="text-tradeGreen font-mono">${formatPrice(decisionCandidate.barrier_details.take_profit_price)}</strong>
              </span>
            )}
            {decisionCandidate.barrier_details.stop_loss_price && (
              <span>
                SL: <strong className="text-tradeRed font-mono">${formatPrice(decisionCandidate.barrier_details.stop_loss_price)}</strong>
              </span>
            )}
            {decisionCandidate.barrier_details.cost_adjusted_reward_to_risk && (
              <span>
                R:R: <strong className="text-slate-200 font-mono">{decisionCandidate.barrier_details.cost_adjusted_reward_to_risk.toFixed(2)}</strong>
              </span>
            )}
          </div>
          <div className="flex items-center gap-1 text-slate-500 text-[10px]">
            <Info className="w-2.5 h-2.5" />
            <span>Prices calculated strictly from backend dynamic barrier engine</span>
          </div>
        </div>
      )}
    </div>
  );
}
