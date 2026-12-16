"""Compliance: region rules, suppression list, data subject requests, retention, audit, crawler."""

import json
from collections import Counter
from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from deel_signal.core import compliance as cp
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.http import BLOCKED_DOMAINS
from deel_signal.core.models import Contact, utcnow
from deel_signal.core.scoring import country_name

settings = get_settings()
now = utcnow()
contacts = db.list_contacts()
companies = {c.id: c for c in db.list_companies()}
suppression = db.list_suppression()
audit = db.list_audit(limit=2000)
last_sweep = next((a for a in audit if a.action == "retention"), None)

st.title("Compliance")
st.caption("Enforced in code, not left to the rep: suppressed people are never looked up, stored "
           "or drafted for; contact data past its TTL is deleted daily; every fetch, enrichment, "
           "export and deletion is logged; and one click answers a data subject request.")

with st.container(horizontal=True):
    st.metric("Contacts held", len(contacts), border=True)
    st.metric("EU/UK with a lawful-basis record",
              f"{sum(bool(c.lawful_basis) for c in contacts)} of "
              f"{sum(c.region_rule in ('GDPR', 'UK_GDPR') for c in contacts)}", border=True)
    st.metric("Suppression entries", len(suppression), border=True)
    st.metric("Contacts blocked", sum(c.do_not_contact for c in contacts), border=True)
    st.metric("Retention TTL", f"{settings.retention_days} days", border=True)

regions, supp, dsr, retention, log, crawler = st.tabs([
    ":material/public: Region rules", ":material/block: Suppression list",
    ":material/person_search: Data subject requests", ":material/schedule: Retention",
    ":material/receipt_long: Audit log", ":material/travel_explore: Crawler rules"])

# --- Region rules ----------------------------------------------------------------------------
with regions:
    counts = Counter(c.region_rule for c in contacts)
    st.caption("Each contact is tagged by country with the privacy regime that applies. "
               "Opt-out lines in drafted emails follow the tag.")
    st.dataframe(pd.DataFrame([{
        "Rule": rule.replace("_", " "), "Contacts": counts.get(rule, 0), "What we do": what,
    } for rule, what in cp.RULES.items()]), hide_index=True,
        column_config={"What we do": st.column_config.TextColumn(width="large")},
        alt="Contacts per privacy regime and how each regime is handled.")
    st.markdown("**Lawful-basis record for EU and UK contacts**")
    st.caption(cp.LEGITIMATE_INTEREST_NOTE + " Each record also names the providers the data "
               "came from, and every field keeps its source, retrieval date and confidence.")

# --- Suppression -----------------------------------------------------------------------------
with supp:
    st.caption("Global do-not-contact list, checked before every lookup, save, draft and "
               "export. A person is written as `Full Name @ company-domain`.")
    with st.form("add_suppression", clear_on_submit=True, border=True):
        kind_col, value_col, reason_col = st.columns([1, 2, 2])
        kind = kind_col.selectbox("Kind", cp.KINDS)
        value = value_col.text_input("Value", placeholder="jane@acme.com, acme.com, or "
                                     "Jane Doe @ acme.com")
        reason = reason_col.text_input("Reason", placeholder="Asked not to be contacted")
        if st.form_submit_button("Add to suppression list", icon=":material/block:"):
            try:
                added = cp.add_suppression(kind, value, reason)
                st.toast("Added." if added else "Already on the list.")
                st.rerun()
            except ValueError as e:
                st.error(str(e))

    up_col, down_col = st.columns(2)
    with up_col:
        upload = st.file_uploader("Import CSV (kind,value,reason)", type="csv")
        if upload and st.button("Import", icon=":material/upload:"):
            added, problems = cp.import_csv(upload.getvalue().decode("utf-8", errors="replace"))
            st.success(f"Imported {added} new entries.")
            for p in problems[:10]:
                st.warning(p)
    with down_col:
        st.download_button(
            "Export suppression list (CSV)", cp.export_csv(suppression),
            file_name="suppression_list.csv", mime="text/csv", icon=":material/download:",
            on_click=lambda: db.audit("export", "compliance",
                                      f"Suppression list CSV, {len(suppression)} entries"))

    if suppression:
        picked = st.dataframe(
            pd.DataFrame([{"Kind": e.kind, "Value": e.value, "Reason": e.reason,
                           "Added": e.created_at} for e in suppression]),
            hide_index=True, on_select="rerun", selection_mode="multi-row", key="supp_table",
            column_config={"Added": st.column_config.DatetimeColumn(format="MMM D, YYYY")},
            alt="Suppression list entries.")
        rows = picked.selection.rows
        if st.button(f"Remove {len(rows)} selected", disabled=not rows,
                     icon=":material/delete:"):
            cp.remove_suppression([suppression[i].id for i in rows if suppression[i].id])
            st.rerun()
    else:
        st.caption("The list is empty.")

# --- Data subject requests -------------------------------------------------------------------
with dsr:
    st.caption("Search by email or name. Export everything held on the person (access request), "
               "or delete it all in one click (erasure request), including their sequences, AI "
               "drafts and any cached web page that mentions them.")
    query = st.text_input("Email address or full name", key="dsr_query",
                          placeholder="name@company.example")
    found = cp.find_subject(query) if query else []
    if query and not found:
        st.info("Nothing held on that email or name.", icon=":material/check_circle:")
    if found:
        st.dataframe(pd.DataFrame([{
            "Name": c.full_name, "Title": c.title,
            "Company": companies[c.company_id].name if c.company_id in companies else "",
            "Work email": c.work_email.value if c.work_email else "",
            "Country": c.location_country or "", "Rule": c.region_rule.replace("_", " "),
            "Older values kept": sum(map(len, c.field_history.values())),
        } for c in found]), hide_index=True, alt="Contact records matching the request.")
        export_col, delete_col = st.columns(2)
        with export_col, st.container(border=True):
            st.markdown("**Access request**")
            st.download_button(
                "Export everything (JSON)",
                json.dumps(cp.export_subject(found), indent=2, ensure_ascii=False),
                file_name="data_subject_export.json", mime="application/json",
                icon=":material/download:", on_click="ignore")
        with delete_col, st.container(border=True):
            st.markdown("**Erasure request**")
            st.checkbox("Add them to the suppression list, so they're never collected again",
                        value=True, key="dsr_keep")
            sure = st.checkbox(f"I want to delete all data on {len(found)} record(s)",
                               key="dsr_sure")

            def erase(people: list[Contact]) -> None:  # a callback: runs before widgets redraw
                ss = st.session_state
                ss["dsr_done"] = cp.erase_subject(people, suppress=ss["dsr_keep"])
                ss["dsr_query"], ss["dsr_sure"] = "", False

            st.button("Delete everything", type="primary", disabled=not sure,
                      icon=":material/delete_forever:", on_click=erase, args=(found,))
    if done := st.session_state.pop("dsr_done", None):
        st.success(done + ".", icon=":material/check_circle:")

# --- Retention -------------------------------------------------------------------------------
with retention:
    ttl = settings.retention_days
    ages = [(now - cp.last_collected(c)).days for c in contacts]
    st.caption(f"Contact data is kept {ttl} days from when it was collected (`RETENTION_DAYS` in "
               "`.env`). A daily job deletes anything older, along with expired older field "
               "values. Re-running discovery afterwards buys fresh, re-verified data.")
    if last_sweep:
        st.markdown(f"**Last sweep** {last_sweep.at:%b %d, %H:%M} UTC: {last_sweep.detail}.")
    if ages:
        hist = px.histogram(pd.DataFrame({"Days since collected": ages}),
                            x="Days since collected", nbins=20, range_x=[0, ttl + 5])
        hist.add_vline(x=ttl, line_dash="dash", annotation_text="TTL")
        hist.update_layout(margin={"l": 0, "r": 0, "t": 10, "b": 0}, height=220,
                           yaxis_title="Contacts")
        st.plotly_chart(hist, alt=f"Age of contact data in days; the {ttl}-day TTL is marked.")
    soon = sorted((c for c in contacts
                   if (now - cp.last_collected(c)).days >= ttl - cp.WARN_DAYS),
                  key=cp.last_collected)
    if soon:
        st.markdown(f"**Expiring within {cp.WARN_DAYS} days**")
        st.dataframe(pd.DataFrame([{
            "Name": c.full_name,
            "Company": companies[c.company_id].name if c.company_id in companies else "",
            "Collected": cp.last_collected(c),
            "Deleted on": cp.last_collected(c) + timedelta(days=ttl),
        } for c in soon]), hide_index=True,
            column_config={"Collected": st.column_config.DateColumn(format="MMM D, YYYY"),
                           "Deleted on": st.column_config.DateColumn(format="MMM D, YYYY")},
            alt="Contacts whose data reaches the retention limit soon.")
    if st.button("Run the retention sweep now", icon=":material/cleaning_services:"):
        st.session_state["sweep"] = cp.retention_sweep().summary()
        st.rerun()
    if msg := st.session_state.pop("sweep", None):
        st.success(msg + ".")

# --- Audit log -------------------------------------------------------------------------------
with log:
    st.caption("Every fetch, enrichment, AI draft, export, suppression change and deletion, "
               "newest first. Deletions record counts, never the person's details.")
    actions = sorted({a.action for a in audit})
    shown_actions = st.multiselect("Actions", actions, placeholder="All actions")
    search = st.text_input("Search details", placeholder="e.g. lumorapay.example")
    rows = [a for a in audit if (not shown_actions or a.action in shown_actions)
            and search.lower() in f"{a.detail} {a.source}".lower()]
    table = pd.DataFrame([{"When": a.at, "Action": a.action, "Source": a.source,
                           "Detail": a.detail, "Request id": a.request_id or ""} for a in rows])
    st.dataframe(table, hide_index=True,
                 column_config={"When": st.column_config.DatetimeColumn(
                     format="MMM D, HH:mm:ss"), "Detail": st.column_config.TextColumn(
                     width="large")},
                 alt="Audit log entries, newest first.")
    st.download_button("Export audit log (CSV)", table.to_csv(index=False),
                       file_name="audit_log.csv", mime="text/csv", icon=":material/download:",
                       on_click=lambda: db.audit("export", "compliance",
                                                 f"Audit log CSV, {len(rows)} entries"))

# --- Crawler rules ---------------------------------------------------------------------------
with crawler:
    contact_set = bool(settings.crawler_contact_email)
    st.dataframe(pd.DataFrame([
        {"Rule": "robots.txt", "How it's enforced":
            "Checked before every page; a disallowed path is never fetched."},
        {"Rule": "Rate limit", "How it's enforced":
            f"1 request per {settings.crawl_seconds_per_request:g} s per domain, at most "
            f"{settings.crawl_max_pages} pages per site, {settings.max_concurrent_domains} sites "
            "at once."},
        {"Rule": "Identification", "How it's enforced":
            f"User-Agent `{settings.user_agent}`" if contact_set else
            "Discovery of real domains is blocked until CRAWLER_CONTACT_EMAIL is set in .env, "
            "so site owners can reach us."},
        {"Rule": "No LinkedIn scraping", "How it's enforced":
            f"The HTTP client refuses any request to {', '.join(BLOCKED_DOMAINS)}, and "
            "Claude's web search blocks the same domains. LinkedIn URLs come only from "
            "licensed providers or the company's own site."},
        {"Rule": "No auth walls or CAPTCHAs", "How it's enforced":
            "Public pages only, with no logins, cookies or CAPTCHA solving. A site whose "
            "robots.txt answers 401 or 403 is treated as a bot wall and not crawled."},
        {"Rule": "Personal contact data", "How it's enforced":
            "Never scraped. Emails and phones come only from licensed providers; personal "
            "emails are dropped even when a provider returns them. From a company's own site "
            "the app keeps only the names and titles of the leaders it publishes, with the "
            "page as the source. Web search returns company facts only."},
        {"Rule": "Market", "How it's enforced":
            f"Only companies headquartered in {country_name(settings.market)} are prospected "
            "(ONLY_HQ_COUNTRY); others are skipped before any contact lookup."
            if settings.market else "Every country (ONLY_HQ_COUNTRY is empty)."},
    ]), hide_index=True,
        column_config={"How it's enforced": st.column_config.TextColumn(width="large")},
        alt="Crawler and data-collection rules and how each is enforced.")
    fetches = [a for a in audit if a.action == "fetch"]
    st.caption(f"{len(fetches)} fetches in the last {len(audit)} audit entries.")
