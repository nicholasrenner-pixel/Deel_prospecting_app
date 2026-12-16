"""Pipeline overview: KPIs, hiring heatmap, the top 10 to call today, and lookalikes."""

from collections import Counter

import pandas as pd
import plotly.express as px
import pycountry
import streamlit as st

from deel_signal.ai.lookalikes import lookalikes
from deel_signal.core import db
from deel_signal.core.models import utcnow
from deel_signal.core.scoring import active_config, country_name, why_now

st.title("Pipeline overview")

companies = db.list_companies(market_only=True)
if not companies:
    st.info(
        "Run `make demo` to load the fictional demo dataset.",
        title="No accounts yet",
        icon=":material/inbox:",
    )
    st.stop()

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

# --- Where accounts are hiring --------------------------------------------------------------
accounts_by_country = Counter(code for c in companies for code in c.open_roles_by_country)
roles_by_country = Counter[str]()
for c in companies:
    roles_by_country.update(c.open_roles_by_country)
map_rows = [
    {"iso3": country.alpha_3, "Country": country_name(code), "Accounts hiring": n,
     "Open roles": roles_by_country[code]}
    for code, n in accounts_by_country.items()
    if (country := pycountry.countries.get(alpha_2=code))
]
fig = px.choropleth(
    pd.DataFrame(map_rows),
    locations="iso3",
    color="Accounts hiring",
    hover_name="Country",
    hover_data={"iso3": False, "Open roles": True},
)
dark = st.context.theme.type == "dark"
fig.update_geos(
    showframe=False,
    showcoastlines=False,
    projection_type="natural earth",
    bgcolor="rgba(0,0,0,0)",
    landcolor="#262833" if dark else "#E4E4EC",
    showcountries=True,
    countrycolor="#0B0C11" if dark else "#FFFFFF",
)
fig.update_layout(margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=380)

top_country = max(map_rows, key=lambda r: r["Accounts hiring"])
with st.container(border=True):
    st.subheader("Where your accounts are hiring")
    st.caption(
        f"{len(map_rows)} countries. Most active: {top_country['Country']}, with "
        f"{top_country['Accounts hiring']} accounts hiring there."
    )
    st.plotly_chart(
        fig,
        alt=f"World map of countries where pipeline accounts have open roles; "
        f"{top_country['Country']} has the most accounts hiring.",
    )

# --- Top 10 to call today -------------------------------------------------------------------
top = pd.DataFrame(
    [
        {
            "Open": ":material/open_in_new: Open",
            "Account": c.name,
            "Score": c.total_score,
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
    st.caption("Ranked by total score: ICP fit (0-50) plus time-decayed intent (0-50).")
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

if click := st.session_state.get("open_account"):
    st.switch_page("app_pages/account.py", query_params={"account": companies[click.row].domain})
if click := st.session_state.get("open_lookalike"):
    st.switch_page("app_pages/account.py",
                   query_params={"account": like[click.row].company.domain})
