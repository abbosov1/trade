"use client";

import React, { useEffect, useRef, useState, useCallback } from "react";
import { IChartApi } from "lightweight-charts";
import {
  DrawingItem,
  DrawingToolMode,
  IndicatorLineStyle,
  Timeframe,
} from "@/lib/types";
import { ChartCandleItem, formatPrice } from "@/lib/chart-utils";
import {
  computeExtendedRayEndpoint,
  computeFibonacciLevels,
  computePriceRangeMetrics,
  computeTimeRangeMetrics,
  isSingleClickTool,
  normalizeTimestampSec,
  projectTimeToX,
  resizeDrawingHandle,
  roundXauPrice,
  translateDrawing,
  unprojectXToTime,
} from "@/lib/drawings";
import { useTimezone } from "@/context/TimezoneContext";
import { formatInTimezone } from "@/lib/timezone";
import {
  Lock,
  Unlock,
  Trash2,
  Eye,
  EyeOff,
  X,
} from "lucide-react";

interface DrawingOverlayProps {
  chartRef: React.MutableRefObject<IChartApi | null>;
  seriesRef: React.MutableRefObject<any>;
  candles: ChartCandleItem[];
  timeframe: Timeframe;
  drawings: DrawingItem[];
  activeTool: DrawingToolMode;
  selectedDrawingId: string | null;
  defaultColor?: string;
  defaultLineWidth?: number;
  defaultLineStyle?: IndicatorLineStyle;
  renderVersion: number;
  onSelectDrawing: (id: string | null) => void;
  onCompleteTool: () => void;
  onAddDrawing: (item: DrawingItem) => void;
  onUpdateDrawing: (item: DrawingItem, commitHistory?: boolean) => void;
  onDeleteDrawing: (id: string) => void;
}

interface DraftState {
  tool: DrawingToolMode;
  time1: number;
  price1: number;
  time2: number;
  price2: number;
}

interface DragState {
  drawingId: string;
  mode: "body" | "p1" | "p2";
  startTime: number;
  startPrice: number;
  original: DrawingItem;
  current: DrawingItem;
}

const PROPERTY_COLORS = [
  "#D4AF37",
  "#06B6D4",
  "#10B981",
  "#EF4444",
  "#A855F7",
  "#F59E0B",
  "#E2E8F0",
];

function getStrokeDasharray(style?: IndicatorLineStyle): string | undefined {
  if (style === "dashed") return "6 4";
  if (style === "dotted") return "2 3";
  return undefined;
}

export function DrawingOverlay({
  chartRef,
  seriesRef,
  candles,
  timeframe,
  drawings,
  activeTool,
  selectedDrawingId,
  defaultColor = "#D4AF37",
  defaultLineWidth = 1.5,
  defaultLineStyle = "solid",
  renderVersion,
  onSelectDrawing,
  onCompleteTool,
  onAddDrawing,
  onUpdateDrawing,
  onDeleteDrawing,
}: DrawingOverlayProps) {
  const { timezone } = useTimezone();
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [size, setSize] = useState<{ width: number; height: number }>({ width: 0, height: 0 });
  const [draft, setDraft] = useState<DraftState | null>(null);
  const [dragState, setDragState] = useState<DragState | null>(null);

  // Measure overlay dimensions cleanly
  useEffect(() => {
    if (!svgRef.current) return;
    const obs = new ResizeObserver((entries) => {
      if (!entries.length) return;
      const { width, height } = entries[0].contentRect;
      setSize({ width, height });
    });
    obs.observe(svgRef.current);
    return () => obs.disconnect();
  }, []);

  // Cancel draft if user switches tool back to select
  useEffect(() => {
    if (activeTool === "select") {
      setDraft(null);
    }
  }, [activeTool]);

  // Coordinate helpers bound to current chart & series
  const timeToX = useCallback(
    (timeSec: number): number | null => {
      const chart = chartRef.current as any;
      if (!chart || typeof chart.timeScale !== "function") return null;
      const ts = chart.timeScale();
      if (!ts || typeof ts.timeToCoordinate !== "function") return null;
      return projectTimeToX(timeSec, candles, (t) => ts.timeToCoordinate(t as any));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [candles, renderVersion]
  );

  const priceToY = useCallback(
    (price: number): number | null => {
      const series = seriesRef.current;
      if (!series || typeof series.priceToCoordinate !== "function") return null;
      const y = series.priceToCoordinate(price);
      return y !== null && Number.isFinite(y) ? y : null;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [renderVersion]
  );

  const clientToChartCoords = useCallback(
    (clientX: number, clientY: number): { time: number; price: number } | null => {
      if (!svgRef.current) return null;
      const rect = svgRef.current.getBoundingClientRect();
      const x = clientX - rect.left;
      const y = clientY - rect.top;

      const chart = chartRef.current as any;
      const series = seriesRef.current;
      if (!chart || !series || typeof chart.timeScale !== "function") return null;
      const ts = chart.timeScale();
      if (typeof ts.coordinateToTime !== "function" || typeof series.coordinateToPrice !== "function") {
        return null;
      }

      const rawPrice = series.coordinateToPrice(y);
      if (rawPrice === null || !Number.isFinite(rawPrice)) return null;

      const time = unprojectXToTime(
        x,
        candles,
        (px) => ts.coordinateToTime(px),
        (t) => ts.timeToCoordinate(t as any)
      );
      if (time === null || !Number.isFinite(time)) return null;

      return { time, price: roundXauPrice(rawPrice) };
    },
    [candles, chartRef, seriesRef]
  );

  // Canvas Click / Placement Handler when a drawing tool is active
  const handleCanvasPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return; // left click only
    if (activeTool === "select") {
      // Clicked empty canvas -> deselect
      if (e.target === svgRef.current) {
        onSelectDrawing(null);
      }
      return;
    }

    const pt = clientToChartCoords(e.clientX, e.clientY);
    if (!pt) return;

    if (isSingleClickTool(activeTool)) {
      const id = `draw_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
      const item: DrawingItem = {
        id,
        type: activeTool,
        coordinates:
          activeTool === "horizontal_line"
            ? { price: pt.price }
            : activeTool === "vertical_line"
            ? { time: pt.time }
            : { time: pt.time, price: pt.price },
        style: {
          color: activeTool === "vertical_line" ? "#06B6D4" : defaultColor,
          lineWidth: defaultLineWidth,
          lineStyle: defaultLineStyle,
        },
        text:
          activeTool === "horizontal_line"
            ? `$${formatPrice(pt.price, 3)}`
            : activeTool === "text_note"
            ? "Note"
            : undefined,
        visible: true,
        locked: false,
        created_at: new Date().toISOString(),
      };
      onAddDrawing(item);
      onSelectDrawing(id);
      onCompleteTool();
      return;
    }

    // Two-point tool flow: 1st click starts draft, 2nd click finalizes
    if (!draft) {
      setDraft({
        tool: activeTool,
        time1: pt.time,
        price1: pt.price,
        time2: pt.time,
        price2: pt.price,
      });
    } else {
      const id = `draw_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
      const toolColor =
        activeTool === "price_range"
          ? pt.price >= draft.price1
            ? "#10B981"
            : "#EF4444"
          : activeTool === "time_range"
          ? "#06B6D4"
          : activeTool === "fibonacci"
          ? "#D4AF37"
          : defaultColor;

      const item: DrawingItem = {
        id,
        type: activeTool,
        coordinates: {
          time1: draft.time1,
          price1: draft.price1,
          time2: pt.time,
          price2: pt.price,
        },
        style: {
          color: toolColor,
          lineWidth: defaultLineWidth,
          lineStyle: defaultLineStyle,
          fillOpacity: activeTool === "rectangle" ? 0.14 : 0.1,
        },
        text: activeTool === "rectangle" ? "Price Zone" : undefined,
        visible: true,
        locked: false,
        created_at: new Date().toISOString(),
      };
      setDraft(null);
      onAddDrawing(item);
      onSelectDrawing(id);
      onCompleteTool();
    }
  };

  // Pointer Move for live draft rubber-band preview & active drag/resize
  const handlePointerMove = useCallback(
    (e: PointerEvent) => {
      if (draft) {
        const pt = clientToChartCoords(e.clientX, e.clientY);
        if (pt) {
          setDraft((prev) => (prev ? { ...prev, time2: pt.time, price2: pt.price } : null));
        }
        return;
      }

      if (dragState) {
        const pt = clientToChartCoords(e.clientX, e.clientY);
        if (!pt) return;
        let updated: DrawingItem;
        if (dragState.mode === "body") {
          const dt = pt.time - dragState.startTime;
          const dp = pt.price - dragState.startPrice;
          updated = translateDrawing(dragState.original, dt, dp);
        } else {
          updated = resizeDrawingHandle(dragState.original, dragState.mode, pt.time, pt.price);
        }
        setDragState((prev) => (prev ? { ...prev, current: updated } : null));
        onUpdateDrawing(updated, false);
      }
    },
    [draft, dragState, clientToChartCoords, onUpdateDrawing]
  );

  const handlePointerUp = useCallback(() => {
    if (dragState) {
      onUpdateDrawing(dragState.current, true);
      setDragState(null);
    }
  }, [dragState, onUpdateDrawing]);

  useEffect(() => {
    if (!draft && !dragState) return;
    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
    };
  }, [draft, dragState, handlePointerMove, handlePointerUp]);

  const startDrag = (
    e: React.PointerEvent,
    drawing: DrawingItem,
    mode: "body" | "p1" | "p2"
  ) => {
    if (activeTool !== "select") return;
    e.stopPropagation();
    onSelectDrawing(drawing.id);
    if (drawing.locked) return;

    const pt = clientToChartCoords(e.clientX, e.clientY);
    if (!pt) return;
    setDragState({
      drawingId: drawing.id,
      mode,
      startTime: pt.time,
      startPrice: pt.price,
      original: drawing,
      current: drawing,
    });
  };

  // Render individual drawing item (or live draft preview)
  const renderDrawing = (drawing: DrawingItem, isPreview = false) => {
    if (drawing.visible === false && !isPreview) return null;

    const isSelected = !isPreview && drawing.id === selectedDrawingId;
    const color = (drawing.style?.color as string) || defaultColor;
    const lineWidth = Number(drawing.style?.lineWidth) || 1.5;
    const dashArray = getStrokeDasharray(drawing.style?.lineStyle);
    const fillOpacity =
      typeof drawing.style?.fillOpacity === "number" ? drawing.style.fillOpacity : 0.14;
    const c = drawing.coordinates;
    const interactiveClass =
      !isPreview && activeTool === "select"
        ? drawing.locked
          ? "pointer-events-auto cursor-not-allowed"
          : "pointer-events-auto cursor-move"
        : "pointer-events-none";

    // 1. Horizontal Line
    if (drawing.type === "horizontal_line") {
      const price = Number(c.price);
      const y = priceToY(price);
      if (y === null || y < -20 || y > size.height + 20) return null;

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          {/* Wider invisible hit target */}
          <line
            x1={0}
            y1={y}
            x2={size.width}
            y2={y}
            stroke="transparent"
            strokeWidth={12}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={0}
            y1={y}
            x2={size.width}
            y2={y}
            stroke={color}
            strokeWidth={isSelected ? lineWidth + 0.8 : lineWidth}
            strokeDasharray={dashArray}
            className="pointer-events-none"
          />
          {drawing.text && (
            <g className="pointer-events-none">
              <rect
                x={8}
                y={y - 18}
                width={Math.max(70, drawing.text.length * 6.5 + 16)}
                height={16}
                rx={3}
                fill="#101722"
                fillOpacity={0.9}
                stroke={color}
                strokeWidth={0.75}
              />
              <text
                x={14}
                y={y - 7}
                fill={color}
                fontSize={10}
                fontFamily="var(--font-mono)"
                fontWeight={600}
              >
                {drawing.text}
              </text>
            </g>
          )}
          {isSelected && (
            <circle
              cx={size.width * 0.5}
              cy={y}
              r={5}
              fill="#090D14"
              stroke="#00F2FE"
              strokeWidth={2}
              className="pointer-events-auto cursor-ns-resize"
              onPointerDown={(e) => startDrag(e, drawing, "p1")}
            />
          )}
        </g>
      );
    }

    // 2. Vertical Line
    if (drawing.type === "vertical_line") {
      const timeSec = normalizeTimestampSec(c.time);
      if (timeSec === null) return null;
      const x = timeToX(timeSec);
      if (x === null || x < -20 || x > size.width + 20) return null;
      const timeLabel = formatInTimezone(new Date(timeSec * 1000).toISOString(), timezone, {
        includeDate: true,
        includeSeconds: false,
        includeTz: false,
      });

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <line
            x1={x}
            y1={0}
            x2={x}
            y2={size.height}
            stroke="transparent"
            strokeWidth={12}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={x}
            y1={0}
            x2={x}
            y2={size.height}
            stroke={color}
            strokeWidth={isSelected ? lineWidth + 0.8 : lineWidth}
            strokeDasharray={dashArray}
            className="pointer-events-none"
          />
          <g className="pointer-events-none">
            <rect
              x={x - 52}
              y={size.height - 22}
              width={104}
              height={18}
              rx={3}
              fill="#101722"
              fillOpacity={0.92}
              stroke={color}
              strokeWidth={0.75}
            />
            <text
              x={x}
              y={size.height - 10}
              textAnchor="middle"
              fill={color}
              fontSize={9.5}
              fontFamily="var(--font-mono)"
            >
              {timeLabel}
            </text>
          </g>
          {isSelected && (
            <circle
              cx={x}
              cy={size.height * 0.5}
              r={5}
              fill="#090D14"
              stroke="#00F2FE"
              strokeWidth={2}
              className="pointer-events-auto cursor-ew-resize"
              onPointerDown={(e) => startDrag(e, drawing, "p1")}
            />
          )}
        </g>
      );
    }

    // 3. Text Note
    if (drawing.type === "text_note") {
      const timeSec = normalizeTimestampSec(c.time);
      const price = Number(c.price);
      if (timeSec === null) return null;
      const x = timeToX(timeSec);
      const y = priceToY(price);
      if (x === null || y === null) return null;
      const label = drawing.text || "Note";

      return (
        <g key={drawing.id} data-drawing-id={drawing.id} className={interactiveClass} onPointerDown={(e) => startDrag(e, drawing, "body")}>
          <rect
            x={x - 4}
            y={y - 16}
            width={Math.max(48, label.length * 6.8 + 16)}
            height={22}
            rx={4}
            fill="#141E2B"
            fillOpacity={0.92}
            stroke={isSelected ? "#00F2FE" : color}
            strokeWidth={isSelected ? 1.5 : 1}
          />
          <text
            x={x + 4}
            y={y - 2}
            fill={color}
            fontSize={11}
            fontFamily="var(--font-sans)"
            fontWeight={600}
          >
            {label}
          </text>
        </g>
      );
    }

    // 4. Two-Point Drawings (trendline, ray, rectangle, fibonacci, price_range, time_range)
    const t1 = normalizeTimestampSec(c.time1);
    const t2 = normalizeTimestampSec(c.time2);
    const p1 = Number(c.price1);
    const p2 = Number(c.price2);
    if (t1 === null || t2 === null || !Number.isFinite(p1) || !Number.isFinite(p2)) return null;

    const x1 = timeToX(t1);
    const x2 = timeToX(t2);
    const y1 = priceToY(p1);
    const y2 = priceToY(p2);
    if (x1 === null || x2 === null || y1 === null || y2 === null) return null;

    const renderHandles = () =>
      isSelected && !drawing.locked ? (
        <>
          <circle
            cx={x1}
            cy={y1}
            r={5}
            fill="#090D14"
            stroke="#00F2FE"
            strokeWidth={2}
            className="pointer-events-auto cursor-grab"
            onPointerDown={(e) => startDrag(e, drawing, "p1")}
          />
          <circle
            cx={x2}
            cy={y2}
            r={5}
            fill="#090D14"
            stroke="#00F2FE"
            strokeWidth={2}
            className="pointer-events-auto cursor-grab"
            onPointerDown={(e) => startDrag(e, drawing, "p2")}
          />
        </>
      ) : null;

    // 4a. Trendline
    if (drawing.type === "trendline") {
      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <line
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            stroke="transparent"
            strokeWidth={14}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            stroke={color}
            strokeWidth={isSelected ? lineWidth + 0.8 : lineWidth}
            strokeDasharray={dashArray}
            className="pointer-events-none"
          />
          {renderHandles()}
        </g>
      );
    }

    // 4b. Extended Ray
    if (drawing.type === "ray") {
      const end = computeExtendedRayEndpoint(x1, y1, x2, y2, size.width, size.height);
      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <line
            x1={x1}
            y1={y1}
            x2={end.x}
            y2={end.y}
            stroke="transparent"
            strokeWidth={14}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={x1}
            y1={y1}
            x2={end.x}
            y2={end.y}
            stroke={color}
            strokeWidth={isSelected ? lineWidth + 0.8 : lineWidth}
            strokeDasharray={dashArray}
            className="pointer-events-none"
          />
          <circle cx={x1} cy={y1} r={3} fill={color} className="pointer-events-none" />
          <circle cx={x2} cy={y2} r={3} fill={color} className="pointer-events-none" />
          {renderHandles()}
        </g>
      );
    }

    // 4c. Rectangle / Price Zone
    if (drawing.type === "rectangle") {
      const rx = Math.min(x1, x2);
      const ry = Math.min(y1, y2);
      const rw = Math.max(2, Math.abs(x2 - x1));
      const rh = Math.max(2, Math.abs(y2 - y1));
      const highP = Math.max(p1, p2);
      const lowP = Math.min(p1, p2);

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <rect
            x={rx}
            y={ry}
            width={rw}
            height={rh}
            fill={color}
            fillOpacity={fillOpacity}
            stroke={isSelected ? "#00F2FE" : color}
            strokeWidth={isSelected ? lineWidth + 0.5 : lineWidth}
            strokeDasharray={dashArray}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <text
            x={rx + 6}
            y={ry + 13}
            fill={color}
            fontSize={10}
            fontFamily="var(--font-mono)"
            fontWeight={600}
            className="pointer-events-none"
          >
            {drawing.text ? `${drawing.text} · ` : ""}${formatPrice(lowP, 3)}–${formatPrice(highP, 3)}
          </text>
          {renderHandles()}
        </g>
      );
    }

    // 4d. Fibonacci Retracement
    if (drawing.type === "fibonacci") {
      const levels = computeFibonacciLevels(p1, p2);
      const leftX = Math.min(x1, x2);
      const rightX = Math.max(x1, x2);
      const spanW = Math.max(60, rightX - leftX);
      const y382 = priceToY(levels[2].price);
      const y618 = priceToY(levels[4].price);

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          {/* Diagonal anchor spine */}
          <line
            x1={x1}
            y1={y1}
            x2={x2}
            y2={y2}
            stroke={color}
            strokeWidth={1}
            strokeDasharray="4 4"
            strokeOpacity={0.65}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          {/* Golden pocket shading (38.2% - 61.8%) */}
          {y382 !== null && y618 !== null && (
            <rect
              x={leftX}
              y={Math.min(y382, y618)}
              width={spanW}
              height={Math.abs(y618 - y382)}
              fill={color}
              fillOpacity={0.09}
              className={interactiveClass}
              onPointerDown={(e) => startDrag(e, drawing, "body")}
            />
          )}
          {levels.map((lvl) => {
            const ly = priceToY(lvl.price);
            if (ly === null) return null;
            const isGolden = lvl.ratio === 0.382 || lvl.ratio === 0.5 || lvl.ratio === 0.618;
            return (
              <g key={lvl.ratio} className="pointer-events-none">
                <line
                  x1={leftX}
                  y1={ly}
                  x2={leftX + spanW}
                  y2={ly}
                  stroke={isGolden ? color : "#94A3B8"}
                  strokeWidth={isGolden ? 1.25 : 0.8}
                  strokeOpacity={isGolden ? 0.9 : 0.55}
                />
                <text
                  x={leftX + spanW + 4}
                  y={ly + 3}
                  fill={isGolden ? color : "#94A3B8"}
                  fontSize={9.5}
                  fontFamily="var(--font-mono)"
                  fontWeight={isGolden ? 600 : 400}
                >
                  {lvl.label} ({formatPrice(lvl.price, 3)})
                </text>
              </g>
            );
          })}
          {renderHandles()}
        </g>
      );
    }

    // 4e. Price-Range Measurement
    if (drawing.type === "price_range") {
      const m = computePriceRangeMetrics(p1, p2);
      const boxColor = m.direction === "down" ? "#EF4444" : "#10B981";
      const rx = Math.min(x1, x2);
      const ry = Math.min(y1, y2);
      const rw = Math.max(24, Math.abs(x2 - x1));
      const rh = Math.max(4, Math.abs(y2 - y1));
      const midX = rx + rw / 2;
      const sign = m.deltaPrice >= 0 ? "+" : "";
      const label = `${sign}$${formatPrice(m.deltaPrice, 3)} (${sign}${m.deltaPercent.toFixed(2)}%) · ${sign}${m.points} pts`;

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <rect
            x={rx}
            y={ry}
            width={rw}
            height={rh}
            fill={boxColor}
            fillOpacity={0.14}
            stroke={isSelected ? "#00F2FE" : boxColor}
            strokeWidth={1.25}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={midX}
            y1={y1}
            x2={midX}
            y2={y2}
            stroke={boxColor}
            strokeWidth={1.5}
            className="pointer-events-none"
          />
          <g className="pointer-events-none">
            <rect
              x={midX - 104}
              y={m.direction === "down" ? ry + rh + 6 : ry - 26}
              width={208}
              height={20}
              rx={4}
              fill="#101722"
              fillOpacity={0.94}
              stroke={boxColor}
              strokeWidth={1}
            />
            <text
              x={midX}
              y={m.direction === "down" ? ry + rh + 19 : ry - 13}
              textAnchor="middle"
              fill={boxColor}
              fontSize={10}
              fontFamily="var(--font-mono)"
              fontWeight={600}
            >
              {label}
            </text>
          </g>
          {renderHandles()}
        </g>
      );
    }

    // 4f. Time-Range Measurement
    if (drawing.type === "time_range") {
      const m = computeTimeRangeMetrics(t1, t2, timeframe);
      const rx = Math.min(x1, x2);
      const ry = Math.min(y1, y2);
      const rw = Math.max(4, Math.abs(x2 - x1));
      const rh = Math.max(24, Math.abs(y2 - y1));
      const midX = rx + rw / 2;
      const midY = ry + rh / 2;
      const label = `${m.formattedDuration} · ${m.barCount} bars (${timeframe})`;

      return (
        <g key={drawing.id} data-drawing-id={drawing.id}>
          <rect
            x={rx}
            y={ry}
            width={rw}
            height={rh}
            fill="#06B6D4"
            fillOpacity={0.12}
            stroke={isSelected ? "#00F2FE" : "#06B6D4"}
            strokeWidth={1.25}
            className={interactiveClass}
            onPointerDown={(e) => startDrag(e, drawing, "body")}
          />
          <line
            x1={rx}
            y1={midY}
            x2={rx + rw}
            y2={midY}
            stroke="#06B6D4"
            strokeWidth={1.5}
            className="pointer-events-none"
          />
          <g className="pointer-events-none">
            <rect
              x={midX - 88}
              y={ry + rh + 6}
              width={176}
              height={20}
              rx={4}
              fill="#101722"
              fillOpacity={0.94}
              stroke="#06B6D4"
              strokeWidth={1}
            />
            <text
              x={midX}
              y={ry + rh + 19}
              textAnchor="middle"
              fill="#06B6D4"
              fontSize={10}
              fontFamily="var(--font-mono)"
              fontWeight={600}
            >
              {label}
            </text>
          </g>
          {renderHandles()}
        </g>
      );
    }

    return null;
  };

  const selectedDrawing = drawings.find((d) => d.id === selectedDrawingId) || null;

  const previewItem: DrawingItem | null =
    draft && draft.tool !== "select"
      ? {
          id: "__preview__",
          type: draft.tool,
          coordinates: {
            time1: draft.time1,
            price1: draft.price1,
            time2: draft.time2,
            price2: draft.price2,
          },
          style: {
            color: defaultColor,
            lineWidth: defaultLineWidth,
            lineStyle: "dashed",
            fillOpacity: 0.14,
          },
          visible: true,
        }
      : null;

  return (
    <>
      <svg
        ref={svgRef}
        className={`absolute inset-0 w-full h-full z-10 overflow-hidden ${
          activeTool !== "select" ? "pointer-events-auto cursor-crosshair" : "pointer-events-none"
        }`}
        onPointerDown={handleCanvasPointerDown}
        data-testid="drawing-overlay-svg"
      >
        {drawings.map((d) => renderDrawing(d, false))}
        {previewItem && renderDrawing(previewItem, true)}
      </svg>

      {/* Floating Drawing Property Inspector when a drawing is selected */}
      {selectedDrawing && (
        <div
          className="absolute top-2 left-1/2 -translate-x-1/2 z-30 bg-surface/95 border border-cyanAccent/40 rounded-lg shadow-2xl px-2.5 py-1.5 flex flex-wrap items-center gap-2 text-[10px] glass-panel select-none"
          data-testid="drawing-property-bar"
        >
          <span className="font-mono font-bold text-cyanAccent uppercase tracking-wider border-r border-surfaceBorder pr-2">
            {selectedDrawing.type.replace("_", " ")}
          </span>

          {/* Color Swatches */}
          <div className="flex items-center gap-1">
            {PROPERTY_COLORS.map((hex) => (
              <button
                key={hex}
                onClick={() =>
                  onUpdateDrawing(
                    {
                      ...selectedDrawing,
                      style: { ...selectedDrawing.style, color: hex },
                    },
                    true
                  )
                }
                className={`w-3.5 h-3.5 rounded-full border transition-transform hover:scale-110 ${
                  (selectedDrawing.style?.color || defaultColor).toLowerCase() === hex.toLowerCase()
                    ? "border-white scale-110"
                    : "border-transparent"
                }`}
                style={{ backgroundColor: hex }}
                aria-label={`Set drawing color ${hex}`}
              />
            ))}
          </div>

          {/* Line Width */}
          <select
            value={Number(selectedDrawing.style?.lineWidth) || 1.5}
            onChange={(e) =>
              onUpdateDrawing(
                {
                  ...selectedDrawing,
                  style: { ...selectedDrawing.style, lineWidth: Number(e.target.value) },
                },
                true
              )
            }
            className="bg-background border border-surfaceBorder rounded px-1.5 py-0.5 text-slate-200 font-mono focus:outline-none"
            aria-label="Drawing line width"
          >
            <option value={1}>1px</option>
            <option value={1.5}>1.5px</option>
            <option value={2}>2px</option>
            <option value={3}>3px</option>
          </select>

          {/* Line Style */}
          <select
            value={(selectedDrawing.style?.lineStyle as IndicatorLineStyle) || "solid"}
            onChange={(e) =>
              onUpdateDrawing(
                {
                  ...selectedDrawing,
                  style: {
                    ...selectedDrawing.style,
                    lineStyle: e.target.value as IndicatorLineStyle,
                  },
                },
                true
              )
            }
            className="bg-background border border-surfaceBorder rounded px-1.5 py-0.5 text-slate-200 font-mono focus:outline-none"
            aria-label="Drawing line style"
          >
            <option value="solid">Solid</option>
            <option value="dashed">Dashed</option>
            <option value="dotted">Dotted</option>
          </select>

          {/* Editable Label */}
          <input
            type="text"
            value={selectedDrawing.text || ""}
            placeholder="Label..."
            onChange={(e) =>
              onUpdateDrawing(
                {
                  ...selectedDrawing,
                  text: e.target.value,
                },
                false
              )
            }
            onBlur={() => onUpdateDrawing(selectedDrawing, true)}
            className="w-24 bg-background border border-surfaceBorder rounded px-1.5 py-0.5 text-slate-200 font-mono focus:border-cyanAccent focus:outline-none"
            aria-label="Drawing label"
          />

          {/* Visibility / Lock / Delete / Close */}
          <div className="flex items-center gap-0.5 border-l border-surfaceBorder pl-1.5">
            <button
              onClick={() =>
                onUpdateDrawing(
                  { ...selectedDrawing, visible: selectedDrawing.visible === false ? true : false },
                  true
                )
              }
              className="p-1 rounded text-slate-400 hover:text-slate-100 hover:bg-surfaceHover"
              title={selectedDrawing.visible === false ? "Show drawing" : "Hide drawing"}
              aria-label="Toggle drawing visibility"
            >
              {selectedDrawing.visible === false ? (
                <EyeOff className="w-3.5 h-3.5" />
              ) : (
                <Eye className="w-3.5 h-3.5" />
              )}
            </button>
            <button
              onClick={() =>
                onUpdateDrawing(
                  { ...selectedDrawing, locked: !selectedDrawing.locked },
                  true
                )
              }
              className={`p-1 rounded hover:bg-surfaceHover ${
                selectedDrawing.locked ? "text-amber-400" : "text-slate-400 hover:text-slate-100"
              }`}
              title={selectedDrawing.locked ? "Unlock drawing" : "Lock drawing"}
              aria-label="Toggle drawing lock"
            >
              {selectedDrawing.locked ? (
                <Lock className="w-3.5 h-3.5" />
              ) : (
                <Unlock className="w-3.5 h-3.5" />
              )}
            </button>
            <button
              onClick={() => onDeleteDrawing(selectedDrawing.id)}
              className="p-1 rounded text-slate-400 hover:text-tradeRed hover:bg-tradeRed/10"
              title="Delete selected drawing (Delete)"
              aria-label="Delete selected drawing"
              data-testid="btn-delete-selected-drawing"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => onSelectDrawing(null)}
              className="p-1 rounded text-slate-500 hover:text-slate-200"
              title="Deselect (Esc)"
              aria-label="Deselect drawing"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}
    </>
  );
}
