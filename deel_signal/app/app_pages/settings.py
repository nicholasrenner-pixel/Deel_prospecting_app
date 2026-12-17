"""Scoring settings: tune the weights and watch the ranking move before saving them."""

import pandas as pd
import streamlit as st

from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.models import SignalType, utcnow
from deel_signal.core.scoring import (
    INDUSTRIES,
    RED_FLAG_LABELS,
    SIGNAL_LABELS,
    ScoringConfig,
    active_config,
    apply_score,
    clear_override,
    load_config,
    rescore_all,
    save_override,
    why_now,
)

COUNTED_IN_ICP: dict[SignalType, str] = {
    "intl_hiring": "Already counted in ICP fit as multi-country hiring; points here count it "
    "twice.",
    "remote_policy": "Already counted in ICP fit as remote-first; points here count it twice.",
}


def _forget_widgets() -> None:
    for k in [k for k in st.session_state if str(k).startswith("w_")]:
        del st.session_state[k]


def _save(cfg: ScoringConfig) -> None:
    save_override(cfg)
    n = rescore_all(cfg)
    db.audit("scoring_saved", "settings", f"Saved weights and re-scored {n} accounts")
    st.toast(f"Saved. Re-scored {n} accounts.", icon=":material/check:")


def _reset(defaults: ScoringConfig) -> None:
    clear_override()
    n = rescore_all(defaults)
    _forget_widgets()
    db.audit("scoring_reset", "settings", f"Reset to config/scoring.yaml; re-scored {n}")
    st.toast("Back to the default weights.", icon=":material/restart_alt:")


st.title("Scoring settings")
st.caption("Move a weight and the ranking updates right away. The rest of the app keeps the "
           "saved weights until you save.")

saved = active_config()
defaults = load_config(get_settings().scoring_config)
companies = db.list_companies(market_only=True)

weights, preview = st.columns([2, 3], gap="large")
with weights:
    fit_tab, intent_tab, heat_tab = st.tabs([":material/target: ICP fit",
                                             ":material/bolt: Intent signals",
                                             ":material/thermostat: Temperature"])
    with fit_tab:
        k = saved.icp
        st.caption("Points for matching the ideal customer profile. ICP fit is capped at 50.")
        emp_min, emp_max = st.slider("Employee sweet spot", 10, 5000,
                                     (k.employee_min, k.employee_max), step=10, key="w_emp")
        emp_pts = st.slider("Points for the sweet spot", 0, 25, int(k.employee_points),
                            key="w_emp_pts")
        min_countries = st.slider("Hiring in at least this many countries", 2, 10,
                                  k.min_hiring_countries, key="w_min_countries")
        country_pts = st.slider("Points for multi-country hiring", 0, 25,
                                int(k.hiring_countries_points), key="w_country_pts")
        remote_pts = st.slider("Points for remote-first", 0, 25, int(k.remote_first_points),
                               key="w_remote_pts")
        industry_pts = st.slider("Points for a target industry", 0, 25, int(k.industry_points),
                                 key="w_industry_pts")
        known = {c.industry for c in companies if c.industry}
        industries = st.multiselect("Target industries",
                                    sorted(known | {*INDUSTRIES, *k.target_industries},
                                           key=str.lower),
                                    default=k.target_industries, key="w_industries",
                                    accept_new_options=True)
    with intent_tab:
        st.caption("Each signal is worth points × e^(−days ÷ fade days). The strongest signal of "
                   "each type counts once, and intent is capped at 50.")
        intent: dict[str, dict[str, int]] = {}
        for t, rule in saved.intent.items():
            pts_col, days_col = st.columns([3, 2], vertical_alignment="bottom")
            pts = pts_col.slider(SIGNAL_LABELS[t], 0, 25, int(rule.points), key=f"w_pts_{t}",
                                 help=COUNTED_IN_ICP.get(t))
            days = days_col.number_input("Fades over (days)", 7, 730, rule.decay_days, step=7,
                                         key=f"w_days_{t}")
            intent[t] = {"points": pts, "decay_days": int(days)}
        threshold = st.slider("High-intent threshold (intent score)", 5, 50,
                              int(saved.high_intent_threshold), key="w_threshold")
    with heat_tab:
        st.caption("Temperature comes from the total score. A legacy lock-in makes an account "
                   "NURTURE. DISQUALIFIED needs a reason code, or domestic-only hiring with no "
                   "positive signal.")
        warm, hot = st.slider("WARM from, HOT from (total score)", 5, 100,
                              (int(saved.temperature.warm), int(saved.temperature.hot)),
                              key="w_heat")
        red_flags: dict[str, dict[str, object]] = {}
        for f, rule in saved.red_flags.items():
            pts_col, days_col = st.columns([3, 2], vertical_alignment="bottom")
            pts = pts_col.slider(f"Red flag: {RED_FLAG_LABELS[f]}", -30, 0, int(rule.points),
                                 key=f"w_flag_{f}")
            days = rule.decay_days
            if days is not None:
                days = int(days_col.number_input("Fades over (days)", 7, 730, days, step=7,
                                                 key=f"w_flag_days_{f}",
                                                 help="Only for layoffs detected in the news. "
                                                 "A flag you set yourself counts in full."))
            red_flags[f] = {"points": pts, "decay_days": days}

cfg = ScoringConfig.model_validate({
    **saved.model_dump(),
    "icp": {"employee_min": emp_min, "employee_max": emp_max, "employee_points": emp_pts,
            "min_hiring_countries": min_countries, "hiring_countries_points": country_pts,
            "remote_first_points": remote_pts, "industry_points": industry_pts,
            "target_industries": industries},
    "intent": intent,
    "high_intent_threshold": threshold,
    "temperature": {"hot": hot, "warm": warm},
    "red_flags": red_flags,
})
dirty = cfg != saved

with preview:
    if not companies:
        st.info("Run `make demo` or discover a domain to see the ranking move.",
                title="No accounts yet", icon=":material/inbox:")
        st.stop()
    now = utcnow()
    states = db.list_states()
    before = sorted((apply_score(c, saved, now, states.get(c.domain)) for c in companies),
                    key=lambda c: -c.total_score)
    after = sorted((apply_score(c, cfg, now, states.get(c.domain)) for c in companies),
                   key=lambda c: -c.total_score)
    old_rank = {c.id: i for i, c in enumerate(before, 1)}
    old_score = {c.id: c.total_score for c in before}
    moved = sum(old_rank[c.id] != i for i, c in enumerate(after, 1))

    with st.container(horizontal=True):
        high_now = sum(c.intent_score >= cfg.high_intent_threshold for c in after)
        high_was = sum(c.intent_score >= saved.high_intent_threshold for c in before)
        avg_now = sum(c.total_score for c in after) / len(after)
        avg_was = sum(c.total_score for c in before) / len(before)
        st.metric("High-intent accounts", high_now, delta=high_now - high_was or None,
                  border=True)
        st.metric("Average score", f"{avg_now:.0f}", delta=f"{avg_now - avg_was:+.1f}"
                  if round(avg_now - avg_was, 1) else None, border=True)
        st.metric("Accounts that moved", moved, border=True)

    with st.container(horizontal=True, vertical_alignment="center"):
        st.button("Save weights", type="primary", icon=":material/save:", disabled=not dirty,
                  on_click=_save, args=(cfg,))
        st.button("Discard changes", icon=":material/undo:", disabled=not dirty,
                  on_click=_forget_widgets)
        st.button("Reset to defaults", icon=":material/restart_alt:",
                  disabled=saved == defaults and not dirty, on_click=_reset, args=(defaults,))
        st.caption("Unsaved changes: preview only." if dirty else
                   "Showing the saved weights." if saved != defaults else
                   "Showing the default weights from config/scoring.yaml.")

    def move(c_id: object, rank: int) -> str:
        d = old_rank[c_id] - rank  # type: ignore[index]
        return f"▲ {d}" if d > 0 else f"▼ {-d}" if d < 0 else "–"

    st.dataframe(
        pd.DataFrame([{
            "Rank": i,
            "Move": move(c.id, i),
            "Account": c.name,
            "Score": c.total_score,
            "Was": old_score[c.id],
            "Why now": why_now(c, 2),
        } for i, c in enumerate(after, 1)]),
        hide_index=True,
        height=560,
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
            "Was": st.column_config.NumberColumn(format="%.0f"),
            "Why now": st.column_config.TextColumn(width="large"),
        },
        alt="Accounts re-ranked with the weights above, with their rank change.",
    )
