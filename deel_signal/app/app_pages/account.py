"""Account detail: score and why, AI brief, signals, hiring, people and talk tracks."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from deel_signal.ai import briefs, talk_tracks
from deel_signal.app import ai_view
from deel_signal.app.ai_view import cited
from deel_signal.app.ui import temp_badge
from deel_signal.core import db
from deel_signal.core.models import Company, utcnow
from deel_signal.core.scoring import (
    ICP_MAX,
    INTENT_MAX,
    MAX_POSSIBLE,
    SIGNAL_LABELS,
    active_config,
    country_list,
    country_name,
    signal_points,
    split_reason,
)

NOT_LICENSED = "Not available from licensed sources"


def md(text: str) -> str:
    return text.replace("$", r"\$")  # a bare $ starts LaTeX in Streamlit markdown


companies = db.list_companies(market_only=True)
if not companies:
    st.title("Account detail")
    st.info("Run `make demo` or discover a domain first.", title="No accounts yet",
            icon=":material/inbox:")
    st.stop()

by_domain: dict[str, Company] = {c.domain: c for c in companies}
# Options stay plain domains: a bound widget writes its displayed label to the URL.
domain = st.selectbox("Account (domain)", list(by_domain), key="account", bind="query-params",
                      width=420, help="Ranked by score. Type to search.")
c = by_domain[domain]
cfg = active_config()
now = utcnow()

with st.container(horizontal=True, vertical_alignment="center"):
    if c.logo_url:
        st.image(c.logo_url, width=48)
    st.title(c.name)
links = [f"[{c.domain}]({c.website})"]
if c.linkedin_company_url:
    links.append(f"[LinkedIn company page]({c.linkedin_company_url.value}) "
                 f"(link from {c.linkedin_company_url.source.replace('_', ' ')})")
st.caption(" · ".join(links))

# --- Score -----------------------------------------------------------------------------------
score_col, why_col, facts_col = st.columns([1, 2, 1.3])
with score_col, st.container(border=True, height="stretch"):
    gauge = go.Figure(go.Indicator(
        mode="gauge+number",
        value=c.total_score,
        number={"suffix": "/100", "valueformat": ".0f"},
        gauge={"axis": {"range": [0, 100]}},
    ))
    gauge.update_layout(margin={"l": 20, "r": 20, "t": 10, "b": 0}, height=180)
    st.plotly_chart(gauge, alt=f"Gauge showing a score of {c.total_score:.0f} out of 100.")
    t = cfg.temperature
    st.markdown(f"{temp_badge(c.temperature)} HOT at {t.hot:g}+, WARM at {t.warm:g}+",
                help=f"{c.raw_score:g} of {MAX_POSSIBLE:g} possible points, as a score out of "
                "100.")
    with st.container(horizontal=True):
        st.metric("ICP fit", f"{c.icp_score:.0f} / {ICP_MAX:.0f}")
        st.metric("Intent", f"{c.intent_score:.0f} / {INTENT_MAX:.0f}",
                  help="Time-decayed buying signals. High intent at "
                  f"{cfg.high_intent_threshold:g} or more.")

with why_col, st.container(border=True, height="stretch"):
    st.subheader("Why this score")
    if not c.score_explanation:
        st.caption("No ICP fit or buying signals found yet.")
    for reason in c.score_explanation:
        text, pts = split_reason(reason)
        st.markdown((f":green-badge[+{pts:g}] " if pts else "") + md(text))

with facts_col, st.container(border=True, height="stretch"):
    st.subheader("Company")
    st.table({
        "HQ": country_name(c.hq_country) if c.hq_country else "Unknown",
        "Offices": country_list(c.office_countries, 4) or "None found",
        "Employees": f"{c.employee_count:,}" if c.employee_count else NOT_LICENSED,
        "Industry": c.industry or NOT_LICENSED,
        "Funding": " · ".join(filter(None, [c.funding_stage, str(c.last_funding_date or "")]))
        or "None found",
        "HR stack": ", ".join(c.detected_hr_stack) or "None detected",
        "Spent on data": f"${sum(j.cost_usd for j in db.list_jobs() if j.domain == c.domain):.2f}",
    })
    if c.competitor_in_use:
        st.markdown(f":orange-badge[:material/swap_horiz: Uses {c.competitor_in_use}] "
                    "displacement opportunity")

# --- Why now brief --------------------------------------------------------------------------
NO_SIGNALS = ("No buying signals yet, so there is nothing to ground it on. Re-run discovery to "
              "collect signals.")
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Why now", help="Every claim cites the signals it comes from. A claim "
                     "citing an unknown signal, or a number that isn't in the data, is rejected.")
        brief = ai_view.draft(briefs.task(c), key="write_brief") if c.signals else None
    if not c.signals:
        st.caption(NO_SIGNALS)
    else:
        if brief:
            b = brief.output
            st.markdown("\n".join(f"- {cited(x, c)}" for x in b.why_now))
            fit_col, pain_col = st.columns(2)
            fit_col.markdown(f"**Fits** :blue-badge[{b.product}]  \n{cited(b.product_reason, c)}")
            pain_col.markdown(f"**Likely pain**  \n{cited(b.pain_point, c)}")
            if b.not_confirmed:
                st.markdown("**Not confirmed by the signals:** "
                            + "; ".join(md(x) for x in b.not_confirmed))
        ai_view.status(brief, "brief")

# --- Signals -------------------------------------------------------------------------------
signals = sorted(c.signals, key=lambda s: s.detected_at, reverse=True)
with st.container(border=True):
    st.subheader("Buying signals")
    if not signals:
        st.caption("No signals detected yet.")
    else:
        st.caption("Each signal is worth its points today, fading with age. The strongest "
                   "signal of each type counts toward intent. Every row links to its source.")
        sig = pd.DataFrame([{
            "Detected": s.detected_at,
            "Signal": SIGNAL_LABELS[s.type],
            "What we saw": s.description,
            "Worth today": round(signal_points(s, cfg, now), 1),
            "Countries": country_list(s.countries, 5),
            "Evidence": str(s.evidence_url),
        } for s in signals])
        timeline = px.scatter(
            sig, x="Detected", y="Signal", size=sig["Worth today"] + 2, size_max=20,
            hover_name="What we saw", hover_data={"Worth today": True, "Signal": False},
        )
        timeline.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0},
                               height=80 + 36 * sig["Signal"].nunique(), yaxis_title=None)
        st.plotly_chart(timeline, alt=f"Timeline of {len(sig)} buying signals by type.")
        st.dataframe(
            sig, hide_index=True,
            column_config={
                "Detected": st.column_config.DateColumn(format="MMM D, YYYY"),
                "What we saw": st.column_config.TextColumn(width="large"),
                "Worth today": st.column_config.NumberColumn(format="+%.1f"),
                "Evidence": st.column_config.LinkColumn(
                    display_text=r"https?://(?:www\.)?([^/]+)"),
            },
            alt="Buying signals with the date detected, points today and a source link.",
        )

# --- Hiring footprint ----------------------------------------------------------------------
with st.container(border=True):
    st.subheader("Where they're hiring")
    if not c.open_roles_by_country:
        st.caption("No open roles found on their job boards.")
    else:
        entity = set(c.office_countries) | ({c.hq_country} if c.hq_country else set())
        gap = [k for k in c.open_roles_by_country if k not in entity]
        roles = pd.DataFrame([
            {"Country": country_name(k), "Open roles": n,
             "Entity": "Office or HQ" if k in entity else "No local entity"}
            for k, n in sorted(c.open_roles_by_country.items(), key=lambda kv: kv[1])
        ])
        st.caption(f"{sum(c.open_roles_by_country.values())} open roles in "
                   f"{len(roles)} countries. {len(gap)} with no local entity, where an "
                   "employer of record fits: " + (country_list(gap, 5) or "none") + ".")
        bars = px.bar(roles, x="Open roles", y="Country", color="Entity", orientation="h",
                      category_orders={"Entity": ["No local entity", "Office or HQ"]})
        bars.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0},
                           height=80 + 28 * len(roles), yaxis_title=None, legend_title=None)
        st.plotly_chart(bars, alt="Open roles per country, split by whether they have an "
                        "office there.")
        snaps = db.list_snapshots(c.domain)
        if len(snaps) >= 2:
            st.caption("Open roles over time, one point per enrichment run.")
            st.line_chart(pd.DataFrame({"Taken": [s.taken_at for s in snaps],
                                        "Open roles": [s.total_roles for s in snaps]}),
                          x="Taken", y="Open roles", height=200)

# --- People ---------------------------------------------------------------------------------
people = sorted((p for p in db.list_contacts(c.id) if not p.do_not_contact),
                key=lambda p: -p.contact_score)  # suppressed people are never suggested
with st.container(border=True):
    st.subheader("People to call")
    if not people:
        st.caption(f"No contacts yet. {NOT_LICENSED}: add a provider key, then re-run discovery.")
    else:
        st.dataframe(
            pd.DataFrame([{
                "Score": p.contact_score,
                "Name": p.full_name,
                "Title": p.title,
                "Persona": p.persona,
                "Work email": p.work_email.value if p.work_email else NOT_LICENSED,
                "Email check": (p.work_email.status or "unchecked") if p.work_email else "",
            } for p in people[:5]]),
            hide_index=True,
            column_config={"Score": st.column_config.ProgressColumn(
                min_value=0, max_value=100, format="%.0f")},
            alt=f"The top {min(5, len(people))} contacts at {c.name} by contact score.",
        )
        st.page_link("app_pages/contacts.py", label=f"All {len(people)} contacts with sources",
                     icon=":material/contacts:", query_params={"company": c.domain})

# --- Talk tracks ----------------------------------------------------------------------------
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Talk tracks", help="One per persona among this account's contacts.")
        tracks = (ai_view.draft(talk_tracks.task(c, people), key="write_tracks")
                  if c.signals else None)
    if not c.signals:
        st.caption(NO_SIGNALS)
    else:
        if tracks:
            if not people:
                st.caption("No contacts yet, so these cover the core buyers.")
            for tab, t in zip(st.tabs([t.persona for t in tracks.output.tracks]),
                              tracks.output.tracks, strict=True):
                with tab:
                    st.markdown(f"**Pain:** {cited(t.pain, c)}")
                    st.markdown(f"**Hook:** {cited(t.hook, c)}")
                    st.markdown("**Discovery questions**\n"
                                + "\n".join(f"1. {md(q)}" for q in t.discovery_questions))
                    st.markdown("**Objections**")
                    for o in t.objections:
                        with st.expander(f'"{o.objection}"'):
                            st.markdown(md(o.response))
        ai_view.status(tracks, "talk tracks")
