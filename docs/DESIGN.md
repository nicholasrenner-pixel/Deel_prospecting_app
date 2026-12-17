# Design

The rules behind how Deel Signal looks. Every component and token is on the **Styleguide**
page (Compliance section of the sidebar), in light and dark mode.

## Where things live

| What | File |
|---|---|
| Tokens: colors, heat colors, spacing, radii, shadows, layers, motion, fonts | `deel_signal/app/design.py` |
| Streamlit theme (light, dark, sidebars) | `.streamlit/config.toml`, kept equal to the tokens by `tests/test_design.py` |
| Custom styles | `deel_signal/app/static/app.css`, reading the tokens as `--ds-*` variables |
| Components | `deel_signal/app/ui.py` |
| Fonts | `deel_signal/app/static/fonts/`: Inter and JetBrains Mono, SIL OFL, self-hosted |

## Rules

- **One accent.** Blue `#2563EB` means "you can act on this": primary buttons, focus rings,
  links (as `link`), the map scale. Nothing decorative is blue.
- **Heat colors mean temperature, and nothing else.** HOT is an orange-to-red gradient; WARM is
  amber, COLD blue, NURTURE teal, DISQUALIFIED gray. White text passes AA on all of them.
- **Contrast.** Body text, links, and status colors pass WCAG AA (4.5:1) on their backgrounds
  in both modes; the test computes it. In dark mode, the accent is 3.6:1 against the
  background, which is fine for controls and focus rings (3:1) but not for text. That's why
  links use the lighter link color.
- **The sidebar is dark slate in both modes**, so navigation reads as one stable frame.
- **Light and dark.** Streamlit's own System / Light / Dark switch (app menu, Settings) picks
  the theme and remembers it in the browser. Custom HTML mixes its surfaces and borders from
  `currentColor`, so the same CSS works in both modes without knowing which one is on.
- **Motion** runs 150 to 250 ms, except the HOT sweep (6 s, slow on purpose) and loaders.
  `prefers-reduced-motion: reduce` turns off every animation and transition. Nothing depends
  on motion to make sense.
- **Focus is always visible:** a 2 px accent outline on `:focus-visible`.
- **Loaders say what they're doing.** Each has `role="status"`, `aria-live="polite"` and a
  text label; the drawing is `aria-hidden`. Add `?slow=1` to the URL to slow pages down so an
  audience can see them.

## Components

| Component | Use it for |
|---|---|
| `temp_badge(t)` | A temperature in markdown text |
| `heat_pill(t)` | A temperature in HTML (cards, the account header) |
| `score_ring(score, t)` | The score out of 100, in the temperature's color |
| HOT card | `st.container(border=True, key="ds_hot_...")`; the key gives it the slow sweep |
| `radar(label)` | Discovery scanning websites, job boards and press pages |
| `globe(label)` | A web search for companies |
| `skeleton(lines, label)` | A block that's loading, such as a Claude draft |
| `waterfall(steps)` | Stage-by-stage or provider-by-provider progress |
| `typewriter(text)` | With `st.write_stream`, to reveal a short text |
| `ember()` + `st.toast` | An account just turned HOT. The toast carries the message; the sparks are decoration |

## Two Streamlit gotchas

`st.html` runs DOMPurify, which:

1. **drops a whole `<style>` block if its text contains `<` followed by a letter or a slash.**
   So `app.css` must never contain a less-than sign, which rules out `@property` rules with
   `syntax: "<number>"`. A test checks this.
2. **strips SVG.** The score ring is a masked `conic-gradient`, and the loaders are plain
   elements with CSS.

## Keyboard

- **Ctrl+K** (Cmd+K on a Mac) opens Search: any account, contact or page, by typing part of
  its name.
- **Tab** and **Shift+Tab** move between controls. **Esc** closes a dialog.
- Call mode (Phase 3) adds its own keys. Streamlit shortcuts can't use punctuation, so the
  cheatsheet key is `H`, not `?`.
