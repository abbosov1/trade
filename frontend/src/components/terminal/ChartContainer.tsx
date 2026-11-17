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
import { Info, Database, AlertCircle } from "lucide-react";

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

  useEffect(() => {
    if (!chartContainerRef.current) return;

    // Initialize Lightweight Chart
    const chart = createChart(chartContainerRef.current, {
      width: chartContainerRef.current.clientWidth,
      height: chartContainerRef.current.clientHeight || 480,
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

    // Resize observer for responsive layout
    const resizeObserver = new ResizeObserver((entries) => {
      if (!entries || entries.length === 0 || !chartContainerRef.current) return;
      const { width, height } = entries[0].contentRect;
      chart.applyOptions({ width, height: height || 480 });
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

  // Update candle and volume data when candles change
  useEffect(() => {
    if (!candleSeriesRef.current || !volumeSeriesRef.current) return;

    if (candles && candles.length > 0) {
      const { candlesticks, volumes } = mapCandlesToChart(candles);
      candleSeriesRef.current.setData(candlesticks);
      volumeSeriesRef.current.setData(volumes);
    } else {
      candleSeriesRef.current.setData([]);
      volumeSeriesRef.current.setData([]);
    }
  }, [candles]);

  // Update dynamic barriers and user drawing overlays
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

    // 1. Dynamic Barrier Overlays from Phase 5 Decision Candidate
    if (decisionCandidate?.barrier_details) {
      const b = decisionCandidate.barrier_details;

      if (b.entry_reference_price) {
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

      if (b.take_profit_price) {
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

      if (b.stop_loss_price) {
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
        const line = candleSeries.createPriceLine({
          price: Number(draw.coordinates.price),
          color: (draw.style?.color as string) || "#d4af37",
          lineWidth: 1,
          lineStyle: LineStyle.Solid,
          axisLabelVisible: true,
          title: draw.text || "LEVEL",
        });
        priceLinesRef.current.push(line);
      }
    });
  }, [decisionCandidate, drawings]);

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

        {/* Provenance Metadata Indicator */}
        <div className="flex items-center gap-2 text-[10px] text-slate-500">
          <Database className="w-3 h-3 text-slate-400" />
          <span>
            {candles.length} bars ({timeframe}) · Feed: {candles.some((c) => c.data_source === "DISPLAY_ONLY" || c.provenance === "DISPLAY_ONLY") ? "DISPLAY ONLY" : "Local Simulation"}
          </span>
          {candles.some((c) => c.data_source === "DISPLAY_ONLY" || c.provenance === "DISPLAY_ONLY") && (
            <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 font-semibold border border-slate-700">
              DISPLAY ONLY
            </span>
          )}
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
          <div className="absolute inset-0 flex flex-col items-center justify-center text-slate-500 gap-2 p-4 text-center z-10">
            <AlertCircle className="w-8 h-8 text-slate-600" />
            <span className="text-xs font-medium text-slate-400">
              No candles loaded for {symbol} ({timeframe})
            </span>
            <p className="text-[11px] max-w-sm text-slate-600">
              Candles are provided through backend simulation and stored history. No live broker stream is active.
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
