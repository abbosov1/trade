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
        background: "#080b11",
        surface: "#0f141d",
        surfaceHover: "#161c28",
        surfaceBorder: "#1e2638",
        gold: {
          DEFAULT: "#d4af37",
          light: "#e8c85a",
          dark: "#a8841a",
          subtle: "rgba(212, 175, 55, 0.12)",
        },
        tradeGreen: {
          DEFAULT: "#10b981",
          subtle: "rgba(16, 185, 129, 0.15)",
        },
        tradeRed: {
          DEFAULT: "#ef4444",
          subtle: "rgba(239, 68, 68, 0.15)",
        },
        tradeAmber: {
          DEFAULT: "#f59e0b",
          subtle: "rgba(245, 158, 11, 0.15)",
        },
      },
      fontFamily: {
        mono: ["var(--font-mono)", "JetBrains Mono", "Consolas", "monospace"],
        sans: ["var(--font-sans)", "Inter", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};

export default config;
