"""Data providers: which licensed sources are on, the waterfall order, and what data costs."""

import asyncio

import pandas as pd
import streamlit as st

from deel_signal import seed
from deel_signal.ai import llm as ai_llm
from deel_signal.core import db
from deel_signal.core.config import get_settings, read_yaml, save_demo_mode
from deel_signal.core.dedupe import is_demo_domain
from deel_signal.core.http import Http
from deel_signal.core.scoring import country_name
from deel_signal.providers.apollo import Apollo
from deel_signal.providers.registry import (
    ADAPTERS,
    ProvidersConfig,
    active_providers_config,
    provider_status,
    save_providers_config,
)

FIELDS = {"work_email": "Work email", "business_phone": "Business phone",
          "linkedin_url": "LinkedIn profile"}
settings = get_settings()


def _forget() -> None:
    for k in [k for k in st.session_state if str(k).startswith("p_")]:
        del st.session_state[k]


def _save(cfg: ProvidersConfig) -> None:
    save_providers_config(cfg)
    db.audit("providers_saved", "settings", f"Waterfall order {', '.join(cfg.order)}")
    st.toast("Saved. The next discovery run uses it.", icon=":material/check:")


def _reset() -> None:
    settings.providers_override.unlink(missing_ok=True)
    _forget()
    db.audit("providers_reset", "settings", "Waterfall back to config/providers.yaml")
    st.toast("Back to the default waterfall.", icon=":material/restart_alt:")


def _toggle_demo() -> None:
    on = st.session_state["demo_toggle"]
    save_demo_mode(on)
    db.audit("demo_mode", "settings", f"Demo mode turned {'on' if on else 'off'}")


async def _check_apollo() -> tuple[bool, str]:
    http = Http(settings.user_agent, 0)
    try:
        key = settings.apollo_api_key
        return await Apollo(key.get_secret_value() if key else "", http).check_key()
    finally:
        await http.aclose()


def _restore_samples() -> None:
    n = seed.restore_samples()
    st.toast(f"Restored {n} sample accounts." if n else "Every sample account is already here.",
             icon=":material/restore:")


def _delete_samples() -> None:
    n = seed.delete_samples()
    st.toast(f"Deleted {n} sample accounts. Real accounts weren't touched.",
             icon=":material/delete:")


st.title("Data providers")
if settings.apollo_api_key:
    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        st.markdown(":material/key: Apollo key set in `.env`.")
        if st.button("Test Apollo key", icon=":material/network_check:", key="check_apollo",
                     help="Apollo's free auth check. Spends no credits."):
            with st.spinner("Asking Apollo"):
                try:
                    ok, why = asyncio.run(_check_apollo())
                except Exception as e:  # network down, DNS, TLS: say so, don't crash the page
                    ok, why = False, f"Couldn't reach Apollo ({type(e).__name__})."
            if ok:
                st.success("Apollo accepted the key.", icon=":material/check_circle:")
            else:
                st.error(f"Apollo refused the key. {why} Check `APOLLO_API_KEY` in `.env`.",
                         icon=":material/error:")
with st.container(border=True):
    st.toggle("Demo mode", value=settings.demo_mode, key="demo_toggle", on_change=_toggle_demo,
              help="Saved in var/app.yaml, overriding DEMO_MODE in .env.")
    if settings.demo_mode:
        st.caption("On: fictional `.example` domains use mock providers, so nothing is spent. "
                   "Real domains use only the providers with a key below.")
    else:
        st.caption("Off: only providers with a key are used. Fictional `.example` domains get "
                   "no contacts, and ICP search needs an Apollo key.")
    samples = sum(is_demo_domain(c.domain) for c in db.list_companies())
    with st.container(horizontal=True, vertical_alignment="center"):
        st.button("Restore sample data", icon=":material/restore:", on_click=_restore_samples,
                  key="restore_samples",
                  help="Adds back the fictional accounts that are missing, with their people, "
                  "touches and tasks. Real accounts are never touched.")
        with st.popover("Delete sample data", icon=":material/delete:",
                        disabled=not samples):
            st.markdown(f"Delete the **{samples}** fictional accounts (reserved `.example` and "
                        "`.test` domains) and everything about them: people, touches, tasks, "
                        "notes. Real accounts stay as they are.")
            st.button("Delete them", type="primary", icon=":material/delete_forever:",
                      key="delete_samples", on_click=_delete_samples)
        st.caption(f"{samples} fictional accounts loaded.")
    if settings.market:
        st.caption(f"Market: companies headquartered in {country_name(settings.market)} only. "
                   "Others are skipped before any contact lookup is paid for. Set "
                   "`ONLY_HQ_COUNTRY` in `.env` (empty for every country).")

status = provider_status()
with st.container(border=True):
    st.subheader("API keys")
    st.caption("Keys are read from `.env` and never shown. A provider without a key is off.")
    st.dataframe(
        pd.DataFrame([{
            "Provider": p.label,
            "Status": "🟢 Connected" if p.enabled else "⚪ Off: no API key",
            "Key in .env": p.env_var,
            "Provides": p.role,
            "Est. cost per call": p.cost,
        } for p in status] + [{
            "Provider": "Anthropic (Claude)",
            "Status": "🟢 Connected" if ai_llm.has_key() else "⚪ Off: template drafts",
            "Key in .env": "ANTHROPIC_API_KEY",
            "Provides": f"Briefs, talk tracks and sequences ({settings.anthropic_model})",
            "Est. cost per call": 0.02,
        }]),
        hide_index=True,
        column_config={"Est. cost per call": st.column_config.NumberColumn(
            format="$%.2f", help="List-price estimate; set your contract rate in the adapter.")},
        alt="Each contact data provider, whether its key is set, and its estimated cost.",
    )

saved = active_providers_config()
defaults = ProvidersConfig.model_validate(read_yaml(settings.providers_config))
labels = {p.name: p.label for p in status}
with st.container(border=True):
    st.subheader("Waterfall")
    st.caption("Providers are tried left to right. For each person, a field stops being looked "
               "up once its confidence reaches the threshold, so later providers are only paid "
               "for what earlier ones couldn't find. Remove and re-add a provider to move it.")
    order = st.multiselect("Order", list(ADAPTERS), default=saved.order, key="p_order",
                           format_func=labels.__getitem__)
    max_contacts = st.slider("People per account", 1, 15, saved.max_contacts,
                             key="p_max_contacts", help="Best personas first.")
    cols = st.columns(len(FIELDS))
    thresholds = {
        f: cols[i].slider(f"{label}: stop at confidence", 0.5, 1.0,
                          saved.thresholds.get(f, 0.8), step=0.05, key=f"p_t_{f}")
        for i, (f, label) in enumerate(FIELDS.items())
    }
    cfg = ProvidersConfig(order=order, max_contacts=max_contacts, thresholds=thresholds)
    dirty = cfg != saved
    with st.container(horizontal=True, vertical_alignment="center"):
        st.button("Save waterfall", type="primary", icon=":material/save:", disabled=not dirty,
                  on_click=_save, args=(cfg,))
        st.button("Discard changes", icon=":material/undo:", disabled=not dirty,
                  on_click=_forget)
        st.button("Reset to defaults", icon=":material/restart_alt:",
                  disabled=saved == defaults and not dirty, on_click=_reset)
        if not order:
            st.caption("With no provider in the waterfall, contacts stay empty.")

jobs = db.list_jobs()
spend: dict[str, float] = {}
for j in jobs:
    spend[j.domain] = spend.get(j.domain, 0.0) + j.cost_usd
with st.container(border=True):
    st.subheader("Spent on data")
    st.caption(f"${sum(spend.values()):,.2f} across {len(jobs)} enrichment jobs. Mock providers "
               "on fictional domains record what the same calls would cost.")
    if spend:
        names = {c.domain: c.name for c in db.list_companies()}
        st.dataframe(
            pd.DataFrame([{"Account": names.get(d, d), "Domain": d, "Spent": v}
                          for d, v in sorted(spend.items(), key=lambda kv: -kv[1])]),
            hide_index=True,
            column_config={"Spent": st.column_config.NumberColumn(format="$%.2f")},
            alt="Data spend per account, highest first.",
        )
