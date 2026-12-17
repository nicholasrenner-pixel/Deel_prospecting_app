"""Activity against goals, and what converts, from the touch log. Pure functions, no I/O.

Rates are shares of worked accounts or people (at least one touch). A group with fewer than
MIN_N is shown but never compared: five is too few to say anything."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Literal

from deel_signal.core.cadence import CONNECTED, sdr_config
from deel_signal.core.facts import product
from deel_signal.core.models import Company, Contact, Outcome, Touch
from deel_signal.core.scoring import SIGNAL_LABELS

MIN_N = 5
RESPONDED: set[Outcome] = {"replied", "conversation", "meeting_booked"}
TALKED: set[Outcome] = {"conversation", "meeting_booked"}
Metric = Literal["meeting", "reply"]


@dataclass(frozen=True)
class Activity:
    dials_today: int
    conversations_today: int
    meetings_week: int
    dials: int
    connects: int
    meetings: int
    touches_to_meeting: float | None  # median touches to that person, the booking included

    @property
    def connect_rate(self) -> float | None:
        return self.connects / self.dials if self.dials else None

    @property
    def meetings_per_100_dials(self) -> float | None:
        return 100 * self.meetings / self.dials if self.dials else None


def activity(touches: list[Touch], today: date) -> Activity:
    # shortcut: days are UTC days, like task due dates; use the rep's zone if reps span zones.
    calls = [t for t in touches if t.channel == "call"]
    monday = today - timedelta(days=today.weekday())
    booked = [t for t in touches if t.outcome == "meeting_booked"]
    return Activity(
        dials_today=sum(t.at.date() == today for t in calls),
        conversations_today=sum(t.at.date() == today and t.outcome in TALKED for t in calls),
        meetings_week=sum(monday <= t.at.date() <= today for t in booked),
        dials=len(calls),
        connects=sum(t.outcome in CONNECTED for t in calls),
        meetings=len(booked),
        touches_to_meeting=median(t.step for t in booked) if booked else None,
    )


@dataclass(frozen=True)
class Group:
    label: str
    n: int
    meetings: int
    replies: int

    @property
    def thin(self) -> bool:
        return self.n < MIN_N

    def rate(self, metric: Metric) -> float:
        return (self.meetings if metric == "meeting" else self.replies) / self.n

    def hits(self, metric: Metric) -> int:
        return self.meetings if metric == "meeting" else self.replies


def _groups(members: Mapping[str, Iterable[object]], outcomes: Mapping[object, set[Outcome]]
            ) -> list[Group]:
    return sorted((Group(label, len(ms := set(keys)),
                         sum("meeting_booked" in outcomes[k] for k in ms),
                         sum(bool(outcomes[k] & RESPONDED) for k in ms))
                   for label, keys in members.items()), key=lambda g: (-g.n, g.label))


def _outcomes_by(touches: list[Touch], key: Callable[[Touch], object]
                 ) -> dict[object, set[Outcome]]:
    out: dict[object, set[Outcome]] = defaultdict(set)
    for t in touches:
        out[key(t)].add(t.outcome)
    return out


def by_signal(companies: list[Company], touches: list[Touch]) -> list[Group]:
    """Worked accounts per buying signal they had. An account with two signals counts in both."""
    outcomes = _outcomes_by(touches, lambda t: t.domain)
    members: dict[str, list[object]] = defaultdict(list)
    for c in companies:
        if c.domain in outcomes:
            for kind in {s.type for s in c.signals}:
                members[SIGNAL_LABELS[kind]].append(c.domain)
    return _groups(members, outcomes)


def by_route(companies: list[Company], touches: list[Touch]) -> list[Group]:
    outcomes = _outcomes_by(touches, lambda t: t.domain)
    members: dict[str, list[object]] = defaultdict(list)
    for c in companies:
        if c.domain in outcomes:
            label = product(c.primary_product).name if c.primary_product else "Not routed"
            members[label].append(c.domain)
    return _groups(members, outcomes)


def by_persona(contacts: list[Contact], touches: list[Touch]) -> list[Group]:
    outcomes = _outcomes_by([t for t in touches if t.contact_id], lambda t: t.contact_id)
    members: dict[str, list[object]] = defaultdict(list)
    for p in contacts:
        if p.id in outcomes:
            members[p.persona].append(p.id)
    return _groups(members, outcomes)


def by_step(touches: list[Touch]) -> list[Group]:
    """Each touch at a step, and what it got. Steps past the cadence are pooled."""
    steps = sdr_config().cadence
    def label(t: Touch) -> str:
        if t.step > len(steps):
            return f"Step {len(steps) + 1}+"
        return f"Step {t.step}, {steps[t.step - 1].channel}"
    members: dict[str, list[object]] = defaultdict(list)
    outcomes: dict[object, set[Outcome]] = {}
    for t in touches:
        members[label(t)].append(t.id)
        outcomes[t.id] = {t.outcome}
    return sorted(_groups(members, outcomes), key=lambda g: g.label)


UNIT = {"signal": "accounts", "route": "accounts", "persona": "people", "step": "touches"}


def sentence(groups: list[Group], metric: Metric, unit: str) -> str:
    """One sentence a rep can repeat, from the numbers. Never compares a group under MIN_N."""
    what = "booked a meeting" if metric == "meeting" else "replied or talked"
    solid = sorted((g for g in groups if not g.thin),
                   key=lambda g: (-g.rate(metric), -g.n, g.label))
    if not solid:
        return (f"No group has {MIN_N} worked {unit} yet, so there is nothing safe to compare. "
                "Keep logging.")
    top = solid[0]
    best = f"{top.label}: {top.rate(metric):.0%} {what} ({top.hits(metric)} of {top.n})"
    if len(solid) == 1:
        return f"Only one group has {MIN_N} or more worked {unit}. {best}."
    low = solid[-1]
    return (f"{best}, the best of {len(solid)} groups with {MIN_N} or more. Lowest is "
            f"{low.label} at {low.rate(metric):.0%} ({low.hits(metric)} of {low.n}).")
