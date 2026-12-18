"""Contacts: who to call at each account, with every field's source, confidence and check."""

import pandas as pd
import streamlit as st

from deel_signal.core import db
from deel_signal.core.models import Contact, FieldValue
from deel_signal.core.scoring import country_name
from deel_signal.exports import csv_export

NOT_LICENSED = "Not available from licensed sources"
CHECK_LABELS = {"valid": "Valid", "risky": "Risky", "invalid": "Invalid"}


def badge(f: FieldValue | None, *, checked: bool = True) -> str:
    """Green/yellow/red by confidence; a failed or uncertain check caps the colour."""
    if f is None:
        return NOT_LICENSED
    level = 2 if f.confidence >= 0.8 else 1 if f.confidence >= 0.5 else 0
    if f.status == "invalid":
        level = 0
    elif f.status == "risky" or (checked and f.status is None):
        level = min(level, 1)
    words = [CHECK_LABELS.get(f.status or "", "Unchecked") if checked else "",
             f"{f.confidence:.0%}", f.label.replace("_", " ") if f.label else "",
             f.source.replace("_", " ")]
    return f"{'🔴🟡🟢'[level]} " + " · ".join(w for w in words if w)


def email_check(c: Contact) -> str:
    return CHECK_LABELS.get(c.work_email.status or "", "Unchecked") if c.work_email else "No email"


st.title("Contacts")
contacts = db.list_contacts()
companies = {c.id: c for c in db.list_companies(market_only=True)}
if not contacts:
    st.info("Run `make demo`, or discover an account with a contact provider configured.",
            title="No contacts yet", icon=":material/inbox:")
    st.stop()

domains = sorted({companies[c.company_id].domain for c in contacts if c.company_id in companies})
with st.container(horizontal=True):
    account = st.selectbox("Account (domain)", ["All accounts", *domains], key="company",
                           bind="query-params", width=260)
    personas = st.multiselect("Persona", sorted({c.persona for c in contacts}), width=260)
    seniorities = st.multiselect("Seniority", ["C-level", "VP", "Director", "Manager", "IC"],
                                 width=220)
    countries = st.multiselect("Country", sorted({c.location_country for c in contacts
                                                  if c.location_country}),
                               format_func=country_name, width=240)
    checks = st.multiselect("Email check", ["Valid", "Risky", "Invalid", "Unchecked",
                                            "No email"], width=240)

shown = [
    c for c in contacts
    if c.company_id in companies
    and (account == "All accounts" or companies[c.company_id].domain == account)
    and (not personas or c.persona in personas)
    and (not seniorities or c.seniority in seniorities)
    and (not countries or c.location_country in countries)
    and (not checks or email_check(c) in checks)
]
shown.sort(key=lambda c: -c.contact_score)

with st.container(horizontal=True):
    st.metric("Contacts", len(shown), border=True)
    st.metric("Verified work email", sum(email_check(c) == "Valid" for c in shown), border=True)
    st.metric("With a business phone", sum(c.business_phone is not None for c in shown),
              border=True)
    st.metric("LinkedIn profile", sum(c.linkedin_url is not None for c in shown), border=True)

table = pd.DataFrame([{
    "Score": c.contact_score,
    "Name": f"🚫 {c.full_name}" if c.do_not_contact else c.full_name,
    "Title": c.title,
    "Persona": c.persona,
    "Account": companies[c.company_id].name,
    "Country": country_name(c.location_country) if c.location_country else "",
    "Email": f"mailto:{c.work_email.value}" if c.work_email else None,
    "Email check": badge(c.work_email),
    "Phone": f"tel:{c.business_phone.value}" if c.business_phone else None,
    "Phone check": badge(c.business_phone),
    "LinkedIn": c.linkedin_url.value if c.linkedin_url else None,
    "LinkedIn source": badge(c.linkedin_url, checked=False),
    "Website": str(companies[c.company_id].website),
} for c in shown])
st.caption("Select a row for every field's source, retrieval date and history. 🟢 confident and "
           "verified · 🟡 unconfirmed · 🔴 failed a check or low confidence · 🚫 on the "
           "suppression list: do not contact.")
event = st.dataframe(
    table,
    hide_index=True,
    on_select="rerun",
    selection_mode="single-row",
    key="contacts_table",
    column_config={
        "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.0f"),
        "Email": st.column_config.LinkColumn(display_text=r"mailto:(.*)"),
        "Phone": st.column_config.LinkColumn(display_text=r"tel:(.*)"),
        "LinkedIn": st.column_config.LinkColumn(display_text="Profile"),
        "Website": st.column_config.LinkColumn(display_text=r"https?://([^/]+)"),
    },
    alt="Contacts ranked by score with email, phone and LinkedIn, each with its source and "
        "verification.",
)

with st.container(horizontal=True, vertical_alignment="center"):
    for fmt, label in (("csv", "CSV"), ("hubspot", "HubSpot"), ("salesforce", "Salesforce")):
        export = csv_export.build(shown, companies, fmt)
        st.download_button(
            f"Export {label}", export.data, file_name=export.filename, mime="text/csv",
            icon=":material/download:", disabled=not export.exported, key=f"export_{fmt}",
            on_click=csv_export.log_download, args=(export,),
            help="The filtered contacts, minus anyone on the suppression list. HubSpot and "
                 "Salesforce files use their field names; fields ending in __c or starting "
                 "with deel_signal_ are custom fields to create once.")
    if blocked := export.excluded.total():
        st.caption(f"{blocked} suppressed contact(s) left out of every export.")

if rows := event.selection.rows:
    c = shown[rows[0]]
    with st.container(border=True):
        st.subheader(f"{c.full_name}, {c.title}")
        st.caption(f"{c.persona} · {c.seniority} · {companies[c.company_id].name} · "
                   f"privacy regime: {c.region_rule.replace('_', ' ')}")
        if c.lawful_basis:
            st.caption(c.lawful_basis)
        rows_out = []
        fields = [("Work email", "work_email"), ("Business phone", "business_phone"),
                  ("LinkedIn", "linkedin_url")]
        if c.listed_on:
            fields.insert(0, ("Named on", "listed_on"))
        for label, name in fields:
            for f, current in [(getattr(c, name), True),
                               *((h, False) for h in c.field_history.get(name, []))]:
                rows_out.append({
                    "Field": label if current else f"{label} (older)",
                    "Value": f.value if f else NOT_LICENSED,
                    "Source": f.source.replace("_", " ") if f else "",
                    "Found at": str(f.source_url) if f and f.source_url else None,
                    "Retrieved": f.retrieved_at if f else None,
                    "Confidence": f.confidence if f else None,
                    "Check": f"{f.status or 'unchecked'} ({f.verification_method})"
                    if f and f.verification_method else (f.status or "") if f else "",
                    "Line type": (f.label or "").replace("_", " ") if f else "",
                })
        st.dataframe(
            pd.DataFrame(rows_out), hide_index=True,
            column_config={
                "Found at": st.column_config.LinkColumn(),
                "Retrieved": st.column_config.DatetimeColumn(format="MMM D, YYYY"),
                "Confidence": st.column_config.ProgressColumn(min_value=0, max_value=1,
                                                              format="percent"),
            },
            alt=f"Provenance of every contact field for {c.full_name}.",
        )
        if c.do_not_contact:
            st.warning("On the suppression list: no outreach is drafted or exported.",
                       icon=":material/block:")
        st.page_link("app_pages/sequences.py", label=f"Draft outreach to {c.full_name}",
                     icon=":material/forward_to_inbox:",
                     query_params={"company": companies[c.company_id].domain,
                                   "contact": str(c.id)})
