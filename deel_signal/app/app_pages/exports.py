"""Exports: the account list as CSV, and a one-page PDF brief per account. Downloads only:
nothing is sent anywhere, and every download is written to the audit log."""

import streamlit as st

from deel_signal.core import db
from deel_signal.exports import csv_export, pdf_brief

st.title("Exports")
st.caption("Files to download. Nothing is sent anywhere, and each download goes in the audit "
           "log. Contact exports (CSV, HubSpot, Salesforce) are on the Contacts page, minus "
           "anyone on the suppression list.")

companies = db.list_companies(market_only=True)
states = db.list_states()
if not companies:
    st.info("No accounts yet.", icon=":material/inbox:")
    st.stop()

with st.container(border=True):
    st.subheader("Account list", anchor=False)
    st.caption(f"{len(companies)} accounts with score, temperature, status, lead product and "
               "why now. UTF-8 with a BOM so Excel shows every name; cells that start like a "
               "formula are made text.")
    text = csv_export.accounts_csv(companies, states)
    st.download_button("Download accounts CSV", csv_export.BOM + text.encode("utf-8"),
                       file_name="deel_signal_accounts.csv", mime="text/csv",
                       icon=":material/download:", key="export_accounts",
                       on_click=db.audit, args=("export", "export_accounts",
                                                f"{len(companies)} accounts to CSV"))

with st.container(border=True):
    st.subheader("Account brief (PDF)", anchor=False)
    names = {c.name: c for c in companies}
    pick = st.selectbox("Account", list(names), key="pdf_account")
    c = names[pick]
    data = pdf_brief.account_pdf(c, db.get_state(c.domain), db.list_contacts(c.id),
                                 db.list_touches(c.domain))
    st.download_button("Download PDF brief", data, file_name=f"{c.domain}_brief.pdf",
                       mime="application/pdf", icon=":material/picture_as_pdf:",
                       key="export_pdf", on_click=db.audit,
                       args=("export", "export_pdf", f"PDF brief for {c.domain}"))
