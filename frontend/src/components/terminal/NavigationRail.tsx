"use client";

import React from "react";
import Link from "next/link";
import {
  LineChart,
  ListOrdered,
  Globe2,
  Database,
  FlaskConical,
  GitFork,
  ShieldCheck,
  Briefcase,
  FileText,
  Settings,
  ChevronLeft,
  ChevronRight,
  Cpu,
} from "lucide-react";

export type NavItemKey =
  | "trading"
  | "watchlist"
  | "overview"
  | "research"
  | "strategy"
  | "validation"
  | "ml_research"
  | "risk"
  | "paper"
  | "reports"
  | "settings";

interface NavigationRailProps {
  isOpen: boolean;
  onToggle: () => void;
  activeItem: NavItemKey;
  onSelectItem: (item: NavItemKey) => void;
  isMobileOverlay?: boolean;
}

interface NavItemDef {
  key: NavItemKey;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  badge?: string;
  badgeColor?: string;
  href?: string;
}

const NAV_ITEMS: NavItemDef[] = [
  {
    key: "trading",
    label: "Trading Workspace",
    icon: LineChart,
    badge: "LIVE",
    badgeColor: "bg-emerald-950/50 text-emerald-300 border-emerald-800/40",
  },
  {
    key: "watchlist",
    label: "Multi-Asset Watchlist",
    icon: ListOrdered,
  },
  {
    key: "overview",
    label: "Market Overview",
    icon: Globe2,
  },
  {
    key: "research",
    label: "Research Datasets",
    icon: Database,
    badge: "Rev 3",
    badgeColor: "bg-blue-950/50 text-blue-300 border-blue-800/40",
  },
  {
    key: "strategy",
    label: "Experiments & Lab",
    icon: FlaskConical,
    badge: "15.4",
    badgeColor: "bg-cyan-950/50 text-cyan-300 border-cyan-800/40",
  },
  {
    key: "validation",
    label: "Walk-Forward & Leakage",
    icon: GitFork,
    badge: "15.4.4",
    badgeColor: "bg-cyan-950/50 text-cyan-300 border-cyan-800/40",
  },
  {
    key: "ml_research",
    label: "ML Research Infra",
    icon: Cpu,
    badge: "16.0",
    badgeColor: "bg-cyan-950/50 text-cyan-300 border-cyan-800/40",
  },
  {
    key: "risk",
    label: "Risk & Governance",
    icon: ShieldCheck,
  },
  {
    key: "paper",
    label: "Paper Execution",
    icon: Briefcase,
    badge: "Sim",
    badgeColor: "bg-amber-950/50 text-amber-300 border-amber-800/40",
  },
  {
    key: "reports",
    label: "Audits & Reliability",
    icon: FileText,
  },
  {
    key: "settings",
    label: "System Settings",
    icon: Settings,
    href: "/admin",
  },
];

export function NavigationRail({
  isOpen,
  onToggle,
  activeItem,
  onSelectItem,
  isMobileOverlay = false,
}: NavigationRailProps) {
  if (isMobileOverlay && !isOpen) {
    return null;
  }

  return (
    <aside
      className={`${
        isMobileOverlay
          ? "fixed inset-y-0 left-0 z-50 w-60 shadow-2xl"
          : `${isOpen ? "w-52" : "w-13"} hidden lg:flex shrink-0`
      } flex flex-col border-r border-surfaceBorder bg-terminal-subtle/95 backdrop-blur-md transition-[width] duration-200 select-none z-20`}
    >
      {/* Rail Header */}
      <div className="flex items-center justify-between px-3 py-2 border-b border-surfaceBorder h-10 shrink-0">
        {isOpen && (
          <div className="flex items-center gap-2 min-w-0">
            <Cpu className="w-4 h-4 text-cyanAccent shrink-0" />
            <span className="text-[11px] font-bold tracking-wider uppercase text-slate-200 font-mono truncate">
              QUANT DESK
            </span>
          </div>
        )}
        <button
          onClick={onToggle}
          className={`p-1 rounded text-slate-400 hover:text-white hover:bg-surfaceHover transition-colors ${
            !isOpen ? "mx-auto" : ""
          }`}
          title={isOpen ? "Collapse Navigation Rail" : "Expand Navigation Rail"}
          aria-label="Toggle rail"
        >
          {isOpen ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
        </button>
      </div>

      {/* Navigation Links */}
      <nav className="flex-1 py-2 px-1.5 space-y-0.5 overflow-y-auto">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeItem === item.key;

          const content = (
            <div
              className={`flex items-center gap-2.5 px-2.5 py-1.5 rounded-md text-xs font-medium transition-colors ${
                isActive
                  ? "bg-cyanAccent/15 text-cyanAccent border border-cyanAccent/35 font-semibold"
                  : "text-slate-400 hover:text-slate-100 hover:bg-surfaceHover border border-transparent"
              } ${!isOpen ? "justify-center px-2" : ""}`}
              title={!isOpen ? item.label : undefined}
            >
              <Icon
                className={`w-4 h-4 shrink-0 ${
                  isActive ? "text-cyanAccent" : "text-slate-400 group-hover:text-slate-200"
                }`}
              />
              {isOpen && (
                <div className="flex-1 flex items-center justify-between overflow-hidden gap-1">
                  <span className="truncate">{item.label}</span>
                  {item.badge && (
                    <span
                      className={`text-[9px] font-mono px-1 py-0.5 rounded border uppercase font-semibold shrink-0 ${
                        item.badgeColor || "bg-slate-800 text-slate-300 border-slate-700"
                      }`}
                    >
                      {item.badge}
                    </span>
                  )}
                </div>
              )}
            </div>
          );

          if (item.href) {
            return (
              <Link
                key={item.key}
                href={item.href}
                onClick={() => isMobileOverlay && onToggle()}
                className="block group"
              >
                {content}
              </Link>
            );
          }

          return (
            <button
              key={item.key}
              onClick={() => {
                onSelectItem(item.key);
                if (isMobileOverlay) onToggle();
              }}
              className="w-full text-left group block"
            >
              {content}
            </button>
          );
        })}
      </nav>

      {/* Rail Footer */}
      <div className="p-2 border-t border-surfaceBorder text-[10px] text-slate-500 font-mono shrink-0">
        {isOpen ? (
          <div className="flex flex-col gap-0.5 px-1">
            <span className="text-slate-300 font-semibold">TERMINAL v15.1</span>
            <span className="text-slate-500">EXNESS SPOT FEED</span>
          </div>
        ) : (
          <div className="flex justify-center" title="Platform v15.1">
            <span className="w-2 h-2 rounded-full bg-emerald-500" />
          </div>
        )}
      </div>
    </aside>
  );
}
