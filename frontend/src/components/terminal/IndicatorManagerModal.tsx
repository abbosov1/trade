"use client";

import React, { useState } from "react";
import { IndicatorConfig, IndicatorLineStyle, IndicatorType } from "@/lib/types";
import {
  Eye,
  EyeOff,
  RotateCcw,
  Trash2,
  Settings2,
  Plus,
  X,
  Check,
  Activity,
  TrendingUp,
} from "lucide-react";

interface IndicatorManagerModalProps {
  isOpen: boolean;
  onClose: () => void;
  indicators: IndicatorConfig[];
  onChange: (updated: IndicatorConfig[]) => void;
  onRestoreDefaults: () => void;
}

const COLOR_SWATCHES = [
  "#06B6D4", // Cyan
  "#D4AF37", // Gold
  "#10B981", // Emerald
  "#F97316", // Orange
  "#A855F7", // Purple
  "#F59E0B", // Amber
  "#EF4444", // Rose
  "#E2E8F0", // Slate Light
];

export function IndicatorManagerModal({
  isOpen,
  onClose,
  indicators,
  onChange,
  onRestoreDefaults,
}: IndicatorManagerModalProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [addType, setAddType] = useState<IndicatorType>("SMA");

  if (!isOpen) return null;

  const updateIndicator = (id: string, patch: Partial<IndicatorConfig>) => {
    const next = indicators.map((ind) => {
      if (ind.id !== id) return ind;
      const merged = { ...ind, ...patch };
      // Auto-sync label when period/stdDev changes
      if (patch.period !== undefined || patch.stdDev !== undefined) {
        if (merged.type === "BB") {
          merged.label = `Bollinger Bands (${merged.period}, ${merged.stdDev ?? 2})`;
        } else {
          merged.label = `${merged.type} (${merged.period})`;
        }
      }
      // Enforce ATR strictly in separate pane
      merged.pane = merged.type === "ATR" ? "separate" : "overlay";
      return merged;
    });
    onChange(next);
  };

  const removeIndicator = (id: string) => {
    onChange(indicators.filter((i) => i.id !== id));
    if (editingId === id) setEditingId(null);
  };

  const handleAddIndicator = () => {
    const newId = `${addType.toLowerCase()}-${Date.now()}`;
    const defaultsByType: Record<IndicatorType, Omit<IndicatorConfig, "id">> = {
      SMA: {
        type: "SMA",
        label: "SMA (100)",
        period: 100,
        color: "#38BDF8",
        lineWidth: 1.5,
        lineStyle: "solid",
        enabled: true,
        visible: true,
        pane: "overlay",
      },
      EMA: {
        type: "EMA",
        label: "EMA (50)",
        period: 50,
        color: "#34D399",
        lineWidth: 1.5,
        lineStyle: "solid",
        enabled: true,
        visible: true,
        pane: "overlay",
      },
      BB: {
        type: "BB",
        label: "Bollinger Bands (20, 2)",
        period: 20,
        stdDev: 2,
        color: "#06B6D4",
        lineWidth: 1,
        lineStyle: "dashed",
        enabled: true,
        visible: true,
        pane: "overlay",
      },
      ATR: {
        type: "ATR",
        label: "ATR (14)",
        period: 14,
        color: "#F59E0B",
        lineWidth: 1.5,
        lineStyle: "solid",
        enabled: true,
        visible: true,
        pane: "separate",
      },
    };
    const nextInd: IndicatorConfig = { id: newId, ...defaultsByType[addType] };
    onChange([...indicators, nextInd]);
    setEditingId(newId);
  };

  const overlayIndicators = indicators.filter((i) => i.pane === "overlay");
  const separateIndicators = indicators.filter((i) => i.pane === "separate");

  const renderRow = (ind: IndicatorConfig) => {
    const isEditing = editingId === ind.id;

    return (
      <div
        key={ind.id}
        className={`rounded-md border transition-colors ${
          ind.enabled
            ? "bg-background/70 border-surfaceBorder"
            : "bg-background/30 border-surfaceBorder/50 opacity-75"
        }`}
      >
        {/* Summary Row */}
        <div className="flex items-center justify-between px-2.5 py-1.5 gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <input
              type="checkbox"
              checked={ind.enabled}
              onChange={(e) => updateIndicator(ind.id, { enabled: e.target.checked })}
              className="accent-cyanAccent cursor-pointer shrink-0"
              aria-label={`Enable ${ind.label}`}
            />
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: ind.color }}
            />
            <span className="text-[11px] font-mono font-medium text-slate-200 truncate">
              {ind.label}
            </span>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <button
              onClick={() => updateIndicator(ind.id, { visible: !ind.visible })}
              className={`p-1 rounded transition-colors ${
                ind.visible
                  ? "text-slate-300 hover:bg-surfaceHover"
                  : "text-slate-600 hover:text-slate-300 hover:bg-surfaceHover"
              }`}
              title={ind.visible ? "Hide series" : "Show series"}
              aria-label={`Toggle visibility for ${ind.label}`}
            >
              {ind.visible ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
            </button>
            <button
              onClick={() => setEditingId(isEditing ? null : ind.id)}
              className={`p-1 rounded transition-colors ${
                isEditing
                  ? "bg-cyanAccent/20 text-cyanAccent"
                  : "text-slate-400 hover:text-slate-100 hover:bg-surfaceHover"
              }`}
              title="Configure parameters & style"
              aria-label={`Configure ${ind.label}`}
            >
              <Settings2 className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => removeIndicator(ind.id)}
              className="p-1 rounded text-slate-500 hover:text-tradeRed hover:bg-tradeRed/10 transition-colors"
              title="Remove indicator"
              aria-label={`Remove ${ind.label}`}
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Inline Parameter & Appearance Editor */}
        {isEditing && (
          <div className="px-2.5 pb-2.5 pt-2 border-t border-surfaceBorder/70 space-y-2 text-[10px] bg-terminal-subtle/60">
            {/* Period & StdDev */}
            <div className="grid grid-cols-2 gap-2">
              <label className="flex flex-col gap-1">
                <span className="text-slate-400 font-semibold">Period</span>
                <input
                  type="number"
                  min={2}
                  max={500}
                  value={ind.period}
                  onChange={(e) => {
                    const val = Math.max(2, Math.min(500, Number(e.target.value) || 2));
                    updateIndicator(ind.id, { period: val });
                  }}
                  className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-100 font-mono text-[11px] focus:border-cyanAccent focus:outline-none"
                />
              </label>

              {ind.type === "BB" ? (
                <label className="flex flex-col gap-1">
                  <span className="text-slate-400 font-semibold">StdDev (σ)</span>
                  <input
                    type="number"
                    min={0.5}
                    max={5}
                    step={0.1}
                    value={ind.stdDev ?? 2}
                    onChange={(e) => {
                      const val = Math.max(0.5, Math.min(5, Number(e.target.value) || 2));
                      updateIndicator(ind.id, { stdDev: val });
                    }}
                    className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-100 font-mono text-[11px] focus:border-cyanAccent focus:outline-none"
                  />
                </label>
              ) : (
                <label className="flex flex-col gap-1">
                  <span className="text-slate-400 font-semibold">Line Width</span>
                  <select
                    value={ind.lineWidth}
                    onChange={(e) =>
                      updateIndicator(ind.id, { lineWidth: Number(e.target.value) })
                    }
                    className="bg-background border border-surfaceBorder rounded px-2 py-1 text-slate-100 font-mono text-[11px] focus:border-cyanAccent focus:outline-none"
                  >
                    <option value={1}>1.0 px</option>
                    <option value={1.5}>1.5 px</option>
                    <option value={2}>2.0 px</option>
                    <option value={3}>3.0 px</option>
                  </select>
                </label>
              )}
            </div>

            {/* Line Style */}
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400 font-semibold">Style</span>
              <div className="flex items-center gap-1">
                {(["solid", "dashed", "dotted"] as IndicatorLineStyle[]).map((st) => (
                  <button
                    key={st}
                    onClick={() => updateIndicator(ind.id, { lineStyle: st })}
                    className={`px-2 py-0.5 rounded capitalize border transition-colors ${
                      ind.lineStyle === st
                        ? "bg-cyanAccent/20 border-cyanAccent/50 text-cyanAccent font-semibold"
                        : "bg-background border-surfaceBorder text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {st}
                  </button>
                ))}
              </div>
            </div>

            {/* Color Swatches */}
            <div className="flex items-center justify-between gap-2">
              <span className="text-slate-400 font-semibold">Color</span>
              <div className="flex items-center gap-1.5">
                {COLOR_SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    onClick={() => updateIndicator(ind.id, { color: hex })}
                    className={`w-4 h-4 rounded-full border transition-transform hover:scale-110 flex items-center justify-center ${
                      ind.color.toLowerCase() === hex.toLowerCase()
                        ? "border-white scale-110"
                        : "border-transparent"
                    }`}
                    style={{ backgroundColor: hex }}
                    aria-label={`Color ${hex}`}
                  >
                    {ind.color.toLowerCase() === hex.toLowerCase() && (
                      <Check className="w-2.5 h-2.5 text-black" />
                    )}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div
      className="absolute right-0 top-full mt-1.5 w-80 max-w-[92vw] bg-surface border border-surfaceBorder rounded-lg shadow-2xl z-50 glass-panel flex flex-col max-h-[480px] overflow-hidden"
      data-testid="indicator-manager-modal"
    >
      {/* Header */}
      <div className="flex items-center justify-between px-3 py-2 border-b border-surfaceBorder bg-background/70">
        <span className="text-[11px] font-bold uppercase tracking-wider text-slate-100 font-mono">
          Indicator Manager
        </span>
        <div className="flex items-center gap-1">
          <button
            onClick={onRestoreDefaults}
            className="flex items-center gap-1 px-2 py-0.5 rounded text-[10px] text-slate-300 hover:text-gold hover:bg-surfaceHover border border-surfaceBorder transition-colors"
            title="Restore default indicators"
          >
            <RotateCcw className="w-3 h-3" />
            <span>Defaults</span>
          </button>
          <button
            onClick={onClose}
            className="p-1 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors"
            aria-label="Close Indicator Manager"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto p-2.5 space-y-3">
        {/* Price Overlays */}
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 px-1">
            <TrendingUp className="w-3 h-3 text-cyanAccent" />
            <span>Price Overlays</span>
          </div>
          {overlayIndicators.map(renderRow)}
        </div>

        {/* Separate Pane Oscillators */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between px-1">
            <div className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400">
              <Activity className="w-3 h-3 text-amber-400" />
              <span>Separate Pane Oscillators</span>
            </div>
            <span className="text-[9px] font-mono text-amber-400/80">OFF PRICE SCALE</span>
          </div>
          {separateIndicators.map(renderRow)}
        </div>
      </div>

      {/* Add Custom Indicator Footer */}
      <div className="px-2.5 py-2 border-t border-surfaceBorder bg-background/70 flex items-center gap-1.5">
        <select
          value={addType}
          onChange={(e) => setAddType(e.target.value as IndicatorType)}
          className="flex-1 bg-surface border border-surfaceBorder rounded px-2 py-1 text-[11px] font-mono text-slate-200 focus:outline-none focus:border-cyanAccent"
          aria-label="Indicator Type to Add"
        >
          <option value="SMA">Simple Moving Avg (SMA)</option>
          <option value="EMA">Exponential Moving Avg (EMA)</option>
          <option value="BB">Bollinger Bands (BB)</option>
          <option value="ATR">Average True Range (ATR)</option>
        </select>
        <button
          onClick={handleAddIndicator}
          className="flex items-center gap-1 px-2.5 py-1 rounded bg-cyanAccent/20 border border-cyanAccent/50 text-cyanAccent hover:bg-cyanAccent/30 font-semibold text-[11px] transition-colors shrink-0"
        >
          <Plus className="w-3.5 h-3.5" />
          <span>Add</span>
        </button>
      </div>
    </div>
  );
}
