/** @type {import('tailwindcss').Config} */
const config = {
  content: ["./src/**/*.{js,jsx,ts,tsx}"],
  theme: {
    extend: {
      colors: {
        paper: "#F6F8F9",
        surface: "#FFFFFF",
        rule: "#DCE3E8",
        ink: "#18222B",
        muted: "#566573",
        teal: {
          DEFAULT: "#0F6E6E",
          hover: "#0B5858",
          soft: "#EBF4F4",
        },
        leave: "#A66300",
        danger: "#A82A2A",
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', '"Segoe UI"', "system-ui", "-apple-system", "sans-serif"],
        mono: ['"IBM Plex Mono"', '"Cascadia Code"', "ui-monospace", "SFMono-Regular", "monospace"],
      },
      animation: {
        "ring-subtle": "ringSubtle 1.8s ease-out infinite",
      },
      keyframes: {
        ringSubtle: {
          "0%": { transform: "scale(1)", opacity: "0.45" },
          "100%": { transform: "scale(1.32)", opacity: "0" },
        },
      },
    },
  },
  plugins: [],
};

export default config;
