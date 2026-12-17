"""Deel's own claims, from config/deel_facts.yaml. The one place the app gets them from."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, HttpUrl

from deel_signal.core.config import ROOT, read_yaml

FACTS_PATH = ROOT / "config" / "deel_facts.yaml"
ProductKey = Literal["eor", "contractors", "contractor_of_record", "payroll", "hr", "mobility",
                     "it"]


class Fact(BaseModel):
    claim: str
    quote: str
    source_url: HttpUrl
    last_verified: date
    todo: str | None = None  # set while unverified; keeps the fact out of prompts and templates


class Product(BaseModel):
    name: str
    description: str
    pitch: str
    facts: list[str]
    source_url: HttpUrl
    last_verified: date
    todo: str | None = None


class DeelFacts(BaseModel):
    facts: dict[str, Fact]
    products: dict[ProductKey, Product]

    def usable_facts(self) -> dict[str, Fact]:
        return {k: f for k, f in self.facts.items() if f.todo is None}

    def product_facts(self, key: ProductKey) -> list[Fact]:
        usable = self.usable_facts()
        return [usable[k] for k in self.products[key].facts if k in usable]


@lru_cache
def deel_facts() -> DeelFacts:
    return DeelFacts.model_validate(read_yaml(FACTS_PATH))


def product(key: ProductKey) -> Product:
    return deel_facts().products[key]


def facts_text() -> str:
    """Every usable claim as plain text: the numbers a draft may quote come from here."""
    return "\n".join(f.claim for f in deel_facts().usable_facts().values())
