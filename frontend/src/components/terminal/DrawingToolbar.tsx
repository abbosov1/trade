"use client";

import React, { useState } from "react";
import { DrawingItem, DrawingToolMode, Timeframe } from "@/lib/types";
import { roundXauPrice } from "@/lib/drawings";
import {
  MousePointer2,
  Minus,
  SeparatorVertical,
  TrendingUp,
  MoveUpRight,
  Square,
  GitCommitHorizontal,
  ArrowUpDown,
  ArrowLeftRight,
  Undo2,
  Redo2,
  Trash2,
  Save,
  Check,
  Plus,
  AlertTriangle,
} from "lucide-react";

export interface DrawingToolbarProps {
  symbol: string;
  timeframe: Timeframe;
  drawings: DrawingItem[];
  onAddDrawing: (drawing: DrawingItem) => void;
  onClearDrawings: () => void;
  isSaving?: boolean;
  // Phase 15.2 Interactive Tool Props
  activeTool?: DrawingToolMode;
  onSelectTool?: (tool: DrawingToolMode) => void;
  canUndo?: boolean;
  canRedo?: boolean;
  onUndo?: () => void;
  onRedo?: () => void;
  currentPrice?: number;
  confirmClear?: boolean;
}

interface ToolButtonDef {
  id: DrawingToolMode;
  label: string;
  shortcut: string;
  icon: React.ComponentType<{ className?: string }>;
}

const DRAWING_TOOLS: ToolButtonDef[] = [
  { id: "select", label: "Select / Move", shortcut: "Esc", icon: MousePointer2 },
  { id: "horizontal_line", label: "Horizontal Line", shortcut: "Alt+H", icon: Minus },
  { id: "vertical_line", label: "Vertical Line", shortcut: "Alt+V", icon: SeparatorVertical },
  { id: "trendline", label: "Trendline", shortcut: "Alt+T", icon: TrendingUp },
  { id: "ray", label: "Extended Ray", shortcut: "Alt+Y", icon: MoveUpRight },
  { id: "rectangle", label: "Rectangle / Zone", shortcut: "Alt+B", icon: Square },
  { id: "fibonacci", label: "Fibonacci Retracement", shortcut: "Alt+F", icon: GitCommitHorizontal },
  { id: "price_range", label: "Price Range Measure", shortcut: "Alt+M", icon: ArrowUpDown },
  { id: "time_range", label: "Time Range Measure", shortcut: "Alt+D", icon: ArrowLeftRight },
];

export function DrawingToolbar({
  drawings,
  onAddDrawing,
  onClearDrawings,
  isSaving,
  activeTool = "select",
  onSelectTool,
  canUndo = false,
  canRedo = false,
  onUndo,
  onRedo,
  currentPrice,
  confirmClear = false,
}: DrawingToolbarProps) {
  const [levelPrice, setLevelPrice] = useState<string>(
    currentPrice && currentPrice > 0 ? currentPrice.toFixed(3) : "3640.000"
  );
  const [levelText, setLevelText] = useState<string>("Key Level");
  const [showAddModal, setShowAddModal] = useState<boolean>(false);
  const [showClearConfirm, setShowClearConfirm] = useState<boolean>(false);

  const handleOpenAddModal = () => {
    if (!showAddModal && currentPrice && currentPrice > 0) {
      setLevelPrice(currentPrice.toFixed(3));
    }
    setShowAddModal(!showAddModal);
  };

  const handleCreateHorizontalLine = () => {
    const price = parseFloat(levelPrice);
    if (isNaN(price) || price <= 0) return;

    const newDrawing: DrawingItem = {
      id: `draw_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      type: "horizontal_line",
      coordinates: { price: roundXauPrice(price) },
      style: { color: "#D4AF37", lineWidth: 1.5, lineStyle: "solid" },
      text: levelText || "Price Level",
      visible: true,
      locked: false,
      created_at: new Date().toISOString(),
    };

    onAddDrawing(newDrawing);
    setShowAddModal(false);
  };

  const handleClearClick = () => {
    if (confirmClear) {
      setShowClearConfirm(true);
    } else {
      onClearDrawings();
    }
  };

  const handleConfirmClear = () => {
    onClearDrawings();
    setShowClearConfirm(false);
  };

  return (
    <div className="relative bg-terminal-subtle/85 border border-surfaceBorder rounded-md px-2 py-1 flex flex-wrap items-center justify-between text-xs gap-2 shrink-0 select-none z-20">
      {/* Left: Tool Palette */}
      <div className="flex items-center gap-1 overflow-x-auto min-w-0">
        {onSelectTool && (
          <div
            className="flex items-center gap-0.5 bg-background/80 border border-surfaceBorder rounded p-0.5 mr-1"
            role="toolbar"
            aria-label="Chart Drawing Tools"
          >
            {DRAWING_TOOLS.map((tool) => {
              const Icon = tool.icon;
              const isActive = activeTool === tool.id;
              return (
                <button
                  key={tool.id}
                  onClick={() => onSelectTool(tool.id)}
                  className={`p-1.5 rounded transition-colors ${
                    isActive
                      ? "bg-cyanAccent/20 text-cyanAccent border border-cyanAccent/40"
                      : "text-slate-400 hover:text-slate-100 hover:bg-surfaceHover border border-transparent"
                  }`}
                  title={`${tool.label} (${tool.shortcut})`}
                  aria-label={tool.label}
                  aria-pressed={isActive}
                  data-testid={`tool-${tool.id}`}
                >
                  <Icon className="w-3.5 h-3.5" />
                </button>
              );
            })}
          </div>
        )}

        {/* Active Tool Hint & Count */}
        <span className="font-semibold text-slate-300 text-[10px] uppercase tracking-wide font-mono whitespace-nowrap px-1">
          Chart Annotations ({drawings.length})
        </span>
        {activeTool !== "select" && (
          <span className="hidden md:inline text-[10px] text-cyanAccent font-mono bg-cyanAccent/10 border border-cyanAccent/30 px-1.5 py-0.5 rounded whitespace-nowrap">
            Click chart to place · Esc to cancel
          </span>
        )}
      </div>

      {/* Right: Undo/Redo, Exact Level Entry, Clear with Confirmation, Persistence Status */}
      <div className="flex items-center gap-1.5 shrink-0">
        {onUndo && onRedo && (
          <div className="flex items-center gap-0.5 border-r border-surfaceBorder pr-1.5">
            <button
              onClick={onUndo}
              disabled={!canUndo}
              className="p-1 rounded text-slate-400 hover:text-slate-100 hover:bg-surfaceHover disabled:opacity-30 disabled:pointer-events-none transition-colors"
              title="Undo (Ctrl+Z)"
              aria-label="Undo drawing"
              data-testid="btn-undo"
            >
              <Undo2 className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={onRedo}
              disabled={!canRedo}
              className="p-1 rounded text-slate-400 hover:text-slate-100 hover:bg-surfaceHover disabled:opacity-30 disabled:pointer-events-none transition-colors"
              title="Redo (Ctrl+Y)"
              aria-label="Redo drawing"
              data-testid="btn-redo"
            >
              <Redo2 className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Exact Numeric Price Level Entry */}
        <button
          onClick={handleOpenAddModal}
          className="flex items-center gap-1 px-2 py-1 rounded bg-background border border-surfaceBorder text-slate-300 hover:text-gold hover:border-gold/50 transition-colors text-[10px] whitespace-nowrap"
          title="Add exact numeric horizontal price level"
        >
          <Plus className="w-3 h-3 text-gold" />
          <span className="hidden sm:inline">Add Price Level</span>
        </button>

        {/* Clear All Button */}
        {drawings.length > 0 && (
          <div className="relative">
            <button
              onClick={handleClearClick}
              className="flex items-center gap-1 px-2 py-1 rounded bg-background border border-surfaceBorder text-slate-400 hover:text-tradeRed hover:border-tradeRed/40 transition-colors text-[10px] whitespace-nowrap"
              data-testid="btn-clear-drawings"
            >
              <Trash2 className="w-3 h-3" />
              <span>Clear</span>
            </button>

            {showClearConfirm && (
              <div
                className="absolute right-0 top-full mt-1.5 w-60 bg-surface border border-tradeRed/40 rounded-lg shadow-2xl p-3 z-50 glass-panel space-y-2"
                data-testid="clear-confirm-popover"
              >
                <div className="flex items-center gap-1.5 text-tradeRed text-[11px] font-semibold">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                  <span>Clear all {drawings.length} drawings?</span>
                </div>
                <p className="text-[10px] text-slate-400 leading-relaxed">
                  You can still recover them with Undo (Ctrl+Z) during this session.
                </p>
                <div className="flex items-center justify-end gap-1.5">
                  <button
                    onClick={() => setShowClearConfirm(false)}
                    className="px-2 py-1 rounded bg-background border border-surfaceBorder text-slate-300 hover:text-white text-[10px]"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={handleConfirmClear}
                    className="px-2.5 py-1 rounded bg-tradeRed text-white font-semibold text-[10px] hover:bg-red-500"
                    data-testid="btn-confirm-clear"
                  >
                    Confirm Clear
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Persistence Indicator */}
        <div className="hidden sm:flex items-center gap-1 text-[10px] text-slate-500 pl-1.5 border-l border-surfaceBorder font-mono whitespace-nowrap">
          {isSaving ? (
            <span className="flex items-center gap-1 text-amber-400">
              <Save className="w-3 h-3 animate-spin" /> Saving...
            </span>
          ) : (
            <span className="flex items-center gap-1 text-slate-400">
              <Check className="w-3 h-3 text-emerald-400" /> Persisted
            </span>
          )}
        </div>
      </div>

      {/* Exact Price Level Input Dropdown */}
      {showAddModal && (
        <div className="absolute top-full right-2 mt-1.5 bg-surface border border-surfaceBorder rounded-lg shadow-2xl p-3 z-50 glass-panel flex flex-col gap-2 w-60">
          <span className="text-[11px] font-semibold text-slate-100 font-mono">
            Add Horizontal Level (XAUUSD)
          </span>
          <div className="flex flex-col gap-1">
            <label className="text-[9px] text-slate-400 uppercase font-semibold">
              Price ($/oz · 3 decimals)
            </label>
            <input
              type="number"
              step="0.001"
              value={levelPrice}
              onChange={(e) => setLevelPrice(e.target.value)}
              className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-100 text-xs font-mono focus:outline-none focus:border-gold"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label className="text-[9px] text-slate-400 uppercase font-semibold">Label / Note</label>
            <input
              type="text"
              value={levelText}
              onChange={(e) => setLevelText(e.target.value)}
              className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-100 text-xs focus:outline-none focus:border-gold"
            />
          </div>
          <div className="flex items-center justify-end gap-1.5 pt-1">
            <button
              onClick={() => setShowAddModal(false)}
              className="px-2 py-1 rounded bg-background border border-surfaceBorder text-slate-400 hover:text-slate-200 text-[10px]"
            >
              Cancel
            </button>
            <button
              onClick={handleCreateHorizontalLine}
              className="px-2.5 py-1 rounded bg-gold text-black font-semibold text-[10px] hover:bg-gold-light"
            >
              Save Level
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
