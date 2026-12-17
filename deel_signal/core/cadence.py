"""The cadence (steps, due dates past weekends and holidays), call windows in the prospect's
time zone, and the outcomes a rep can log. Rules come from config/sdr.yaml."""

from __future__ import annotations

import importlib.resources
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from typing import Literal, NamedTuple
from zoneinfo import ZoneInfo

import holidays
from pydantic import BaseModel

from deel_signal.core.config import ROOT, read_yaml
from deel_signal.core.models import AccountState, Company, Contact, Outcome, TouchChannel

SDR_PATH = ROOT / "config" / "sdr.yaml"
Window = Literal["best", "business", "closed", "unknown"]
WINDOW_LABEL: dict[Window, str] = {"best": "Best time to call", "business": "Business hours",
                                   "closed": "Outside business hours",
                                   "unknown": "Time zone unknown"}
OUTCOME_LABEL: dict[Outcome, str] = {
    "no_answer": "No answer", "voicemail": "Left voicemail", "gatekeeper": "Gatekeeper",
    "conversation": "Conversation", "meeting_booked": "Meeting booked",
    "not_interested": "Not interested", "sent": "Sent", "replied": "Replied",
    "bounced": "Bounced",
}
CALL_OUTCOMES: list[Outcome] = ["no_answer", "voicemail", "gatekeeper", "conversation",
                                "meeting_booked", "not_interested"]
CONNECTED: set[Outcome] = {"conversation", "meeting_booked", "not_interested"}
ENDS_CADENCE: set[Outcome] = {"meeting_booked", "not_interested", "replied"}

# One zone per state: where most of its people are. Indiana, Kentucky, Tennessee and a few
# others span two zones; the state's largest city decides.
US_STATE_TZ = {
    **dict.fromkeys(["CT", "DC", "DE", "FL", "GA", "KY", "MA", "MD", "ME", "NC", "NH", "NJ",
                     "NY", "OH", "PA", "RI", "SC", "VA", "VT", "WV"], "America/New_York"),
    "MI": "America/Detroit", "IN": "America/Indiana/Indianapolis",
    **dict.fromkeys(["AL", "AR", "IA", "IL", "KS", "LA", "MN", "MO", "MS", "ND", "NE", "OK",
                     "SD", "TN", "TX", "WI"], "America/Chicago"),
    **dict.fromkeys(["CO", "MT", "NM", "UT", "WY"], "America/Denver"),
    "ID": "America/Boise", "AZ": "America/Phoenix",
    **dict.fromkeys(["CA", "NV", "OR", "WA"], "America/Los_Angeles"),
    "AK": "America/Anchorage", "HI": "Pacific/Honolulu", "PR": "America/Puerto_Rico",
}
# Countries with several zones, where zone.tab's first entry isn't where most people live.
COUNTRY_TZ = {"AU": "Australia/Sydney", "BR": "America/Sao_Paulo", "CA": "America/Toronto",
              "MX": "America/Mexico_City", "RU": "Europe/Moscow", "ID": "Asia/Jakarta",
              "KZ": "Asia/Almaty", "AR": "America/Argentina/Buenos_Aires", "CL": "America/Santiago",
              "CN": "Asia/Shanghai", "ES": "Europe/Madrid", "PT": "Europe/Lisbon",
              "DE": "Europe/Berlin", "UA": "Europe/Kyiv", "NZ": "Pacific/Auckland"}


class Step(BaseModel):
    day: int
    channel: TouchChannel


class Windows(BaseModel):
    best: list[tuple[time, time]]
    business: tuple[time, time]


class Goals(BaseModel):
    daily_dials: int
    daily_conversations: int
    weekly_meetings: int


class SdrConfig(BaseModel):
    cadence: list[Step]
    call_windows: Windows
    goals: Goals


@lru_cache
def sdr_config() -> SdrConfig:
    return SdrConfig.model_validate(read_yaml(SDR_PATH))


@lru_cache
def _first_zone() -> dict[str, str]:
    text = importlib.resources.files("tzdata.zoneinfo").joinpath("zone.tab").read_text()
    zones: dict[str, str] = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            cc, _, tz, *_ = line.split("\t")
            zones.setdefault(cc, tz)
    return zones


def contact_zone(p: Contact, c: Company) -> ZoneInfo | None:
    """The person's zone: their country, and for US people at a US company, the HQ state.
    None when it can't be told (a US person with no state)."""
    country = p.location_country or c.hq_country
    if not country:
        return None
    if country == "US":
        tz = US_STATE_TZ.get(c.hq_state or "") if c.hq_country == "US" else None
    else:
        tz = COUNTRY_TZ.get(country) or _first_zone().get(country)
    return ZoneInfo(tz) if tz else None


def window(local: datetime | None) -> Window:
    if local is None:
        return "unknown"
    cfg, t = sdr_config().call_windows, local.time()
    if local.weekday() >= 5:
        return "closed"
    if any(a <= t < b for a, b in cfg.best):
        return "best"
    return "business" if cfg.business[0] <= t < cfg.business[1] else "closed"


class QueueItem(NamedTuple):
    contact: Contact
    company: Company
    local: datetime | None  # the person's local time now
    window: Window


WINDOW_ORDER: dict[Window, int] = {"best": 0, "business": 1, "unknown": 2, "closed": 3}
WORKABLE = {"New", "Contacted", "Working"}


def call_queue(companies: list[Company], contacts: list[Contact],
               states: dict[str, AccountState], now: datetime) -> list[QueueItem]:
    """People to call: at accounts still being worked (not nurture, disqualified or booked) and
    not on the suppression list. Best window first, then account score, then contact score."""
    by_id = {c.id: c for c in companies}
    items = []
    for p in contacts:
        c = by_id.get(p.company_id)
        if c is None or p.do_not_contact or c.temperature in ("NURTURE", "DISQUALIFIED"):
            continue
        state = states.get(c.domain)
        if (state.status if state else "New") not in WORKABLE:
            continue
        zone = contact_zone(p, c)
        local = now.astimezone(zone) if zone else None
        items.append(QueueItem(p, c, local, window(local)))
    return sorted(items, key=lambda i: (WINDOW_ORDER[i.window], -i.company.total_score,
                                        -i.contact.contact_score, i.contact.full_name))


def is_business_day(d: date, country: str | None) -> bool:
    if d.weekday() >= 5:
        return False
    try:
        return d not in holidays.country_holidays(country or "US", years=d.year)
    except NotImplementedError:  # a country the holidays package doesn't know: weekends only
        return True


def next_business_day(d: date, country: str | None) -> date:
    while not is_business_day(d, country):
        d += timedelta(days=1)
    return d


def schedule(start: date, country: str | None) -> list[tuple[Step, date]]:
    """Steps 2 onward with their due dates, counted from the day step 1 was logged. A step
    pushed past a weekend never lands on the same day as the step before it."""
    out: list[tuple[Step, date]] = []
    prev = start
    for s in sdr_config().cadence[1:]:
        due = next_business_day(max(start + timedelta(days=s.day - 1), prev + timedelta(days=1)),
                                country)
        out.append((s, due))
        prev = due
    return out
