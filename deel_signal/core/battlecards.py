"""Competitor battlecards from config/battlecards.yaml. Deel's side comes only from deel_facts."""

from __future__ import annotations

from datetime import date
from functools import lru_cache

from pydantic import BaseModel, HttpUrl, model_validator

from deel_signal.core.config import ROOT, read_yaml
from deel_signal.core.facts import Fact, Product, ProductKey, deel_facts

CARDS_PATH = ROOT / "config" / "battlecards.yaml"


class Claim(BaseModel):
    quote: str
    source_url: HttpUrl
    last_verified: date
    note: str = ""


class Objection(BaseModel):
    they_say: str
    you_say: str


class Battlecard(BaseModel):
    name: str
    aliases: list[str]
    category: str
    claim: Claim | None = None
    todo: str | None = None  # set when their claim couldn't be checked; no claim is shown
    source_url: HttpUrl | None = None  # their site, for a card with no checked claim
    deel_facts: list[str]
    deel_products: list[ProductKey]
    questions: list[str]
    objection: Objection

    @model_validator(mode="after")
    def _claim_or_todo(self) -> Battlecard:
        if self.claim is not None and self.todo is not None:
            raise ValueError("a card has a checked claim or a todo, not both")
        return self

    def facts(self) -> list[Fact]:
        usable = deel_facts().usable_facts()
        return [usable[k] for k in self.deel_facts if k in usable]

    def products(self) -> list[Product]:
        return [deel_facts().products[k] for k in self.deel_products]


class Battlecards(BaseModel):
    cards: dict[str, Battlecard]


@lru_cache
def battlecards() -> dict[str, Battlecard]:
    return Battlecards.model_validate(read_yaml(CARDS_PATH)).cards


def card_for(vendor: str | None) -> Battlecard | None:
    """The card for a competitor name as detected or typed, e.g. 'Oyster HR' -> Oyster."""
    v = (vendor or "").strip().lower()
    if not v:
        return None
    for card in battlecards().values():
        if v in card.aliases or any(a in v.split() or v.startswith(a) for a in card.aliases):
            return card
    return None
