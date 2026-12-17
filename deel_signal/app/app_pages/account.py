"""Account detail: score and why, the rep's read, AI brief, signals, hiring, people and talk
tracks."""

from typing import get_args

import pandas as pd
import plotly.express as px
import streamlit as st
from pydantic import ValidationError

from deel_signal.ai import briefs, talk_tracks
from deel_signal.app import ai_view
from deel_signal.app.ai_view import cited
from deel_signal.app.ui import heat_pill, score_ring, show_battlecard, temp_badge
from deel_signal.core import db, workflow
from deel_signal.core.battlecards import card_for
from deel_signal.core.facts import product
from deel_signal.core.models import AccountStatus, Company, RedFlag, utcnow
from deel_signal.core.routing import Routing
from deel_signal.core.scoring import (
    DQ_REASON_LABELS,
    ICP_MAX,
    INTENT_MAX,
    MAX_POSSIBLE,
    RED_FLAG_LABELS,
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
    st.html(f'<div class="ds-row">{score_ring(c.total_score, c.temperature, 104)}'
            f'<div>{heat_pill(c.temperature)}<div class="ds-muted">Score out of 100</div></div>'
            "</div>")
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
        badge = (f":green-badge[+{pts:g}] " if pts and pts > 0 else
                 f":red-badge[{pts:g}] " if pts and pts < 0 else "")
        st.markdown(badge + md(text))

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

# --- Battlecard for the competitor they use ---------------------------------------------------
if card := card_for(c.competitor_in_use):
    with st.expander(f":material/swords: Battlecard: {card.name}", expanded=False):
        show_battlecard(card)
elif c.competitor_in_use:
    st.caption(f"No battlecard for {c.competitor_in_use} yet. Add one to "
               "`config/battlecards.yaml`.")

# --- Product routing ---------------------------------------------------------------------------
if c.primary_product:
    routing = Routing(primary=c.primary_product, secondary=c.secondary_products,
                      reasons=c.routing_reasons)
    with st.container(border=True):
        st.subheader(routing.headline(), help="Chosen by rules from the same signals as the "
                     "score, so the same account always routes the same way.")
        cols = st.columns(len(routing.reasons))
        for col, (key, reasons) in zip(cols, routing.reasons.items(), strict=True):
            p = product(key)
            role = ":blue-badge[Lead]" if key == routing.primary else ":gray-badge[Expand]"
            col.markdown(f"**[{p.name}]({p.source_url})** {role}\n"
                         + "\n".join(f"- {md(r)}" for r in reasons))

# --- The rep's read: status, red flags, disqualification -------------------------------------
state = db.get_state(c.domain)
statuses = [s for s in get_args(AccountStatus) if s != "Disqualified"]


def _save_status(domain: str, key: str) -> None:
    workflow.set_status(domain, st.session_state[key])


def _save_flags(domain: str) -> None:
    flags: list[RedFlag] = st.session_state[f"flags_{domain}"]
    try:
        workflow.set_red_flags(domain, flags, st.session_state.get(f"renewal_{domain}"),
                               st.session_state.get(f"vendor_{domain}", ""))
        st.toast("Red flags saved. The account was re-scored.", icon=":material/check:")
    except ValidationError as e:  # e.g. a lock-in without its renewal date
        st.session_state["flag_error"] = str(e.errors()[0]["msg"]).removeprefix("Value error, ")


def _disqualify(domain: str) -> None:
    workflow.disqualify(domain, st.session_state[f"dq_reason_{domain}"],
                        st.session_state.get(f"dq_note_{domain}", ""))


with st.container(border=True):
    st.subheader("Your read on this account", help="Status, red flags and disqualification "
                 "are yours: discovery never changes them. Each change re-scores the account.")
    if state.dq_reason:
        st.markdown(f":gray-badge[DISQUALIFIED] {DQ_REASON_LABELS[state.dq_reason]}"
                    + (f". {md(state.dq_note)}" if state.dq_note else ""))
        st.button("Re-qualify", icon=":material/undo:", key=f"requalify_{c.domain}",
                  on_click=workflow.set_status, args=(c.domain, "Working"),
                  help="Moves it back to Working and clears the reason.")
    else:
        status_col, flags_col, dq_col = st.columns([1.2, 3, 1], vertical_alignment="bottom")
        status_col.selectbox("Status", statuses, index=statuses.index(state.status),
                             key=f"status_{c.domain}", on_change=_save_status,
                             args=(c.domain, f"status_{c.domain}"))
        with flags_col:
            picked = st.multiselect(
                "Red flags", list(RED_FLAG_LABELS), default=state.red_flags,
                format_func=RED_FLAG_LABELS.__getitem__, key=f"flags_{c.domain}",
                help="Each takes points off the score. A legacy lock-in makes the account "
                "NURTURE and creates a follow-up 120 days before the contract renews.")
        with dq_col, st.popover("Disqualify", icon=":material/block:", width="stretch"):
            st.selectbox("Reason", list(DQ_REASON_LABELS), key=f"dq_reason_{c.domain}",
                         format_func=DQ_REASON_LABELS.__getitem__)
            st.text_input("Note (optional)", key=f"dq_note_{c.domain}", max_chars=200)
            st.button("Disqualify", type="primary", key=f"dq_{c.domain}",
                      on_click=_disqualify, args=(c.domain,))
        if "legacy_lock_in" in picked:
            date_col, vendor_col = st.columns(2)
            date_col.date_input("Contract renews on", value=state.contract_renewal_date,
                                key=f"renewal_{c.domain}", format="YYYY-MM-DD")
            vendor_col.text_input("Locked in with", value=state.locked_vendor,
                                  key=f"vendor_{c.domain}", placeholder="e.g. Workday",
                                  max_chars=60)
        if (picked != state.red_flags or ("legacy_lock_in" in picked and (
                st.session_state.get(f"renewal_{c.domain}") != state.contract_renewal_date
                or st.session_state.get(f"vendor_{c.domain}", "") != state.locked_vendor))):
            st.button("Save red flags", type="primary", key=f"save_flags_{c.domain}",
                      on_click=_save_flags, args=(c.domain,))
        if err := st.session_state.pop("flag_error", None):
            st.error(err, icon=":material/error:")
    for t in db.list_tasks(c.domain):
        st.markdown(f":material/event: Follow-up due **{t.due:%b %d, %Y}**: {md(t.title)}")

# --- Why now brief --------------------------------------------------------------------------
NO_SIGNALS = ("No positive buying signal yet, so there is nothing to ground it on. Re-run "
              "discovery to collect signals.")
with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Why now", help="Every claim cites the signals it comes from. A claim "
                     "citing an unknown signal, or a number that isn't in the data, is rejected.")
        brief = ai_view.draft(briefs.task(c), key="write_brief") if briefs.grounds(c) else None
    if not briefs.grounds(c):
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
                  if briefs.grounds(c) else None)
    if not briefs.grounds(c):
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
