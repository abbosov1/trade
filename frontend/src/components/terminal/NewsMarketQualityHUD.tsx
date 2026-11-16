"use client";

import React from "react";
import { NewsStatusData } from "@/lib/types";
import { formatPrice } from "@/lib/chart-utils";
import {
  Calendar,
  AlertTriangle,
  Zap,
  CheckCircle,
  Radio,
  Flame,
  Clock,
  ShieldX,
} from "lucide-react";

interface NewsMarketQualityHUDProps {
  data?: NewsStatusData;
  isLoading?: boolean;
}

export function NewsMarketQualityHUD({ data, isLoading }: NewsMarketQualityHUDProps) {
  if (isLoading) {
    return (
      <div className="bg-surface border border-surfaceBorder rounded-lg p-4 animate-pulse text-xs">
        <div className="h-4 bg-slate-800 rounded w-1/3 mb-3" />
        <div className="h-16 bg-slate-800 rounded w-full" />
      </div>
    );
  }

  const providerStatus = data?.provider_status || "HEALTHY";
  const blackoutState = data?.blackout_state || "OUTSIDE_BLACKOUT";
  const isTradingBlocked = data?.is_trading_blocked ?? false;
  const isSpreadSurgeActive = data?.is_spread_surge_active ?? false;
  const currentSpread = data?.current_spread ?? 0.25;
  const baselineSpread = data?.baseline_spread ?? 0.25;
  const expansionRatio = data?.expansion_ratio ?? 1.0;
  const upcomingEvents = data?.upcoming_events || [];

  return (
    <div className="bg-surface border border-surfaceBorder rounded-lg p-3.5 flex flex-col gap-3 text-xs">
      {/* Title & Feed Health */}
      <div className="flex items-center justify-between pb-2 border-b border-surfaceBorder">
        <div className="flex items-center gap-2">
          <Calendar className="w-4 h-4 text-gold" />
          <h2 className="font-semibold text-slate-200 uppercase tracking-wide text-[11px]">
            News Blackout & Spread Quality
          </h2>
        </div>

        <div className="flex items-center gap-1.5">
          <Radio
            className={`w-3 h-3 ${
              providerStatus === "HEALTHY"
                ? "text-emerald-400 animate-pulse"
                : "text-red-400"
            }`}
          />
          <span className="text-[10px] font-mono text-slate-400">
            {providerStatus === "HEALTHY" ? "CALENDAR HEALTHY" : "FEED STALE/UNAVAILABLE"}
          </span>
        </div>
      </div>

      {/* Blackout Window & Spread Surge Cards */}
      <div className="grid grid-cols-2 gap-2">
        {/* Blackout State Card */}
        <div
          className={`border rounded p-2 flex flex-col justify-between ${
            isTradingBlocked
              ? "bg-red-950/30 border-red-800/60 text-red-300"
              : "bg-background border-surfaceBorder text-slate-300"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-[10px] text-slate-500 uppercase">Blackout Status</span>
            {isTradingBlocked ? (
              <ShieldX className="w-3.5 h-3.5 text-tradeRed" />
            ) : (
              <CheckCircle className="w-3.5 h-3.5 text-tradeGreen" />
            )}
          </div>
          <div className="mt-1">
            <span
              className={`font-mono text-xs font-bold ${
                isTradingBlocked ? "text-tradeRed" : "text-tradeGreen"
              }`}
            >
              {blackoutState}
            </span>
            <p className="text-[9px] text-slate-500 mt-0.5 leading-tight">
              {isTradingBlocked
                ? "Trading strictly blocked by news window"
                : "Normal operation outside blackout window"}
            </p>
          </div>
        </div>

        {/* Spread Surge Card */}
        <div
          className={`border rounded p-2 flex flex-col justify-between ${
            isSpreadSurgeActive
              ? "bg-amber-950/30 border-amber-800/60 text-amber-300"
              : "bg-background border-surfaceBorder text-slate-300"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-[10px] text-slate-500 uppercase">Spread Quality</span>
            {isSpreadSurgeActive ? (
              <Flame className="w-3.5 h-3.5 text-amber-400 animate-bounce" />
            ) : (
              <Zap className="w-3.5 h-3.5 text-emerald-400" />
            )}
          </div>
          <div className="mt-1 font-mono text-xs">
            <div className="flex items-baseline justify-between">
              <span className="font-bold text-slate-200">
                ${formatPrice(currentSpread, 2)}
              </span>
              <span
                className={`text-[10px] font-semibold ${
                  expansionRatio >= 1.5 ? "text-amber-400" : "text-emerald-400"
                }`}
              >
                {expansionRatio.toFixed(2)}x
              </span>
            </div>
            <p className="text-[9px] text-slate-500 mt-0.5 leading-tight">
              Baseline: ${formatPrice(baselineSpread, 2)} (60-obs median)
            </p>
          </div>
        </div>
      </div>

      {/* Upcoming High-Impact Macroeconomic Events */}
      <div className="bg-background border border-surfaceBorder rounded p-2.5 flex flex-col gap-1.5">
        <div className="flex items-center justify-between text-[10px] text-slate-400">
          <span className="uppercase font-semibold text-slate-400">Upcoming High-Impact Events</span>
          <span className="font-mono text-slate-500">UTC Schedule</span>
        </div>

        {upcomingEvents.length === 0 ? (
          <span className="text-slate-500 text-[10px]">No scheduled high-impact events.</span>
        ) : (
          <div className="space-y-1 pt-0.5">
            {upcomingEvents.slice(0, 3).map((event) => {
              const eventDate = new Date(event.scheduled_at_utc);
              const formattedUtc = eventDate.toISOString().replace("T", " ").substring(0, 16) + " UTC";

              return (
                <div
                  key={event.event_id}
                  className="bg-surface border border-surfaceBorder rounded px-2 py-1 flex items-center justify-between text-[10px]"
                >
                  <div className="flex items-center gap-1.5">
                    <span className="px-1 rounded bg-red-950 text-red-300 font-bold text-[9px] border border-red-900/60">
                      {event.currency}
                    </span>
                    <span className="text-slate-300 font-medium truncate max-w-[140px]">
                      {event.event_name}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 text-slate-400 font-mono text-[9px]">
                    <Clock className="w-2.5 h-2.5 text-slate-500" />
                    <span>{formattedUtc}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
