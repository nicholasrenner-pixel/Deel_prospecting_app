"""Styleguide: every shared component in each state, and the design tokens behind them."""

from typing import get_args

import streamlit as st

from deel_signal.app import ui
from deel_signal.app.design import COLORS, HEAT, HEAT_TEXT, MOTION, RADIUS, SPACE, contrast
from deel_signal.core.models import Temperature

st.title("Styleguide")
st.caption("The pieces every page is built from. Tokens live in `deel_signal/app/design.py`; "
           "styles in `deel_signal/app/static/app.css`. Switch light and dark mode from the "
           "app menu (top right, Settings) to check both.")

temps: list[Temperature] = list(get_args(Temperature))

with st.container(border=True):
    st.subheader("Temperature")
    st.html('<div class="ds-row">' + "".join(ui.heat_pill(t) for t in temps) + "</div>")
    st.markdown(" ".join(ui.temp_badge(t) for t in temps))
    st.caption("Pills for HTML cards, badges for markdown. Heat colors mean temperature only; "
               "the blue accent means an action.")
    st.html('<div class="ds-row">' + "".join(ui.score_ring(s, t) for s, t in
            [(91, "HOT"), (62, "WARM"), (30, "COLD"), (55, "NURTURE"), (8, "DISQUALIFIED")])
            + "</div>")

with st.container(border=True):
    st.subheader("HOT account card")
    with st.container(border=True, key="ds_hot_styleguide", width=300):
        st.html(f'<div class="ds-row">{ui.score_ring(88, "HOT")}'
                f"<div><strong>Quillstack</strong><br>{ui.heat_pill('HOT')}</div></div>")
        st.caption("Posted roles in Brazil and Poland, 4 days ago")
        st.caption("Lead with EOR, expand with Deel HR")
    st.caption("A bordered container with a key starting `ds_hot_` gets the slow sweep. "
               "It stops under reduced motion.")

with st.container(border=True):
    st.subheader("Loaders")
    a, b = st.columns(2)
    a.html(ui.radar("Scanning job boards and press pages"))
    b.html(ui.globe("Searching the web for matching companies"))
    a.html(ui.skeleton(3, "Loading accounts"))
    b.html(ui.waterfall([("Company website", "done"), ("Apollo", "failed"),
                         ("Hunter", "running"), ("People Data Labs", "waiting"),
                         ("Mock provider", "skipped")]))
    if st.button("Type out a draft", icon=":material/keyboard:"):
        st.write_stream(ui.typewriter(
            "Hi Dana, saw Quillstack posted engineering roles in Brazil and Poland this month. "
            "Hiring there usually means waiting for an entity. Worth 15 minutes next week?"))
    st.caption("Each loader has `role=\"status\"` and a text label, so screen readers announce "
               "it. Add `?slow=1` to the URL to slow pages down for a demo.")

with st.container(border=True):
    st.subheader("Feedback")
    if st.button("Celebrate a HOT account", icon=":material/local_fire_department:"):
        st.toast("Quillstack just turned HOT", icon=":material/local_fire_department:")
        st.html(ui.ember())
    st.info("Nothing to show yet.", icon=":material/inbox:")
    st.caption("Empty states say what's missing and how to fill it.")

with st.container(border=True):
    st.subheader("Tokens")
    for mode, colors in COLORS.items():
        st.markdown(f"**{mode.title()} mode**")
        st.html('<div class="ds-row" style="flex-wrap:wrap">' + "".join(
            f'<div style="width:118px"><div style="height:36px;border-radius:6px;'
            f'background:{v};border:1px solid rgb(128 128 128 / .3)"></div>'
            f'<small>{k}<br><code>{v}</code></small></div>' for k, v in colors.items())
            + "</div>")
    pairs = [(f"{m} text on bg", c["text"], c["bg"]) for m, c in COLORS.items()]
    pairs += [(f"{m} link on bg", c["link"], c["bg"]) for m, c in COLORS.items()]
    pairs += [(f"white on {t}", HEAT_TEXT, HEAT[t][0]) for t in temps]
    st.dataframe([{"Pair": n, "Contrast": f"{contrast(fg, bg):.1f}:1",
                   "AA (4.5:1)": contrast(fg, bg) >= 4.5} for n, fg, bg in pairs],
                 hide_index=True)
    st.caption(f"Spacing on a 4 px grid ({', '.join(SPACE.values())}); radii "
               f"{', '.join(RADIUS.values())}; motion {MOTION['fast']} to {MOTION['slow']}.")

with st.container(border=True):
    st.subheader("Keyboard")
    st.markdown("- **Ctrl+K** (Cmd+K on a Mac): jump to any account, contact or page\n"
                "- **Tab** / **Shift+Tab**: move between controls; the focus ring is always "
                "visible\n- **Esc**: close a dialog")
