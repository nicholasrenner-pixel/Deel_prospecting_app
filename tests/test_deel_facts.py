"""Every Deel claim comes from config/deel_facts.yaml, and every entry there has a source."""

import re
from datetime import date
from pathlib import Path
from typing import get_args

import yaml

from deel_signal.ai import briefs, llm
from deel_signal.ai.llm import SYSTEM, Claim, render
from deel_signal.core.facts import FACTS_PATH, DeelFacts, deel_facts

ROOT = Path(__file__).resolve().parents[1]


def test_every_fact_and_product_has_a_source_and_a_date() -> None:
    raw = yaml.safe_load(FACTS_PATH.read_text(encoding="utf-8"))
    entries = {**raw["facts"], **raw["products"]}
    assert entries
    for key, e in entries.items():
        assert str(e.get("source_url", "")).startswith("https://www.deel.com/"), \
            f"{key} has no deel.com source_url"
        assert isinstance(e.get("last_verified"), date), f"{key} has no last_verified date"
    for key, f in raw["facts"].items():
        assert f.get("quote"), f"{key} has no quote from its source"


def test_product_facts_point_at_real_facts() -> None:
    d = deel_facts()
    for key, p in d.products.items():
        assert set(p.facts) <= set(d.facts), f"{key} cites a fact that doesn't exist"


def test_brief_product_names_match_the_facts_file() -> None:
    assert set(get_args(briefs.DeelProduct)) == {p.name for p in deel_facts().products.values()}


def test_no_deel_figure_is_hardcoded_outside_the_facts_file() -> None:
    figure = re.compile(r"\b\d{2,3}\+\s*(?:countries|entities|currencies)", re.IGNORECASE)
    files = [*ROOT.joinpath("deel_signal").rglob("*.py"),
             *ROOT.joinpath("deel_signal").rglob("*.jinja")]
    hits = [f"{p.relative_to(ROOT)}: {m.group()}" for p in files
            for m in figure.finditer(p.read_text(encoding="utf-8"))]
    assert hits == []


def test_system_prompt_lists_usable_facts_and_hides_unverified_ones() -> None:
    d = deel_facts()
    prompt = render(SYSTEM, deel=d)
    assert all(p.name in prompt for p in d.products.values())
    assert all(f.claim in prompt for f in d.facts.values())
    unverified = d.model_copy(update={"facts": {
        **d.facts, "eor_countries": d.facts["eor_countries"].model_copy(
            update={"todo": "verify on deel.com"})}})
    assert isinstance(unverified, DeelFacts)
    assert d.facts["eor_countries"].claim not in render(SYSTEM, deel=unverified)


def test_a_draft_may_quote_a_deel_figure_but_not_invent_one() -> None:
    ctx = {"account": {"name": "Lumora"}, "signals": [{"signal_id": "s1"}]}
    sourced = Claim(text="Deel's EOR offers full legal employment in 130+ countries.",
                    signal_ids=["s1"])
    invented = Claim(text="Deel's EOR covers 175 countries.", signal_ids=["s1"])
    assert llm.grounding_problems(sourced, [sourced], ctx) == []
    assert "175" in " ".join(llm.grounding_problems(invented, [invented], ctx))
