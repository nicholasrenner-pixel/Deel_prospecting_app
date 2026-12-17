"""Sequences: a 3-touch draft per contact. Editable and copyable; the app never sends anything."""

import hashlib

import streamlit as st

from deel_signal.ai import briefs, sequences
from deel_signal.app import ai_view
from deel_signal.core import db
from deel_signal.core.models import Company, Contact, Sequence, utcnow
from deel_signal.core.scoring import SIGNAL_LABELS

st.title("Sequences")
st.caption("Deel Signal never sends anything. Copy each touch into your own email, dialer or "
           "LinkedIn, using the copy icon at the top right of each box.")

companies = [c for c in db.list_companies(market_only=True) if db.list_contacts(c.id)]
if not companies:
    st.info("No contacts yet. Contacts come only from licensed providers: run `make demo`, or "
            "add a provider key and discover an account.", icon=":material/inbox:")
    st.stop()

by_domain: dict[str, Company] = {c.domain: c for c in companies}
domain = st.selectbox("Account (domain)", list(by_domain), key="company", bind="query-params",
                      width=420)
c = by_domain[domain]
people = sorted(db.list_contacts(c.id), key=lambda p: -p.contact_score)
want = st.query_params.get("contact")
p: Contact = st.selectbox(
    "Contact", people, key=f"contact_{c.domain}",
    index=next((i for i, x in enumerate(people) if str(x.id) == want), 0),
    format_func=lambda x: f"{x.full_name}, {x.title} ({x.persona})", width=420)

if p.do_not_contact:
    st.warning(f"{p.full_name} is marked do not contact, so no sequence is drafted.",
               icon=":material/block:")
    st.stop()
if not briefs.grounds(c):
    st.info("This account has no positive buying signal yet, so there's nothing to ground a "
            "sequence on. Re-run discovery to collect signals.", icon=":material/info:")
    st.stop()

with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader(f"3 touches for {sequences.first_name(p)}")
        d = ai_view.draft(sequences.task(c, p), key="write_sequence")
    saved = db.get_sequence(p.id)
    seq: Sequence | None = saved or (sequences.to_sequence(d.output, p, d.run.model) if d else None)
    if seq is None:
        ai_view.status(d, "sequence")
        st.stop()
    if saved:
        st.caption(f"Your edited version, saved {saved.created_at:%b %d, %H:%M} UTC. First "
                   f"drafted by {saved.written_by}.")
    else:
        ai_view.status(d, "sequence")

    # Keys follow the text, so a new draft or saved edit refills the edit boxes.
    text = "\x00".join([seq.email_subject, seq.email_body, seq.call_opener, seq.voicemail,
                        seq.linkedin_note])
    tag = f"{p.id}_{hashlib.sha256(text.encode()).hexdigest()[:12]}"
    editing = st.toggle("Edit", key=f"edit_{p.id}")
    email, call, linkedin = st.tabs([":material/mail: Email", ":material/call: Call",
                                     ":material/link: LinkedIn"])
    with email:
        if editing:
            st.text_input("Subject", seq.email_subject, key=f"subject_{tag}")
            st.text_area("Body", seq.email_body, height=320, key=f"body_{tag}")
        else:
            st.code(f"Subject: {seq.email_subject}\n\n{seq.email_body}", language=None,
                    wrap_lines=True)
    with call:
        if editing:
            st.text_area("Call opener", seq.call_opener, key=f"opener_{tag}")
            st.text_area("Voicemail", seq.voicemail, key=f"voicemail_{tag}")
        else:
            st.markdown("**Call opener**")
            st.code(seq.call_opener, language=None, wrap_lines=True)
            st.markdown("**Voicemail**")
            st.code(seq.voicemail, language=None, wrap_lines=True)
    with linkedin:
        if editing:
            st.text_area("Connection note", seq.linkedin_note, max_chars=sequences.LINKEDIN_MAX,
                         key=f"note_{tag}")
        else:
            st.code(seq.linkedin_note, language=None, wrap_lines=True)
            st.caption(f"{len(seq.linkedin_note)} of {sequences.LINKEDIN_MAX} characters.")

    by_id = {s.id: s for s in c.signals}
    used = [by_id[i] for i in seq.signal_ids if i in by_id]
    if used:
        st.markdown("**Grounded in:** " + ", ".join(
            f"[{SIGNAL_LABELS[s.type]}]({s.evidence_url})" for s in used))

    def save_edits() -> None:
        ss = st.session_state
        db.save_sequence(seq.model_copy(update={
            "email_subject": ss[f"subject_{tag}"], "email_body": ss[f"body_{tag}"],
            "call_opener": ss[f"opener_{tag}"], "voicemail": ss[f"voicemail_{tag}"],
            "linkedin_note": ss[f"note_{tag}"], "edited": True, "created_at": utcnow()}))
        db.audit("sequence_saved", "user", f"edited sequence for contact {p.id}")
        ss[f"edit_{p.id}"] = False

    def discard() -> None:
        db.delete_sequence(p.id)
        db.audit("sequence_reset", "user", f"discarded edits for contact {p.id}")

    with st.container(horizontal=True):
        if editing:
            st.button("Save edits", type="primary", icon=":material/save:", on_click=save_edits)
        if saved:
            st.button("Discard my edits", icon=":material/undo:", on_click=discard,
                      help="Go back to the latest draft.")
