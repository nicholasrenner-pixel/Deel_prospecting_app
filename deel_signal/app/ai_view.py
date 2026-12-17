"""Shared bits for AI drafts on the pages: the write button, who wrote it, and cited claims."""

from __future__ import annotations

from typing import TypeVar

import streamlit as st
from pydantic import BaseModel

from deel_signal.ai import llm
from deel_signal.app.ui import skeleton
from deel_signal.core.models import Company
from deel_signal.core.scoring import SIGNAL_LABELS

T = TypeVar("T", bound=BaseModel)


def md(text: str) -> str:
    return text.replace("$", r"\$")  # a bare $ starts LaTeX in Streamlit markdown


def draft(task: llm.Task[T], key: str) -> llm.Draft[T] | None:
    """The draft to show. With a key set, also a Write/Rewrite button (put it in a header row)."""
    d = llm.draft(task)
    if not llm.has_key():
        return d
    label = "Rewrite" if d and d.by_claude else "Write with Claude"
    if st.button(label, key=key, icon=":material/auto_awesome:",
                 help="Calls Claude with this account's signals. The answer is cached, so "
                      "showing it again is free."):
        writing = st.empty()
        with writing.container():
            st.caption("Claude is writing. This takes 10 to 30 seconds.")
            st.html(skeleton(4, "Claude is writing"))
        try:
            d = llm.draft(task, write=True)
        finally:
            writing.empty()
    return d


def status(d: llm.Draft[T] | None, what: str) -> None:
    if d is None:
        st.caption(f"Not written yet. Claude writes the {what} from the signals on this page "
                   "and cites each one.")
    elif d.note:
        st.warning(f"{d.note} Showing the template draft instead.", icon=":material/warning:")
    elif not d.by_claude:
        st.caption(f"Template {what}, built from the signals: no Anthropic key is set. Add "
                   "`ANTHROPIC_API_KEY` to `.env` and Claude writes it instead.")
    else:
        r = d.run
        st.caption(md(f"Written by {r.model} on {r.created_at:%b %d, %H:%M} UTC · "
                      f"{r.input_tokens:,} tokens in, {r.output_tokens:,} out · "
                      f"${r.cost_usd:.4f}" + (" · shown from cache, free" if d.cached else "")))


def cited(claim: llm.Claim, c: Company) -> str:
    """The claim as markdown, followed by a link to each signal it cites."""
    by_id = {str(s.id): s for s in c.signals}
    links = [f"[{SIGNAL_LABELS[s.type]}]({s.evidence_url})"
             for i in claim.signal_ids if (s := by_id.get(i))]
    return md(claim.text) + (f" ({', '.join(links)})" if links else "")
