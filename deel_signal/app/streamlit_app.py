"""Entrypoint (`make run`): routes the pages and shows the demo banner on every page."""

import importlib
import threading
from datetime import timedelta

import streamlit as st
from streamlit.navigation.page import StreamlitPage

from deel_signal import maintenance, seed
from deel_signal.app import ui
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import is_demo_domain

st.set_page_config(page_title="Deel Signal", page_icon=":material/insights:", layout="wide")
ui.inject_css()



@st.cache_resource(ttl=timedelta(days=1), show_spinner=False)
def daily_maintenance(db_path: str) -> str:
    """Retention sweep and re-scoring, at most once a day per database."""
    return maintenance.run()


@st.cache_resource(show_spinner=False)
def preload_claude_sdk() -> None:
    """With a key set, import the Anthropic SDK (slow cold) in the background, once per server,
    so the first "Write with Claude" or web search doesn't wait for it."""
    threading.Thread(target=importlib.import_module, args=("anthropic",), daemon=True).start()


@st.cache_resource(ttl=timedelta(days=1), show_spinner=False)
def daily_reseed(db_path: str) -> None:
    """Public demo only: a fresh fictional dataset each day, whatever visitors changed."""
    seed.main()


if get_settings().public_demo:
    st.set_option("client.showErrorDetails", "none")
    daily_reseed(str(get_settings().db_path))
daily_maintenance(str(get_settings().db_path))
if get_settings().anthropic_api_key:
    preload_claude_sdk()

PAGES = {
    "Prospecting": [
        st.Page(
            "app_pages/home.py",
            title="Pipeline",
            icon=":material/dashboard:",
            default=True,
            help="KPIs, where your accounts are hiring, and the 10 accounts to call today.",
        ),
        st.Page(
            "app_pages/discovery.py",
            title="Account discovery",
            icon=":material/travel_explore:",
            help="Enrich company domains from their website, job boards and press pages, "
            "with live stage-by-stage progress.",
        ),
        st.Page(
            "app_pages/account.py",
            title="Account detail",
            icon=":material/domain:",
            help="One account's score and why, every signal with its source, and where they hire.",
        ),
        st.Page(
            "app_pages/contacts.py",
            title="Contacts",
            icon=":material/contacts:",
            help="Who to call, with every field's source, confidence and verification.",
        ),
        st.Page(
            "app_pages/call_mode.py",
            title="Call mode",
            icon=":material/call:",
            help="One person at a time in call-window order. Log each call with one key.",
        ),
        st.Page(
            "app_pages/sequences.py",
            title="Sequences",
            icon=":material/forward_to_inbox:",
            help="A 3-touch email, call and LinkedIn draft per contact. Edit and copy; "
            "nothing is ever sent.",
        ),
        st.Page(
            "app_pages/exports.py",
            title="Exports",
            icon=":material/download:",
            help="The account list as CSV and a one-page PDF brief per account.",
        ),
        st.Page(
            "app_pages/analytics.py",
            title="Analytics",
            icon=":material/insights:",
            help="Activity against goals, and which signals, people and steps book meetings.",
        ),
    ],
    "Settings": [
        st.Page(
            "app_pages/settings.py",
            title="Scoring settings",
            icon=":material/tune:",
            help="Tune the scoring weights and watch the ranking move before you save.",
        ),
        st.Page(
            "app_pages/providers.py",
            title="Data providers",
            icon=":material/hub:",
            help="API key status, the contact waterfall order, and spend on data.",
        ),
    ],
    "Compliance": [
        st.Page(
            "app_pages/compliance.py",
            title="Compliance",
            icon=":material/verified_user:",
            help="Region rules, suppression list, data subject requests, retention, the audit "
            "log and crawler rules.",
        ),
        st.Page(
            "app_pages/styleguide.py",
            title="Styleguide",
            icon=":material/palette:",
            help="Every UI component and state, with the design tokens behind them.",
        ),
    ],
}
page = st.navigation(PAGES)
companies = db.list_companies()


@st.dialog("Jump to", width="medium")
def command_palette() -> None:
    """Ctrl+K: any account, contact or page, by typing part of its name."""
    by_id = {c.id: c for c in companies}
    every = [p for pages in PAGES.values() for p in pages]
    targets: dict[str, tuple[StreamlitPage, dict[str, str]]] = {
        f"Page: {p.title}": (p, {}) for p in every}
    account = next(p for p in every if p.url_path == "account")
    for c in companies:
        targets[f"Account: {c.name} ({c.domain})"] = (account, {"account": c.domain})
    for person in db.list_contacts():
        if (c := by_id.get(person.company_id)) is not None:
            label = f"Contact: {person.full_name}, {person.title or 'no title'} at {c.name}"
            targets[label] = (account, {"account": c.domain})
    choice = st.selectbox("Search", list(targets), index=None,
                          placeholder="Type an account, contact or page",
                          label_visibility="collapsed")
    st.caption("Arrow keys to move, Enter to open, Esc to close.")
    if choice:
        target, params = targets[choice]
        st.switch_page(target, query_params=params)


with st.sidebar:
    st.markdown("**Deel Signal**")
    st.caption("Account and contact intelligence for global-hiring prospects.")
    if st.button("Search", icon=":material/search:", shortcut="Ctrl+K", width="stretch",
                 help="Jump to any account, contact or page"):
        command_palette()

# A toast and a burst of sparks when an account turns HOT since this session last looked.
hot = {c.domain: c.name for c in companies if c.temperature == "HOT"}
if (seen := st.session_state.get("hot_seen")) is not None:
    for domain in hot.keys() - seen:
        st.toast(f"{hot[domain]} just turned HOT", icon=":material/local_fire_department:")
        st.html(ui.ember())
st.session_state["hot_seen"] = set(hot)

# The banner also shows with demo mode off while the fictional dataset is still loaded.
demo = [is_demo_domain(c.domain) for c in companies]
if get_settings().demo_mode or any(demo):
    st.warning(
        ("Companies on the reserved `.example` domains, and their people, emails and phones, "
         "are invented. The other companies are real, from public sources and licensed "
         "providers." if not all(demo) else
         "Every company, person, email and phone number shown is invented. Domains use the "
         "reserved `.example` TLD and phones use ranges set aside for fiction."),
        title="DEMO MODE: fictional data",
        icon=":material/science:",
    )

page.run()
