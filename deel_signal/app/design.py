"""Design tokens: the one place colors, spacing, radii, shadows, layers and motion are defined.

.streamlit/config.toml uses the same colors (tests/test_design.py keeps them in step), and
static/app.css reads the rest through the CSS variables that css_variables() writes.
"""

from __future__ import annotations

from typing import Literal

from deel_signal.core.models import Temperature

Mode = Literal["light", "dark"]

# Mirrors [theme.light], [theme.dark] and their sidebars in .streamlit/config.toml. One accent,
# for actions. Text colors pass WCAG AA (4.5:1) on their backgrounds; see tests/test_design.py.
# The accent is never used for text in dark mode (3.6:1 there): links use the link color.
COLORS: dict[Mode, dict[str, str]] = {
    "light": {
        "bg": "#F8FAFC", "secondary": "#F1F5F9", "border": "#E2E8F0", "text": "#0F172A",
        "link": "#1D4ED8", "accent": "#2563EB", "good": "#15803D", "warn": "#C2410C",
        "bad": "#B91C1C", "sidebar_bg": "#0F172A", "sidebar_secondary": "#1E293B",
        "sidebar_text": "#E2E8F0", "sidebar_link": "#93C5FD", "sidebar_accent": "#60A5FA",
    },
    "dark": {
        "bg": "#0B1120", "secondary": "#111827", "border": "#1F2937", "text": "#E2E8F0",
        "link": "#60A5FA", "accent": "#2563EB", "good": "#4ADE80", "warn": "#FB923C",
        "bad": "#F87171", "sidebar_bg": "#020617", "sidebar_secondary": "#1E293B",
        "sidebar_text": "#E2E8F0", "sidebar_link": "#93C5FD", "sidebar_accent": "#60A5FA",
    },
}
ACCENT_TEXT = "#FFFFFF"  # on the accent: primary buttons

# Heat colors are for temperature only. White text on each passes AA in both modes.
HEAT: dict[Temperature, tuple[str, str]] = {  # (from, to): HOT is a gradient
    "HOT": ("#C2410C", "#B91C1C"),
    "WARM": ("#B45309", "#B45309"),
    "COLD": ("#1D4ED8", "#1D4ED8"),
    "NURTURE": ("#0F766E", "#0F766E"),
    "DISQUALIFIED": ("#6B7280", "#6B7280"),
}
HEAT_TEXT = "#FFFFFF"

SPACE = {str(n): f"{n * 4}px" for n in (1, 2, 3, 4, 5, 6, 8, 10, 12, 16)}  # 4px grid
RADIUS = {"sm": "6px", "md": "10px", "lg": "14px", "pill": "999px"}
SHADOW = {"sm": "0 1px 2px rgb(15 23 42 / 0.06)",
          "md": "0 4px 12px rgb(15 23 42 / 0.08)",
          "lg": "0 12px 32px rgb(15 23 42 / 0.12)"}
Z = {"base": "0", "raised": "10", "overlay": "100", "toast": "1000"}
MOTION = {"fast": "150ms", "base": "200ms", "slow": "250ms", "shimmer": "6s",
          "ease": "cubic-bezier(0.2, 0, 0, 1)"}
FONT = {"sans": "Inter", "mono": "JetBrains Mono"}


def css_variables() -> str:
    """The mode-independent tokens as CSS custom properties. Custom HTML takes its surfaces and
    borders from currentColor, which Streamlit already switches with the theme, so the same CSS
    works in light and dark mode without knowing which is on."""
    light = COLORS["light"]  # these read as non-text marks (3:1+) on both backgrounds
    lines = [f"--ds-accent: {light['accent']};", f"--ds-accent-text: {ACCENT_TEXT};",
             f"--ds-good: {light['good']};", f"--ds-bad: {light['bad']};",
             f"--ds-heat-text: {HEAT_TEXT};"]
    lines += [f"--ds-heat-{t.lower()}-from: {a}; --ds-heat-{t.lower()}-to: {b};"
              for t, (a, b) in HEAT.items()]
    lines += [f"--ds-space-{k}: {v};" for k, v in SPACE.items()]
    lines += [f"--ds-radius-{k}: {v};" for k, v in RADIUS.items()]
    lines += [f"--ds-shadow-{k}: {v};" for k, v in SHADOW.items()]
    lines += [f"--ds-z-{k}: {v};" for k, v in Z.items()]
    lines += [f"--ds-motion-{k}: {v};" for k, v in MOTION.items()]
    return ":root { " + " ".join(lines) + " }"


def contrast(fg: str, bg: str) -> float:
    """WCAG 2.x contrast ratio of two hex colors."""
    def lum(hex_: str) -> float:
        rgb = [int(hex_.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)
