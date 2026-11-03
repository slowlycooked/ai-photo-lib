/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        // framed-sheet 设计令牌（样稿审定版 seed 948287548）
        // 主操作：近黑；唯一强调色（数据/选中）为深青 accent
        primary: "#1d1f20",
        "primary-pressed": "#33363a",
        // 语义
        danger: "#c4242a",
        "danger-pressed": "#a11d22",
        accent: "#1b6c80",
        "accent-tint": "#e3eef1",
        positive: "#1e7b4f",
        // 语义色（修复存量未定义类名）
        secondary: "#5d5a53",
        success: "#1e7b4f",
        warning: "#92400e",
        // 表面：石色相框 + 白色工作面板
        canvas: "#ffffff",
        "surface-soft": "#f5f5f3",
        "surface-card": "#f4f4f1",
        "secondary-bg": "#eae9e4",
        "secondary-pressed": "#d8d6cf",
        "surface-dark": "#161512",
        hairline: "#e7e6e1",
        // 文字三级
        ink: "#161512",
        "ink-soft": "#2a2925",
        body: "#33322d",
        charcoal: "#161512",
        mute: "#5d5a53",
        ash: "#666460",
        stone: "#cfcdc6",
        // Focus
        "focus-outer": "#1b6c80",
      },
      borderRadius: {
        // 三档圆角：控件 6 / 卡片与照片 8 / 面板与浮层 16
        sm: "6px",
        md: "8px",
        lg: "16px",
      },
      fontFamily: {
        sans: [
          "IBM Plex Sans",
          "Inter",
          "-apple-system",
          "system-ui",
          "PingFang SC",
          "Microsoft YaHei",
          "Segoe UI",
          "sans-serif",
        ],
        mono: [
          "IBM Plex Mono",
          "ui-monospace",
          "SF Mono",
          "Menlo",
          "monospace",
        ],
      },
      fontSize: {
        // Typography scale from DESIGN.md
        "display-xl": ["70px", { lineHeight: "1.1", letterSpacing: "-1.2px", fontWeight: "600" }],
        "display-lg": ["44px", { lineHeight: "1.15", letterSpacing: "-0.8px", fontWeight: "700" }],
        "heading-xl": ["28px", { lineHeight: "1.2", letterSpacing: "-1.2px", fontWeight: "700" }],
        "heading-lg": ["22px", { lineHeight: "1.25", fontWeight: "600" }],
        "heading-md": ["18px", { lineHeight: "1.3", fontWeight: "600" }],
        "body-md": ["16px", { lineHeight: "1.4" }],
        "body-sm": ["14px", { lineHeight: "1.4" }],
        "caption-md": ["12px", { lineHeight: "1.5", fontWeight: "500" }],
        "caption-sm": ["13px", { lineHeight: "1.4" }],
        "btn-md": ["14px", { lineHeight: "1", fontWeight: "600" }],
        "btn-sm": ["12px", { lineHeight: "1", fontWeight: "600" }],
      },
    },
  },
  plugins: [],
};
