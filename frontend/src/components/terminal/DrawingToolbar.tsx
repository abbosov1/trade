"use client";

import React, { useState } from "react";
import { DrawingItem, Timeframe } from "@/lib/types";
import {
  PenTool,
  Minus,
  TrendingUp,
  Trash2,
  Save,
  Check,
} from "lucide-react";

interface DrawingToolbarProps {
  symbol: string;
  timeframe: Timeframe;
  drawings: DrawingItem[];
  onAddDrawing: (drawing: DrawingItem) => void;
  onClearDrawings: () => void;
  isSaving?: boolean;
}

export function DrawingToolbar({
  symbol,
  timeframe,
  drawings,
  onAddDrawing,
  onClearDrawings,
  isSaving,
}: DrawingToolbarProps) {
  const [levelPrice, setLevelPrice] = useState<string>("2650.00");
  const [levelText, setLevelText] = useState<string>("Key Level");
  const [showAddModal, setShowAddModal] = useState<boolean>(false);

  const handleCreateHorizontalLine = () => {
    const price = parseFloat(levelPrice);
    if (isNaN(price) || price <= 0) return;

    const newDrawing: DrawingItem = {
      id: `draw_${Date.now()}`,
      type: "horizontal_line",
      coordinates: { price },
      style: { color: "#d4af37", lineWidth: 1 },
      text: levelText || "Price Level",
      created_at: new Date().toISOString(),
    };

    onAddDrawing(newDrawing);
    setShowAddModal(false);
  };

  return (
    <div className="bg-surface border border-surfaceBorder rounded-lg p-2.5 flex items-center justify-between text-xs gap-3">
      <div className="flex items-center gap-2">
        <PenTool className="w-3.5 h-3.5 text-gold" />
        <span className="font-semibold text-slate-300 text-[11px] uppercase tracking-wide">
          Chart Annotations ({drawings.length})
        </span>
      </div>

      <div className="flex items-center gap-2">
        {/* Add Horizontal Level Button */}
        <button
          onClick={() => setShowAddModal(!showAddModal)}
          className="flex items-center gap-1 px-2.5 py-1 rounded bg-background border border-surfaceBorder text-slate-300 hover:text-gold hover:border-gold/50 transition-colors text-[10px]"
        >
          <Minus className="w-3 h-3 text-gold" />
          <span>Add Price Level</span>
        </button>

        {/* Clear All Button */}
        {drawings.length > 0 && (
          <button
            onClick={onClearDrawings}
            className="flex items-center gap-1 px-2 py-1 rounded bg-background border border-surfaceBorder text-slate-400 hover:text-red-400 hover:border-red-500/40 transition-colors text-[10px]"
          >
            <Trash2 className="w-3 h-3" />
            <span>Clear</span>
          </button>
        )}

        {/* Save indicator */}
        <div className="flex items-center gap-1 text-[10px] text-slate-500 pl-2 border-l border-surfaceBorder font-mono">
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

      {/* Level Input Dropdown */}
      {showAddModal && (
        <div className="absolute top-12 right-4 bg-surface border border-surfaceBorder rounded shadow-xl p-3 z-30 flex flex-col gap-2 w-56">
          <span className="text-[10px] font-semibold text-slate-200">
            Add Horizontal Price Level
          </span>
          <div className="flex flex-col gap-1">
            <label className="text-[9px] text-slate-400">Price ($/oz)</label>
            <input
              type="number"
              step="0.50"
              value={levelPrice}
              onChange={(e) => setLevelPrice(e.target.value)}
              className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 text-xs font-mono"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label className="text-[9px] text-slate-400">Label / Note</label>
            <input
              type="text"
              value={levelText}
              onChange={(e) => setLevelText(e.target.value)}
              className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-200 text-xs"
            />
          </div>
          <div className="flex items-center justify-end gap-1.5 pt-1">
            <button
              onClick={() => setShowAddModal(false)}
              className="px-2 py-0.5 rounded bg-background text-slate-400 text-[10px]"
            >
              Cancel
            </button>
            <button
              onClick={handleCreateHorizontalLine}
              className="px-2.5 py-0.5 rounded bg-gold text-black font-semibold text-[10px]"
            >
              Save Level
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
