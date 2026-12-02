import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        background: "#090D14",
        terminal: {
          bg: "#090D14",
          subtle: "#101722",
          surface: "#141E2B",
          elevated: "#1B2736",
          border: "#1E2B3C",
          borderSubtle: "rgba(255, 255, 255, 0.07)",
          muted: "#64748B",
          text: "#E2E8F0",
        },
        surface: "#141E2B",
        surfaceHover: "#1B2736",
        surfaceBorder: "#1E2B3C",
        gold: {
          DEFAULT: "#D4AF37",
          light: "#E8C85A",
          dark: "#A8841A",
          subtle: "rgba(212, 175, 55, 0.12)",
        },
        tradeGreen: {
          DEFAULT: "#10B981",
          light: "#34D399",
          subtle: "rgba(16, 185, 129, 0.15)",
        },
        tradeRed: {
          DEFAULT: "#EF4444",
          light: "#F87171",
          subtle: "rgba(239, 68, 68, 0.15)",
        },
        tradeAmber: {
          DEFAULT: "#F59E0B",
          light: "#FBBF24",
          subtle: "rgba(245, 158, 11, 0.15)",
        },
        cyanAccent: {
          DEFAULT: "#06B6D4",
          glow: "#00F2FE",
          subtle: "rgba(6, 182, 212, 0.15)",
        },
      },
      fontFamily: {
        mono: [
          "var(--font-mono)",
          "JetBrains Mono",
          "DejaVu Sans Mono",
          "Liberation Mono",
          "Consolas",
          "monospace",
        ],
        sans: [
          "var(--font-sans)",
          "Inter",
          "Lato",
          "Noto Sans",
          "system-ui",
          "sans-serif",
        ],
      },
      keyframes: {
        priceFlashUp: {
          "0%": { backgroundColor: "rgba(16, 185, 129, 0.35)", color: "#34D399" },
          "100%": { backgroundColor: "transparent" },
        },
        priceFlashDown: {
          "0%": { backgroundColor: "rgba(239, 68, 68, 0.35)", color: "#F87171" },
          "100%": { backgroundColor: "transparent" },
        },
        pulseGlow: {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.4" },
        },
      },
      animation: {
        flashUp: "priceFlashUp 0.8s ease-out",
        flashDown: "priceFlashDown 0.8s ease-out",
        pulseGlow: "pulseGlow 2s infinite ease-in-out",
      },
    },
  },
  plugins: [],
};

export default config;
