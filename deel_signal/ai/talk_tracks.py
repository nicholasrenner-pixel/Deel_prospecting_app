"""Persona talk tracks: the pain, a hook, discovery questions and objections with responses."""

from __future__ import annotations

from typing import Any, get_args

from pydantic import BaseModel, Field

from deel_signal.ai.briefs import seen, strongest
from deel_signal.ai.llm import Claim, Task, account_context, grounding_problems
from deel_signal.core.facts import product
from deel_signal.core.models import Company, Contact, Persona, SignalType


class Objection(BaseModel):
    objection: str = Field(description="What the buyer says, in their words")
    response: str = Field(description="A short, honest reply that ends with a question")


class TalkTrack(BaseModel):
    persona: Persona
    pain: Claim = Field(description="The main pain this account's signals suggest for the role")
    hook: Claim = Field(description="An opening line that ties one signal to that pain")
    discovery_questions: list[str] = Field(min_length=2, max_length=2)
    objections: list[Objection] = Field(min_length=2, max_length=3)


class TalkTracks(BaseModel):
    tracks: list[TalkTrack]


DEFAULT_PERSONAS: list[Persona] = ["CHRO/VP People", "People Ops", "CFO/Finance"]


def personas_for(contacts: list[Contact]) -> list[Persona]:
    """The personas among the account's contacts, or the core buyers when there are none."""
    present = {p.persona for p in contacts}
    return [p for p in get_args(Persona) if p in present] or DEFAULT_PERSONAS


def check(out: TalkTracks, personas: list[Persona], ctx: dict[str, Any]) -> list[str]:
    problems = grounding_problems(out, [c for t in out.tracks for c in (t.pain, t.hook)], ctx)
    if sorted(t.persona for t in out.tracks) != sorted(personas):
        problems.append(f"Write exactly one track for each persona: {'; '.join(personas)}.")
    return problems


def task(c: Company, contacts: list[Contact]) -> Task[TalkTracks]:
    personas = personas_for(contacts)
    ctx = {**account_context(c), "personas": personas}
    return Task("talk_tracks", c.domain, "talk_tracks.v1.jinja", ctx, TalkTracks,
                check=lambda out: check(out, personas, ctx),
                template_draft=lambda: template_tracks(c, personas))


# --- Template draft (no API key) -----------------------------------------------------------------

# Per persona: the signals that matter most to them, their pain, and two discovery questions.
PLAYBOOK: dict[Persona, tuple[list[SignalType], str, list[str]]] = {
    "CHRO/VP People": (
        ["hr_leader_hired", "new_country", "intl_hiring", "remote_policy"],
        "Hiring across countries without entities makes every offer a legal, benefits and "
        "people-experience question.",
        ["How do you hire today in countries where you don't have an entity?",
         "What does a new hire abroad experience between offer and first payslip?"]),
    "People Ops": (
        ["new_country", "intl_hiring", "contractor_heavy", "headcount_growth"],
        "Each new country adds local contracts, payroll and benefits to run by hand.",
        ["Who runs onboarding and payroll for people outside your HQ country?",
         "Which part of onboarding someone abroad takes your team the longest?"]),
    "Talent/Recruiting": (
        ["intl_hiring", "new_country", "remote_policy", "headcount_growth"],
        "Offers stall while someone works out how to employ the candidate legally.",
        ["Have you lost a candidate abroad because you couldn't employ them quickly?",
         "How do you decide which countries you can hire in?"]),
    "CFO/Finance": (
        ["funding", "contractor_heavy", "new_country", "compliance_event"],
        "Every country means another payroll vendor, invoice and compliance exposure to track.",
        ["How do you see total employment cost across countries today?",
         "How do you check that contractors are classified correctly?"]),
    "Founder/CEO": (
        ["funding", "intl_hiring", "new_country"],
        "Growing into new countries pulls leadership time into entities, payroll and compliance.",
        ["Which countries are next on the hiring plan?",
         "Who owns international hiring today, and how much of your time does it take?"]),
    "IT": (
        ["headcount_growth", "intl_hiring", "remote_policy"],
        "Getting laptops and accounts to new hires in other countries is slow and manual.",
        ["How do new hires abroad get their laptop and accounts today?",
         "What happens to devices and access when someone leaves?"]),
}


def objections(c: Company) -> list[tuple[str, str]]:
    out = []
    if c.competitor_in_use:
        out.append((f"We already use {c.competitor_in_use}.",
                    f"Makes sense. Teams usually look at Deel when they want "
                    f"{product('eor').name}, contractors, payroll and HR on one platform. What "
                    "works well for you today, and what still takes the most work?"))
    if any(s.type == "new_country" for s in c.signals):
        out.append(("We're setting up our own entity there.",
                    f"That makes sense for your biggest markets. Until the entity is live, "
                    f"{product('eor').pitch}, so the people you've already chosen can start. "
                    "When do you expect it to be ready?"))
    out.append(("We just use contractors for now.",
                "That works early on. As contractors become core team members, "
                "misclassification risk grows. How do you decide when someone should move "
                "to an employment contract?"))
    out.append(("Now isn't a good time.",
                "Understood. Would it help if I sent a short summary of what we'd look at "
                "together, so you can decide whether it's worth a call later?"))
    return out[:3]


def template_tracks(c: Company, personas: list[Persona]) -> TalkTracks:
    tracks = []
    for persona in personas:
        prefer, pain, questions = PLAYBOOK[persona]
        top = (strongest(c, prefer) or strongest(c, list(get_args(SignalType))))[0]
        sid = [str(top.id)]
        tracks.append(TalkTrack(
            persona=persona,
            pain=Claim(text=pain, signal_ids=sid),
            hook=Claim(text=f"{seen(top)} How are you handling that today?", signal_ids=sid),
            discovery_questions=questions,
            objections=[Objection(objection=o, response=r) for o, r in objections(c)],
        ))
    return TalkTracks(tracks=tracks)
