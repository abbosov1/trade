import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { DrawingToolbar } from "@/components/terminal/DrawingToolbar";
import { DrawingItem } from "@/lib/types";

describe("DrawingToolbar", () => {
  const mockDrawings: DrawingItem[] = [
    {
      id: "draw_1",
      type: "horizontal_line",
      coordinates: { price: 2650.0 },
      text: "Support",
    },
  ];

  it("renders annotations count and triggers callbacks", () => {
    const onAdd = vi.fn();
    const onClear = vi.fn();

    render(
      <DrawingToolbar
        symbol="XAUUSD"
        timeframe="M5"
        drawings={mockDrawings}
        onAddDrawing={onAdd}
        onClearDrawings={onClear}
        isSaving={false}
      />
    );

    expect(screen.getByText("Chart Annotations (1)")).toBeInTheDocument();
    expect(screen.getByText("Persisted")).toBeInTheDocument();

    const clearButton = screen.getByText("Clear");
    fireEvent.click(clearButton);
    expect(onClear).toHaveBeenCalled();
  });
});
