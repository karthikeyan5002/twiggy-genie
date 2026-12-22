import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        paper: "#FAF9F5",
        surface: "#FFFFFF",
        subtle: "#F3F1EC",
        hairline: "#E4E0D6",
        ink: "#1A1916",
        secondary: "#5B564E",
        muted: "#857F75",
        accent: {
          DEFAULT: "#C2410C",
          hover: "#9A3412",
          soft: "#FDF2EC",
          border: "#F0C8B6",
        },
        safe: "#166534",
        danger: "#991B1B",
        dangerSoft: "#FEF2F2",
      },
      fontFamily: {
        sans: ["var(--font-instrument-sans)", "system-ui", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Monaco", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};

export default config;
