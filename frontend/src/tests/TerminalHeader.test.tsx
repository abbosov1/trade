import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { TerminalHeader } from "@/components/terminal/TerminalHeader";
import { QuoteData } from "@/lib/types";

describe("TerminalHeader", () => {
  const mockQuote: QuoteData = {
    symbol: "XAUUSD",
    timestamp: "2026-02-10T14:00:00Z",
    bid: 2650.10,
    ask: 2650.35,
    spread: 0.25,
    last_price: 2650.20,
    session: "London / New York Overlap",
  };

  it("renders instrument symbol, quote, and safety badge", () => {
    const onTimeframeChange = vi.fn();
    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={onTimeframeChange}
        quote={mockQuote}
      />
    );

    expect(screen.getByText("XAUUSD")).toBeInTheDocument();
    expect(screen.getByText("2,650.10")).toBeInTheDocument(); // BID
    expect(screen.getByText("2,650.35")).toBeInTheDocument(); // ASK
    expect(screen.getByText("$0.25")).toBeInTheDocument(); // SPREAD
    expect(screen.getByText("London / New York Overlap")).toBeInTheDocument();
    expect(screen.getByText("LOCAL SIMULATION ONLY")).toBeInTheDocument();
  });

  it("handles timeframe selection changes", () => {
    const onTimeframeChange = vi.fn();
    render(
      <TerminalHeader
        symbol="XAUUSD"
        timeframe="M5"
        onTimeframeChange={onTimeframeChange}
        quote={mockQuote}
      />
    );

    const h1Button = screen.getByText("H1");
    fireEvent.click(h1Button);
    expect(onTimeframeChange).toHaveBeenCalledWith("H1");
  });
});
