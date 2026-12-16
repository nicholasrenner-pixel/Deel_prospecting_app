"""Entrypoint (`make run`): routes the pages and shows the demo banner on every page."""

import importlib
import threading
from datetime import timedelta

import streamlit as st

from deel_signal import maintenance
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import is_demo_domain

st.set_page_config(page_title="Deel Signal", page_icon=":material/insights:", layout="wide")



@st.cache_resource(ttl=timedelta(days=1), show_spinner=False)
def daily_maintenance(db_path: str) -> str:
    """Retention sweep and re-scoring, at most once a day per database."""
    return maintenance.run()


@st.cache_resource(show_spinner=False)
def preload_claude_sdk() -> None:
    """With a key set, import the Anthropic SDK (slow cold) in the background, once per server,
    so the first "Write with Claude" or web search doesn't wait for it."""
    threading.Thread(target=importlib.import_module, args=("anthropic",), daemon=True).start()


daily_maintenance(str(get_settings().db_path))
if get_settings().anthropic_api_key:
    preload_claude_sdk()

page = st.navigation({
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
            "app_pages/sequences.py",
            title="Sequences",
            icon=":material/forward_to_inbox:",
            help="A 3-touch email, call and LinkedIn draft per contact. Edit and copy; "
            "nothing is ever sent.",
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
    ],
})

with st.sidebar:
    st.markdown("**Deel Signal**")
    st.caption("Account and contact intelligence for global-hiring prospects.")

# The banner also shows with demo mode off while the fictional dataset is still loaded.
demo = [is_demo_domain(c.domain) for c in db.list_companies()]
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
