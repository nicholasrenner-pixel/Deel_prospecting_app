"""Design tokens, theme, contrast and the shared components."""

import tomllib
from datetime import timedelta
from pathlib import Path
from typing import get_args

import pytest

from deel_signal.app import ui
from deel_signal.app.design import ACCENT_TEXT, COLORS, HEAT, HEAT_TEXT, contrast, css_variables
from deel_signal.core.models import Temperature, utcnow

ROOT = Path(__file__).parents[1]
THEME = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
TOML = {"bg": "backgroundColor", "secondary": "secondaryBackgroundColor", "border": "borderColor",
        "text": "textColor", "link": "linkColor", "accent": "primaryColor", "good": "greenColor",
        "warn": "orangeColor", "bad": "redColor"}
SIDEBAR = {"sidebar_bg": "backgroundColor", "sidebar_secondary": "secondaryBackgroundColor",
           "sidebar_text": "textColor", "sidebar_link": "linkColor",
           "sidebar_accent": "primaryColor"}


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_theme_file_matches_the_tokens(mode: str) -> None:
    c = COLORS[mode]  # type: ignore[index]
    assert {k: THEME[mode][v] for k, v in TOML.items()} == {k: c[k] for k in TOML}
    assert {k: THEME[mode]["sidebar"][v] for k, v in SIDEBAR.items()} == {k: c[k] for k in SIDEBAR}


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_text_colors_pass_wcag_aa(mode: str) -> None:
    c = COLORS[mode]  # type: ignore[index]
    for fg, bg in [("text", "bg"), ("text", "secondary"), ("link", "bg"), ("good", "bg"),
                   ("warn", "bg"), ("bad", "bg"), ("sidebar_text", "sidebar_bg"),
                   ("sidebar_text", "sidebar_secondary"), ("sidebar_link", "sidebar_bg")]:
        assert contrast(c[fg], c[bg]) >= 4.5, (mode, fg, bg)
    assert contrast(ACCENT_TEXT, c["accent"]) >= 4.5  # primary button labels
    assert contrast(c["accent"], c["bg"]) >= 3  # focus rings and controls: non-text, 3:1


def test_heat_colors_pass_with_white_text() -> None:
    for t, (a, b) in HEAT.items():
        assert contrast(HEAT_TEXT, a) >= 4.5 and contrast(HEAT_TEXT, b) >= 4.5, t


def test_contrast_math() -> None:
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21)
    assert contrast("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)


def test_fonts_are_self_hosted_with_their_licenses() -> None:
    fonts = ROOT / "deel_signal" / "app" / "static" / "fonts"
    for face in THEME["fontFaces"]:
        path = fonts / Path(face["url"]).name
        assert path.read_bytes()[:4] == b"wOF2", path
    assert {THEME["font"], THEME["codeFont"]} == {"Inter", "JetBrains Mono"}
    assert (fonts / "OFL-Inter.txt").exists() and (fonts / "OFL-JetBrainsMono.txt").exists()


def test_css_respects_reduced_motion_and_shows_focus() -> None:
    css = ui.CSS.read_text(encoding="utf-8")
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert ":focus-visible" in css
    assert "--ds-heat-hot-from" in css_variables()
    # DOMPurify drops a whole style element whose text matches <[/\w]: one stray "<" and the
    # app silently loses every style.
    assert "<" not in css and "<" not in css_variables()
    assert len(css.encode()) < 15_000  # every loader together stays tiny


def test_components() -> None:
    ring = ui.score_ring(74.6, "WARM")
    assert 'aria-label="Score 75 of 100, WARM"' in ring and "--ds-score:75" in ring
    temps: list[Temperature] = list(get_args(Temperature))
    assert all(f"ds-heat-{t.lower()}" in ui.heat_pill(t) for t in temps)
    for loader in (ui.radar("Scanning"), ui.globe("Searching"), ui.skeleton(2, "Loading"),
                   ui.waterfall([("Apollo", "done")])):
        assert 'role="status"' in loader and 'aria-live="polite"' in loader
    assert ui.radar("<b>") .count("&lt;b&gt;") == 1  # labels are escaped
    assert [ui.step_state(s) for s in ("pending", "running", "done: 72/100", "skipped: x",
                                       "error: timeout")] == \
        ["waiting", "running", "done", "skipped", "failed"]
    text = "Hi Dana, saw the Brazil roles. Worth 15 minutes?"
    assert "".join(ui.typewriter(text)).strip() == text
    now = utcnow()
    assert [ui.ago(now - timedelta(seconds=s), now) for s in (5, 300, 7200, 172800)] == \
        ["just now", "5 min ago", "2 h ago", "2 d ago"]
