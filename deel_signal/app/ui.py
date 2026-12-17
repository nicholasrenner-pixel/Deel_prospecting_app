"""Shared UI pieces: temperature badges, score rings, HOT cards, loaders and the demo pacing.

Every component is shown, in each of its states, on the Styleguide page. Styles live in
static/app.css and read the tokens in design.py.
"""

from __future__ import annotations

import html
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Literal

import streamlit as st

from deel_signal.app.design import HEAT, css_variables
from deel_signal.core.battlecards import Battlecard
from deel_signal.core.models import Temperature, utcnow

CSS = Path(__file__).parent / "static" / "app.css"
TEMPERATURE_COLOR: dict[Temperature, str] = {
    "HOT": "red", "WARM": "orange", "COLD": "blue", "NURTURE": "green", "DISQUALIFIED": "gray",
}
StepState = Literal["done", "running", "waiting", "skipped", "failed"]
STEP_LABEL: dict[StepState, str] = {"done": "done", "running": "running", "waiting": "waiting",
                                     "skipped": "skipped", "failed": "failed"}


def inject_css() -> None:
    """Tokens and styles, once per run (style-only st.html takes no space on the page)."""
    st.html(f"<style>{css_variables()}\n{CSS.read_text(encoding='utf-8')}</style>")


def temp_badge(t: Temperature) -> str:
    """Markdown badge for a temperature, e.g. ':red-badge[HOT]'."""
    return f":{TEMPERATURE_COLOR[t]}-badge[{t}]"


def heat_pill(t: Temperature) -> str:
    """HTML pill in the temperature's heat color."""
    return f'<span class="ds-heat ds-heat-{t.lower()}">{t}</span>'


def score_ring(score: float, t: Temperature, size: int = 52) -> str:
    """HTML ring that fills to the score in the temperature's color, with the number inside."""
    n = round(score)
    return (f'<span class="ds-ring" role="img" aria-label="Score {n} of 100, {t}" '
            f'style="--ds-score:{n}; --ds-ring-color:{HEAT[t][0]}; width:{size}px; '
            f'height:{size}px; font-size:{size * 0.3:.0f}px">{n}</span>')


def _status(drawing: str, label: str) -> str:
    return (f'<div class="ds-loader" role="status" aria-live="polite">{drawing}'
            f"<span>{html.escape(label)}</span></div>")


def radar(label: str) -> str:
    """Discovery is scanning sources."""
    return _status('<div class="ds-radar" aria-hidden="true"><i></i><i></i><i></i></div>', label)


def globe(label: str) -> str:
    """A web search across companies is running."""
    return _status('<div class="ds-globe" aria-hidden="true"></div>', label)


def skeleton(lines: int = 3, label: str = "Loading") -> str:
    """Placeholder lines while a block loads."""
    bars = "".join("<span></span>" for _ in range(lines))
    return (f'<div class="ds-skeleton" role="status" aria-live="polite">'
            f'<span class="ds-sr-only">{html.escape(label)}</span>{bars}</div>')


def waterfall(steps: list[tuple[str, StepState]], label: str = "Contact waterfall") -> str:
    """Provider-by-provider progress, e.g. [("Apollo", "done"), ("Hunter", "running")]."""
    items = "".join(f'<li class="{state}">{html.escape(name)} '
                    f'<span class="ds-muted">{STEP_LABEL[state]}</span></li>'
                    for name, state in steps)
    return (f'<div role="status" aria-live="polite" aria-label="{html.escape(label)}">'
            f'<ul class="ds-waterfall">{items}</ul></div>')


def step_state(status: str) -> StepState:
    """A pipeline stage status ('pending', 'running', 'done: 72/100', 'error: ...') as a step."""
    for prefix, state in (("pending", "waiting"), ("running", "running"), ("skipped", "skipped"),
                          ("done", "done")):
        if status.startswith(prefix):
            return state  # type: ignore[return-value]
    return "failed"


def ember() -> str:
    """A one-off burst of sparks; decorative only (the toast carries the message)."""
    sparks = [(-60, -40), (-30, -70), (0, -80), (30, -70), (60, -40), (-45, -10), (45, -10)]
    return ('<div class="ds-ember" aria-hidden="true">'
            + "".join(f'<i style="--dx:{x}px; --dy:{y}px; animation-delay:{i * 40}ms"></i>'
                      for i, (x, y) in enumerate(sparks)) + "</div>")


def typewriter(text: str, words_per_tick: int = 3) -> Iterator[str]:
    """For st.write_stream: reveals text a few words at a time, about a second in all."""
    words = text.split(" ")
    delay = min(0.03, 1.0 / max(1, len(words) / words_per_tick))
    for i in range(0, len(words), words_per_tick):
        yield " ".join(words[i:i + words_per_tick]) + " "
        time.sleep(delay)


def slow(seconds: float = 1.5) -> None:
    """With ?slow=1 in the URL, wait so a demo audience can see the loaders. Otherwise nothing."""
    if st.query_params.get("slow") == "1":
        st.session_state["slow"] = True
    if st.session_state.get("slow"):
        time.sleep(seconds)


def show_battlecard(card: Battlecard) -> None:
    """Their claim (quoted, with the source), Deel's sourced facts, questions and one objection."""
    st.markdown(f"**{card.name}** :gray-badge[{card.category}]")
    if card.claim:
        cl = card.claim
        st.markdown(f'They say: "{cl.quote}" ([source]({cl.source_url}), checked '
                    f"{cl.last_verified:%b %d, %Y})" + (f". {cl.note}" if cl.note else ""))
    elif card.todo:
        st.caption(f":material/pending: {card.todo}"
                   + (f" ([their site]({card.source_url}))" if card.source_url else ""))
    st.markdown("Deel: " + "; ".join(f"[{f.claim}]({f.source_url})" for f in card.facts())
                + "\n\nLead with: " + ", ".join(p.name for p in card.products()))
    st.markdown("Ask:\n" + "\n".join(f"- {q}" for q in card.questions))
    st.markdown(f'If they say "{card.objection.they_say}"\n\n> {card.objection.you_say}')


def ago(at: datetime, now: datetime | None = None) -> str:
    """'just now', '5 min ago', '3 h ago', '2 d ago'."""
    secs = ((now or utcnow()) - at).total_seconds()
    if secs >= 86400:
        return f"{int(secs // 86400)} d ago"
    if secs >= 3600:
        return f"{int(secs // 3600)} h ago"
    if secs >= 60:
        return f"{int(secs // 60)} min ago"
    return "just now"
