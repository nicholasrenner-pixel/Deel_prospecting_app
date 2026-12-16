"""3-touch sequence per contact: an email, a call opener and voicemail, and a LinkedIn note.

The app never sends anything: the rep copies each touch into their own email, dialer or
LinkedIn. Only the contact's first name, title, persona and country go to the model, never
their email address or phone number.
"""

from __future__ import annotations

from typing import Any, get_args

from pydantic import BaseModel, Field

from deel_signal.ai.briefs import seen, strongest
from deel_signal.ai.llm import Claim, Task, account_context, grounding_problems
from deel_signal.ai.talk_tracks import PLAYBOOK
from deel_signal.core.models import Company, Contact, RegionRule, Sequence, SignalType
from deel_signal.core.scoring import country_list, country_name

LINKEDIN_MAX = 300


class SequenceDraft(BaseModel):
    email_subject: str = Field(description="A few words, plain, no clickbait")
    email_body: str = Field(description="Under 120 words, from the greeting to [Your name]")
    call_opener: str = Field(description="The first 20 seconds of the call, ending in a question")
    voicemail: str = Field(description="Under 30 seconds, with one reason to call back")
    linkedin_note: str = Field(max_length=LINKEDIN_MAX, description="Connection note, no pitch")
    signal_ids: list[str] = Field(description="signal_id of every signal the touches mention")


# Appended by the app, not the model, so every email carries the right line for its region.
# GDPR and UK GDPR (Art. 14) expect the source of the data to be stated; CASL expects the
# sender's identity, a mailing address and a way to unsubscribe.
OPT_OUT: dict[RegionRule, str] = {
    "GDPR": "I found your work email through {source}. If you'd rather not hear from me, reply "
            "and I won't contact you again.",
    "UK_GDPR": "I found your work email through {source}. If you'd rather not hear from me, "
               "reply and I won't contact you again.",
    "CASL": "[Your name], Deel, [mailing address]. Reply \"unsubscribe\" and I won't email you "
            "again.",
}
DEFAULT_OPT_OUT = "Not the right person, or not a priority? Reply and I won't follow up."


SOURCE_NAMES = {"apollo": "Apollo", "hunter": "Hunter", "pdl": "People Data Labs",
                "company_website": "your company's website"}


def first_name(p: Contact) -> str:
    return p.full_name.split()[0]


def the(country: str) -> str:
    """'United Kingdom' -> 'the United Kingdom', for 'hiring outside the United Kingdom'."""
    plural = country.startswith(("United ", "Netherlands", "Philippines", "Czech", "Bahamas"))
    return f"the {country}" if plural else country


def opt_out(p: Contact) -> str:
    raw = p.work_email.source.removeprefix("mock_") if p.work_email else ""
    source = SOURCE_NAMES.get(raw, raw.replace("_", " ") or "a licensed data provider")
    return OPT_OUT.get(p.region_rule, DEFAULT_OPT_OUT).format(source=source)


def to_sequence(d: SequenceDraft, p: Contact, written_by: str) -> Sequence:
    return Sequence(contact_id=p.id, email_subject=d.email_subject,
                    email_body=f"{d.email_body.rstrip()}\n\n{opt_out(p)}",
                    call_opener=d.call_opener, voicemail=d.voicemail,
                    linkedin_note=d.linkedin_note, signal_ids=d.signal_ids, written_by=written_by)


def check(out: SequenceDraft, ctx: dict[str, Any]) -> list[str]:
    return grounding_problems(out, [Claim(text=out.email_subject, signal_ids=out.signal_ids)],
                              ctx)


def task(c: Company, p: Contact) -> Task[SequenceDraft]:
    ctx = {**account_context(c), "contact": {
        "first_name": first_name(p), "title": p.title, "persona": p.persona,
        "country": country_name(p.location_country) if p.location_country else None}}
    return Task("sequence", str(p.id), "sequence.v1.jinja", ctx, SequenceDraft,
                check=lambda out: check(out, ctx),
                template_draft=lambda: template_sequence(c, p))


# --- Template draft (no API key) -----------------------------------------------------------------


def template_sequence(c: Company, p: Contact) -> SequenceDraft:
    prefer, pain, _ = PLAYBOOK[p.persona]
    s = (strongest(c, prefer) or strongest(c, list(get_args(SignalType))))[0]
    first = first_name(p)
    home = the(country_name(c.hq_country)) if c.hq_country else "your home country"
    subject = {
        "new_country": f"hiring in {country_name(s.countries[0])}" if s.countries else None,
        "funding": f"after the {c.funding_stage}" if c.funding_stage else "after the raise",
        "hr_leader_hired": "the new people role",
    }.get(s.type) or f"{c.name} hiring abroad"
    body = (f"Hi {first},\n\n{seen(s)} {pain}\n\nDeel can employ people for you in countries "
            "where you have no entity, and run payroll and contractor payments on one "
            "platform.\n\nWorth a 15-minute call to compare notes on how you handle it today?"
            "\n\n[Your name]")
    abroad = [k for k in c.open_roles_by_country if k != c.hq_country]
    hiring = country_list(sorted(abroad, key=lambda k: -c.open_roles_by_country[k]), 2)
    note = (f"Hi {first}, I work with people and finance teams at Deel on hiring across "
            f"countries. I saw {c.name} is hiring in {hiring}, so I thought it'd be good to "
            "connect." if hiring else
            f"Hi {first}, I work with teams at Deel on hiring and paying people across "
            "countries. It'd be good to connect.")
    return SequenceDraft(
        email_subject=subject,
        email_body=body,
        call_opener=f"Hi {first}, it's [Your name] from Deel. {seen(s)} Can I ask how you're "
                    f"handling hiring outside {home} today?",
        voicemail=f"Hi {first}, it's [Your name] from Deel. I'm calling about how {c.name} "
                  f"hires and pays people outside {home}. I'll follow up by email so you have "
                  "my details. Again, [Your name] from Deel.",
        linkedin_note=note[:LINKEDIN_MAX],
        signal_ids=[str(s.id)],
    )
