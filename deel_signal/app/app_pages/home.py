"""Pipeline overview: the Red Hot strip, KPIs, a heat map, a US map of account HQs, the top 10
to call today, lookalikes and recent activity."""

import pandas as pd
import plotly.express as px
import streamlit as st

from deel_signal.ai.lookalikes import lookalikes
from deel_signal.app.ai_view import md
from deel_signal.app.design import COLORS, HEAT
from deel_signal.app.ui import ago, heat_pill, score_ring, skeleton, slow
from deel_signal.collectors.locations import US_STATES
from deel_signal.core import db
from deel_signal.core.models import utcnow
from deel_signal.core.routing import Routing
from deel_signal.core.scoring import active_config, country_name, why_now

ACCOUNT_PAGE = "app_pages/account.py"
FEED_ACTIONS = {"enrich": "Enriched", "account_update": "Updated", "scoring_saved": "Scoring",
                "seed": "Sample data", "export": "Export", "migrate": "Migration"}

st.title("Pipeline overview")

companies = db.list_companies(market_only=True)
if not companies:
    st.info(
        "Run `make demo` to load the fictional demo dataset.",
        title="No accounts yet",
        icon=":material/inbox:",
    )
    st.stop()

loading = st.empty()
loading.html(skeleton(4, "Loading the pipeline"))
slow()
loading.empty()

# --- Red Hot: the accounts to call first ----------------------------------------------------
red_hot = [c for c in companies if c.temperature == "HOT"][:4]
if red_hot:
    st.subheader(":material/local_fire_department: Red Hot", anchor="red-hot",
                 help="HOT accounts: a score of 75 or more and not locked into a contract.")
    with st.container(horizontal=True):
        for i, c in enumerate(red_hot):
            with st.container(border=True, key=f"ds_hot_{i}", width=300):
                st.html(f'<div class="ds-row">{score_ring(c.total_score, c.temperature)}'
                        f"<div><strong>{c.name}</strong><br>{heat_pill(c.temperature)}</div></div>")
                st.caption(why_now(c, 1))
                if c.primary_product:
                    st.caption(Routing(primary=c.primary_product,
                                       secondary=c.secondary_products).headline())
                st.page_link(ACCOUNT_PAGE, label="Open account", icon=":material/arrow_forward:",
                             query_params={"account": c.domain})

contacts = [p for p in db.list_contacts() if p.company_id in {c.id for c in companies}]
jobs = db.list_jobs()
cfg = active_config()

high_intent = sum(c.intent_score >= cfg.high_intent_threshold for c in companies)
verified = sum(1 for p in contacts if p.work_email and p.work_email.verified)
avg_score = sum(c.total_score for c in companies) / len(companies)
spent = sum(j.cost_usd for j in jobs)

with st.container(horizontal=True):
    st.metric("Accounts found", len(companies), border=True)
    st.metric(
        "High-intent accounts",
        high_intent,
        border=True,
        help=f"Intent score of {cfg.high_intent_threshold:g} or more, out of 50.",
    )
    st.metric(
        "Contacts verified",
        f"{verified} / {len(contacts)}",
        border=True,
        help="Work email verified by the data provider or an MX check.",
    )
    st.metric("Average score", f"{avg_score:.0f} / 100", border=True)
    st.metric(
        "Spent on data",
        f"${spent:,.2f}",
        border=True,
        help="Provider API cost across every enrichment job.",
    )

# --- Follow-ups due: the cadence and renewal tasks that are due or overdue ---------------------
today = utcnow().date()
names = {c.domain: c.name for c in companies}
due = [t for t in db.list_tasks() if t.due <= today and t.domain in names]
with st.container(border=True):
    st.subheader("Follow-ups due today", help="Logging the first touch on a person schedules "
                 "the rest of the cadence. Locked-in accounts get a reminder before renewal.")
    if not due:
        st.caption("Nothing due today.")
    for t in due[:12]:
        when = (f":red-badge[Overdue {(today - t.due).days} d]" if t.due < today
                else ":blue-badge[Today]")
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"{when} {md(t.title)} at **{md(names[t.domain])}**")
            st.page_link(ACCOUNT_PAGE, label="Open", icon=":material/arrow_forward:",
                         query_params={"account": t.domain})
    if len(due) > 12:
        st.caption(f"And {len(due) - 12} more.")

# --- Where accounts are headquartered (US map) -----------------------------------------------
by_state: dict[str, list[str]] = {}
for c in companies:
    if c.hq_country == "US" and c.hq_state in US_STATES:
        by_state.setdefault(c.hq_state, []).append(c.name)
mapped = sum(len(names) for names in by_state.values())
with st.container(border=True):
    st.subheader("Where your accounts are headquartered")
    if not by_state:
        st.caption("No account has a known US state yet. It comes from the company's own "
                   "published address or from the web search.")
    else:
        # Every state is drawn, so the whole country shows; states with no account stay neutral.
        all_states = []
        for code, name in US_STATES.items():
            names = by_state.get(code, [])
            all_states.append({"code": code, "State": name.title().replace(" Of ", " of "),
                               "Accounts": len(names), "Companies": ", ".join(names[:5])
                               + (" and more" if len(names) > 5 else "")})
        map_rows = [r for r in all_states if r["Accounts"]]
        dark = st.context.theme.type == "dark"
        mode = COLORS["dark" if dark else "light"]
        empty, edge = mode["secondary"], mode["bg"]
        fig = px.choropleth(pd.DataFrame(all_states), locations="code",
                            locationmode="USA-states", scope="usa", color="Accounts",
                            hover_name="State", color_continuous_scale=[empty, mode["accent"]],
                            hover_data={"code": False, "Accounts": True, "Companies": True})
        fig.update_traces(marker_line_color=edge)
        fig.update_geos(bgcolor="rgba(0,0,0,0)", showlakes=False)
        fig.update_layout(margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=380,
                          coloraxis_colorbar={"dtick": 1})
        top = max(map_rows, key=lambda r: r["Accounts"])
        unmapped = len(companies) - mapped
        st.caption(f"{mapped} accounts across {len(map_rows)} states."
                   + (f" Most: {top['State']}, with {top['Accounts']}." if top["Accounts"] > 1
                      else "")
                   + (f" {unmapped} more don't publish their state." if unmapped else ""))
        st.plotly_chart(fig, alt=f"US map of where pipeline accounts are headquartered, by "
                                 f"state; {top['State']} has the most.")

# --- Heat map: every account, sized by score, colored by temperature -------------------------
order = ["HOT", "WARM", "COLD", "NURTURE", "DISQUALIFIED"]
heat_sorted = sorted(companies, key=lambda c: (order.index(c.temperature), -c.total_score))
with st.container(border=True):
    st.subheader("Heat map")
    counts = {t: sum(c.temperature == t for c in companies) for t in order}
    st.caption(" · ".join(f"{t.title()} {n}" for t, n in counts.items() if n)
               + ". Click a tile, or pick an account below, to open it.")
    tiles = [{"name": c.name, "value": max(c.total_score, 1),  # a 0 score still gets a tile
              "score": c.total_score, "temperature": c.temperature,
              "itemStyle": {"color": HEAT[c.temperature][0]}} for c in heat_sorted]
    heat = st.echarts_chart({
        "tooltip": {"formatter": "{b}: {c}"},
        "series": [{"type": "treemap", "data": tiles, "roam": False, "nodeClick": False,
                    "selectedMode": "single", "breadcrumb": {"show": False},
                    "label": {"show": True, "formatter": "{b}", "color": "#FFFFFF"},
                    "itemStyle": {"borderColor": "rgba(255,255,255,0.6)", "borderWidth": 1,
                                  "gapWidth": 2},
                    "select": {"itemStyle": {"borderColor": "#FFFFFF", "borderWidth": 3}}}],
    }, height=320, key="heat_map", on_select="rerun",
        alt=f"Heat map of {len(companies)} accounts, sized by score and colored by temperature.")
    # ECharts numbers treemap nodes depth-first from a virtual root, so tile i is index i + 1.
    picked = [i - 1 for g in heat.selection.selected for i in g["data_indices"]
              if 0 < i <= len(heat_sorted)]
    if picked:
        st.switch_page(ACCOUNT_PAGE, query_params={"account": heat_sorted[picked[0]].domain})
    jump = st.selectbox("Open an account", [c.name for c in heat_sorted], index=None,
                        placeholder="Pick an account to open", key="heat_jump")
    if jump:
        st.switch_page(ACCOUNT_PAGE, query_params={
            "account": next(c.domain for c in heat_sorted if c.name == jump)})

# --- Top 10 to call today -------------------------------------------------------------------
top = pd.DataFrame(
    [
        {
            "Open": ":material/open_in_new: Open",
            "Account": c.name,
            "Score": c.total_score,
            "Temperature": c.temperature,
            "ICP fit": c.icp_score,
            "Intent": c.intent_score,
            "Why now": why_now(c, 3),
            "HQ": country_name(c.hq_country) if c.hq_country else "",
            "Employees": c.employee_count,
            "Competitor": c.competitor_in_use or "",
            "Website": str(c.website),
        }
        for c in companies[:10]
    ]
)
with st.container(border=True):
    st.subheader("Top 10 accounts to call today")
    t = cfg.temperature
    st.caption("Ranked by total score: ICP fit (0-50) plus time-decayed intent (0-50). "
               f"HOT at {t.hot:g}+, WARM at {t.warm:g}+, COLD below.")
    st.dataframe(
        top,
        hide_index=True,
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
            "ICP fit": st.column_config.NumberColumn(format="%.0f"),
            "Intent": st.column_config.NumberColumn(format="%.0f"),
            "Why now": st.column_config.TextColumn(width="large"),
            "Employees": st.column_config.NumberColumn(format="%d"),
            "Website": st.column_config.LinkColumn(display_text=r"https://(.*)"),
            "Open": st.column_config.ButtonColumn("", type="tertiary", key="open_account",
                                                  help="Open the account detail page"),
        },
        alt="Top 10 accounts ranked by score, with the reasons to call each one now.",
    )

# --- Lookalikes ------------------------------------------------------------------------------
like = lookalikes(companies, active_config(), utcnow())
with st.container(border=True):
    st.subheader("Accounts that look like your top 5")
    st.caption("Nearest neighbours on signal vectors: each signal type at its decayed "
               "strength, plus ICP fit. Worth a look even where the score is lower.")
    if not like:
        st.caption("Not enough accounts with signals to compare yet.")
    else:
        st.dataframe(
            pd.DataFrame([{
                "Open": ":material/open_in_new: Open",
                "Account": x.company.name,
                "Score": x.company.total_score,
                "Looks like": x.like.name,
                "Match": x.similarity,
                "In common": ", ".join(x.shared),
            } for x in like]),
            hide_index=True,
            column_config={
                "Score": st.column_config.ProgressColumn(min_value=0, max_value=100,
                                                         format="%.0f"),
                "Match": st.column_config.NumberColumn(format="percent",
                                                       help="Cosine similarity of the two "
                                                       "accounts' signal vectors."),
                "In common": st.column_config.TextColumn(width="large"),
                "Open": st.column_config.ButtonColumn("", type="tertiary", key="open_lookalike",
                                                      help="Open the account detail page"),
            },
            alt="Accounts most similar to the top 5, with what they have in common.",
        )

# --- Recent activity ------------------------------------------------------------------------
feed = [e for e in db.list_audit(200) if e.action in FEED_ACTIONS][:8]
with st.container(border=True):
    st.subheader("Recent activity")
    if not feed:
        st.caption("Nothing yet. Discovery runs, account updates and exports show up here.")
    for e in feed:
        st.markdown(f":gray-badge[{FEED_ACTIONS[e.action]}] {md(e.detail)} "
                    f":gray[{ago(e.at)}]")

if click := st.session_state.get("open_account"):
    st.switch_page("app_pages/account.py", query_params={"account": companies[click.row].domain})
if click := st.session_state.get("open_lookalike"):
    st.switch_page("app_pages/account.py",
                   query_params={"account": like[click.row].company.domain})
