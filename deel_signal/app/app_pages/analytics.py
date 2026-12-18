"""Analytics: activity against goals, and which signals, people, routes and steps convert."""

import plotly.express as px
import streamlit as st

from deel_signal.app.design import COLORS, HEAT
from deel_signal.core import db, metrics
from deel_signal.core.cadence import sdr_config
from deel_signal.core.metrics import MIN_N, Group, Metric
from deel_signal.core.models import utcnow

st.title("Analytics")
st.caption("From the touch log: every call, email and LinkedIn message you logged. Rates are "
           f"shares of worked accounts or people. Groups under {MIN_N} are greyed out and "
           "never compared.")

touches = db.list_touches()
goals = sdr_config().goals
a = metrics.activity(touches, utcnow().date())

with st.container(border=True):
    st.subheader("Activity", anchor=False)
    cols = st.columns(3)
    for col, label, done, goal in [
        (cols[0], "Dials today", a.dials_today, goals.daily_dials),
        (cols[1], "Conversations today", a.conversations_today, goals.daily_conversations),
        (cols[2], "Meetings this week", a.meetings_week, goals.weekly_meetings),
    ]:
        col.metric(label, f"{done} of {goal}")
        col.progress(min(done / goal, 1.0), text=f"{done / goal:.0%} of goal")
    cols = st.columns(3)
    cols[0].metric("Connect rate", f"{a.connect_rate:.0%}" if a.connect_rate is not None
                   else "None yet", help=f"Calls that reached the person: {a.connects} of "
                   f"{a.dials} dials, all time.")
    cols[1].metric("Meetings per 100 dials", f"{a.meetings_per_100_dials:.1f}"
                   if a.meetings_per_100_dials is not None else "None yet",
                   help=f"{a.meetings} meetings from {a.dials} dials, all time.")
    cols[2].metric("Touches to a meeting", f"{a.touches_to_meeting:g}"
                   if a.touches_to_meeting is not None else "None yet",
                   help="Median touches to the person before they booked, the booking "
                   "included.")

if not touches:
    st.info("Log calls in Call mode or on an account and the charts fill in.",
            title="No touches logged yet", icon=":material/insights:")
    st.stop()

metric: Metric = st.segmented_control(
    "Show", ["meeting", "reply"], default="meeting", key="analytics_metric",
    format_func={"meeting": "Meeting rate", "reply": "Reply rate"}.__getitem__,
    help="Reply rate counts an email or LinkedIn reply, or a real conversation on a call.",
) or "meeting"


def chart(title: str, groups: list[Group], unit: str) -> None:
    with st.container(border=True):
        st.markdown(f"**{title}**")
        if not groups:
            st.caption(f"No worked {unit} yet.")
            return
        rows = sorted(groups, key=lambda g: (g.thin, g.rate(metric)))
        fig = px.bar(
            x=[100 * g.rate(metric) for g in rows],
            y=[f"{g.label} (n={g.n})" for g in rows], orientation="h",
            text=[f"{g.rate(metric):.0%} ({g.hits(metric)}/{g.n})" for g in rows],
            color=["Fewer than 5" if g.thin else "5 or more" for g in rows],
            color_discrete_map={"5 or more": COLORS["light"]["accent"],
                                "Fewer than 5": HEAT["DISQUALIFIED"][0]})
        fig.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0}, height=60 + 30 * len(rows),
                          xaxis={"title": None, "range": [0, 125], "ticksuffix": "%",
                                 "tickvals": [0, 25, 50, 75, 100]},
                          yaxis_title=None, legend_title=None, showlegend=False)
        fig.update_traces(textposition="outside", cliponaxis=False)
        text = metrics.sentence(groups, metric, unit)
        st.plotly_chart(fig, alt=text)
        st.caption(text)


companies = db.list_companies()
left, right = st.columns(2)
with left:
    chart("By buying signal", metrics.by_signal(companies, touches), "accounts")
    chart("By persona", metrics.by_persona(db.list_contacts(), touches), "people")
with right:
    chart("By product route", metrics.by_route(companies, touches), "accounts")
    chart("By cadence step", metrics.by_step(touches), "touches")
