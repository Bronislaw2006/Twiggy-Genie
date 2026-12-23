import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        ink: "#172321",
        leaf: "#22745c",
        cream: "#f6f7f1",
      },
      boxShadow: {
        card: "0 24px 80px rgba(27, 55, 45, 0.10)",
      },
    },
  },
  plugins: [],
};

export default config;
