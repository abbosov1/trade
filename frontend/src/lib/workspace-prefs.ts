import { ChartPreferences, IndicatorConfig, WorkspaceLayoutPreset } from "./types";

export const DEFAULT_INDICATORS_CONFIG: IndicatorConfig[] = [
  {
    id: "sma-20",
    type: "SMA",
    label: "SMA 20",
    period: 20,
    color: "#06B6D4",
    lineWidth: 1.5,
    lineStyle: "solid",
    enabled: true,
    visible: true,
    pane: "overlay",
  },
  {
    id: "sma-50",
    type: "SMA",
    label: "SMA 50",
    period: 50,
    color: "#D4AF37",
    lineWidth: 1.5,
    lineStyle: "solid",
    enabled: false,
    visible: true,
    pane: "overlay",
  },
  {
    id: "sma-200",
    type: "SMA",
    label: "SMA 200",
    period: 200,
    color: "#A855F7",
    lineWidth: 2,
    lineStyle: "solid",
    enabled: false,
    visible: true,
    pane: "overlay",
  },
  {
    id: "ema-9",
    type: "EMA",
    label: "EMA 9",
    period: 9,
    color: "#10B981",
    lineWidth: 1.5,
    lineStyle: "solid",
    enabled: false,
    visible: true,
    pane: "overlay",
  },
  {
    id: "ema-21",
    type: "EMA",
    label: "EMA 21",
    period: 21,
    color: "#F97316",
    lineWidth: 1.5,
    lineStyle: "solid",
    enabled: false,
    visible: true,
    pane: "overlay",
  },
  {
    id: "bb-20",
    type: "BB",
    label: "Bollinger Bands (20, 2)",
    period: 20,
    stdDev: 2,
    color: "#06B6D4",
    lineWidth: 1,
    lineStyle: "dashed",
    enabled: false,
    visible: true,
    pane: "overlay",
  },
  {
    id: "atr-14",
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
];

export const DEFAULT_CHART_PREFERENCES: ChartPreferences = {
  chartType: "candlestick",
  showGrid: true,
  showLastPriceLine: true,
  showVolume: true,
  indicators: DEFAULT_INDICATORS_CONFIG,
  defaultDrawingColor: "#D4AF37",
  defaultDrawingWidth: 1.5,
  defaultDrawingStyle: "solid",
};

export interface WorkspacePreferences {
  rightSidebarWidth: number;
  bottomDrawerHeight: number;
  layoutPreset: WorkspaceLayoutPreset;
}

export const DEFAULT_WORKSPACE_PREFERENCES: WorkspacePreferences = {
  rightSidebarWidth: 300,
  bottomDrawerHeight: 255,
  layoutPreset: "standard",
};

const CHART_PREFS_KEY = "quant_chart_prefs_v2";
const WORKSPACE_PREFS_KEY = "quant_workspace_prefs_v2";

export function loadChartPreferences(): ChartPreferences {
  if (typeof window === "undefined") return DEFAULT_CHART_PREFERENCES;
  try {
    const raw = window.localStorage.getItem(CHART_PREFS_KEY);
    if (!raw) return DEFAULT_CHART_PREFERENCES;
    const parsed = JSON.parse(raw);
    const indicators: IndicatorConfig[] = Array.isArray(parsed.indicators)
      ? parsed.indicators.map((ind: IndicatorConfig) => ({
          ...ind,
          // Enforce institutional rule: ATR is NEVER rendered on the main price scale
          pane: ind.type === "ATR" ? "separate" : "overlay",
        }))
      : DEFAULT_INDICATORS_CONFIG;
    return {
      ...DEFAULT_CHART_PREFERENCES,
      ...parsed,
      indicators,
    };
  } catch {
    return DEFAULT_CHART_PREFERENCES;
  }
}

export function saveChartPreferences(prefs: ChartPreferences): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(CHART_PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota errors
  }
}

export function loadWorkspacePreferences(): WorkspacePreferences {
  if (typeof window === "undefined") return DEFAULT_WORKSPACE_PREFERENCES;
  try {
    const raw = window.localStorage.getItem(WORKSPACE_PREFS_KEY);
    if (!raw) return DEFAULT_WORKSPACE_PREFERENCES;
    const parsed = JSON.parse(raw);
    return {
      rightSidebarWidth: Math.min(480, Math.max(240, Number(parsed.rightSidebarWidth) || 300)),
      bottomDrawerHeight: Math.min(520, Math.max(160, Number(parsed.bottomDrawerHeight) || 255)),
      layoutPreset: parsed.layoutPreset || "standard",
    };
  } catch {
    return DEFAULT_WORKSPACE_PREFERENCES;
  }
}

export function saveWorkspacePreferences(prefs: WorkspacePreferences): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(WORKSPACE_PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota errors
  }
}
