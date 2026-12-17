"""Claude calls for the AI layer: versioned Jinja prompts in, Pydantic-checked JSON out.

Grounding: every claim cites signal_ids from its input and every number must appear in the
input. An answer that fails the schema or either check is retried once, with the problems
listed. Answers are cached by a hash of the full request, so re-runs are free. Without an API
key, or when Claude fails, a task returns its template draft: built from the same signals and
held to the same checks.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, TypeVar

import jinja2
import structlog
from pydantic import BaseModel, Field, ValidationError

from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.facts import deel_facts, facts_text, product
from deel_signal.core.models import Company, utcnow
from deel_signal.core.scoring import RED_FLAG_LABELS, SIGNAL_LABELS, country_name

if TYPE_CHECKING:  # the SDK takes ~10 s to import cold, so pages load it only to call Claude
    import anthropic

log = structlog.get_logger()
T = TypeVar("T", bound=BaseModel)

SYSTEM = "system.v2.jinja"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 8000  # thinking counts toward it, so leave room past the ~1k-token answer
# $ per million tokens: input, output, cache read. Cache writes bill 1.25x input.
# shortcut: list prices as of 2026-11; update them when the pricing page changes.
PRICES = {
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}

_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(Path(__file__).parent / "prompts"),
    undefined=jinja2.StrictUndefined, trim_blocks=True, lstrip_blocks=True, autoescape=False,
)
# Plain JSON: Jinja's own tojson escapes quotes as ', which reads badly and adds digits.
_env.filters["json"] = lambda v: json.dumps(v, indent=2, ensure_ascii=False)


def render(template: str, **ctx: Any) -> str:
    return _env.get_template(template).render(**ctx).strip()


class AiError(Exception):
    """Claude could not produce a usable answer; the message is shown to the rep."""


class Claim(BaseModel):
    text: str = Field(description="One plain sentence, using only facts from the cited signals")
    signal_ids: list[str] = Field(description="signal_id of every input signal the claim uses")


class AiRun(BaseModel):
    """One answer and what it cost. model is 'template' for a template draft."""

    kind: str
    subject: str
    prompt: str
    model: str
    output: dict[str, Any]
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=utcnow)
    request_id: str | None = None


@dataclass
class Draft(Generic[T]):
    output: T
    run: AiRun
    cached: bool = False
    note: str | None = None  # why a template draft is shown although a key is set

    @property
    def by_claude(self) -> bool:
        return self.run.model != "template"


@dataclass
class Task(Generic[T]):
    kind: str  # brief | talk_tracks | sequence
    subject: str  # company domain, or contact id
    template: str  # versioned prompt file, e.g. brief.v2.jinja
    context: dict[str, Any]
    schema: type[T]
    check: Callable[[T], list[str]]
    template_draft: Callable[[], T]

    def prompts(self) -> tuple[str, str]:
        return render(SYSTEM, deel=deel_facts()), render(self.template, **self.context)

    def key(self) -> str:
        s = get_settings()
        raw = json.dumps([s.anthropic_model, s.anthropic_effort, self.template, *self.prompts(),
                          self.schema.model_json_schema()], sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()


# --- Grounding ---------------------------------------------------------------------------------

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
DURATION = re.compile(r"\s*-?\s*(?:min|minute|sec|second)", re.IGNORECASE)  # "15-minute call"


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(UUID.sub("", text))}


def _prose(value: Any) -> list[str]:
    """Every string in a dumped model except signal_ids, whose UUIDs are full of digits."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for k, v in value.items() if k != "signal_ids" for t in _prose(v)]
    if isinstance(value, list):
        return [t for v in value for t in _prose(v)]
    return []


def invented_numbers(text: str, source: str) -> list[str]:
    """Numbers in text found nowhere in source. Counts up to 10 and call lengths are fine."""
    allowed = _numbers(source) | {str(i) for i in range(11)}
    return [m.group() for m in NUMBER.finditer(text)
            if m.group().replace(",", "") not in allowed and not DURATION.match(text, m.end())]


def grounding_problems(out: BaseModel, claims: list[Claim], ctx: dict[str, Any]) -> list[str]:
    ids = {s["signal_id"] for s in ctx["signals"]}
    problems = []
    for c in claims:
        if not c.signal_ids:
            problems.append(f'"{c.text[:80]}" cites no signal_id.')
        if bad := [i for i in c.signal_ids if i not in ids]:
            problems.append(f'"{c.text[:80]}" cites {", ".join(bad)}, which is not in <signals>.')
    source = json.dumps(ctx, ensure_ascii=False) + facts_text()  # Deel's sourced figures
    for text in _prose(out.model_dump(mode="json")):
        if bad := invented_numbers(text, source):
            problems.append(f'"{text[:80]}" uses {", ".join(bad)}, which is not in the input.')
    return problems


def account_context(c: Company, signal_limit: int = 10) -> dict[str, Any]:
    """What the model may use about an account. Nothing in it depends on today's date, so the
    cache key, and the cost, stay the same until the account's data changes."""
    entity = set(c.office_countries) | ({c.hq_country} if c.hq_country else set())
    roles = sorted(c.open_roles_by_country.items(), key=lambda kv: -kv[1])
    signals = sorted(c.signals, key=lambda s: s.detected_at, reverse=True)[:signal_limit]
    return {
        "account": {
            "name": c.name,
            "website": str(c.website),
            "industry": c.industry,
            "employees": c.employee_count,
            "hq_country": country_name(c.hq_country) if c.hq_country else None,
            "office_countries": [country_name(k) for k in c.office_countries],
            "funding_stage": c.funding_stage,
            "last_funding_date": c.last_funding_date.isoformat() if c.last_funding_date else None,
            "open_roles_by_country": {country_name(k): n for k, n in roles},
            "total_open_roles": sum(c.open_roles_by_country.values()),
            "hiring_countries_without_entity": [country_name(k) for k, _ in roles
                                                if k not in entity],
            "hr_stack": c.detected_hr_stack,
            "competitor_in_use": c.competitor_in_use,
            **({"red_flags": [RED_FLAG_LABELS[f] for f in c.red_flags]} if c.red_flags else {}),
            **({"lead_product": product(c.primary_product).name,
                "expand_products": [product(k).name for k in c.secondary_products]}
               if c.primary_product else {}),
        },
        "signals": [{
            "signal_id": str(s.id),
            "type": SIGNAL_LABELS[s.type],
            "what_we_saw": s.description,
            "detected": s.detected_at.date().isoformat(),
            "countries": [country_name(k) for k in s.countries],
            "source_url": str(s.evidence_url),
        } for s in signals],
    }


# --- Calls -------------------------------------------------------------------------------------


def has_key() -> bool:
    key = get_settings().anthropic_api_key
    return bool(key and key.get_secret_value().strip())


def make_client() -> anthropic.Anthropic:
    import anthropic

    key = get_settings().anthropic_api_key
    return anthropic.Anthropic(api_key=key.get_secret_value().strip() if key else None,
                               timeout=120.0)


def cost(model: str, t: dict[str, int]) -> float:
    """$ for token counts keyed input / cache_write / cache_read / output."""
    p_in, p_out, p_read = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    return (t["input"] * p_in + t["cache_write"] * p_in * 1.25 + t["cache_read"] * p_read
            + t["output"] * p_out) / 1e6


def draft(task: Task[T], *, write: bool = False) -> Draft[T] | None:
    """The cached Claude answer, a new one if `write`, the template draft without a key, or
    None when a key is set but nothing has been written yet (the page offers a button)."""
    key = task.key()
    if not write and (data := db.get_ai_output(key)):
        run = AiRun.model_validate(data)
        return Draft(task.schema.model_validate(run.output), run, cached=True)
    if not has_key():
        return template(task)
    if not write:
        return None
    try:
        return _write(task, key, make_client())
    except AiError as e:
        log.warning("ai_failed", kind=task.kind, subject=task.subject, error=str(e))
        return template(task, note=str(e))


def template(task: Task[T], note: str | None = None) -> Draft[T]:
    out = task.template_draft()
    if problems := task.check(out):  # a template bug, caught by tests; never crash the page
        log.error("template_draft_ungrounded", kind=task.kind, problems=problems)
    run = AiRun(kind=task.kind, subject=task.subject, prompt=task.template, model="template",
                output=out.model_dump(mode="json"))
    return Draft(out, run, note=note)


def _api_error(e: anthropic.APIError, model: str) -> str:
    import anthropic

    if isinstance(e, anthropic.AuthenticationError):
        return "Anthropic rejected the API key. Check ANTHROPIC_API_KEY in .env."
    if isinstance(e, anthropic.PermissionDeniedError):
        return f"The API key can't use {model}."
    if isinstance(e, anthropic.NotFoundError):
        return f"Model {model} wasn't found. Check ANTHROPIC_MODEL in .env."
    if isinstance(e, anthropic.RateLimitError):
        return "Anthropic's rate limit was reached, even after retries. Try again in a minute."
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach the Anthropic API. Check the internet connection."
    if isinstance(e, anthropic.APIStatusError):
        return f"The Anthropic API returned HTTP {e.status_code}: {e.message}"
    return f"The Anthropic API call failed: {e}"


def _write(task: Task[T], key: str, client: anthropic.Anthropic) -> Draft[T]:
    import anthropic

    s = get_settings()
    system, user = task.prompts()
    schema = anthropic.transform_schema(task.schema)
    tokens = {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}
    model = s.anthropic_model
    problems: list[str] = []
    for _ in range(2):  # the first answer, then one retry that lists what was wrong with it
        prompt = f"{user}\n\n{render('retry.v1.jinja', problems=problems)}" if problems else user
        try:
            r = client.beta.messages.create(
                model=s.anthropic_model,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": s.anthropic_effort,
                               "format": {"type": "json_schema", "schema": schema}},
                betas=[FALLBACK_BETA],
                fallbacks="default",  # a policy decline is retried server-side on another model
            )
        except anthropic.APIError as e:
            raise AiError(_api_error(e, s.anthropic_model)) from e
        model = r.model
        tokens["input"] += r.usage.input_tokens
        tokens["cache_write"] += r.usage.cache_creation_input_tokens or 0
        tokens["cache_read"] += r.usage.cache_read_input_tokens or 0
        tokens["output"] += r.usage.output_tokens
        spent = cost(model, tokens)
        if r.stop_reason == "refusal":
            category = r.stop_details.category if r.stop_details else None
            db.audit("ai_refused", "anthropic", f"{task.kind} for {task.subject}: {category}",
                     request_id=r._request_id)
            raise AiError(f"Claude declined to write this ({category or 'no reason given'}).")
        text = next((b.text for b in r.content if b.type == "text"), "")
        try:
            out = task.schema.model_validate_json(text)
        except ValidationError as e:
            problems = [f"{'.'.join(map(str, err['loc'])) or 'answer'}: {err['msg']}"
                        for err in e.errors()[:5]]
            if r.stop_reason == "max_tokens":
                problems = ["The answer was cut off. Keep it shorter."]
            continue
        if problems := task.check(out):
            continue
        run = AiRun(kind=task.kind, subject=task.subject, prompt=task.template, model=model,
                    output=out.model_dump(mode="json"), input_tokens=tokens["input"]
                    + tokens["cache_write"] + tokens["cache_read"],
                    output_tokens=tokens["output"], cache_read_tokens=tokens["cache_read"],
                    cost_usd=round(spent, 6), request_id=r._request_id)
        db.save_ai_output(key, task.kind, task.subject, run.model_dump(mode="json"))
        db.audit("ai_draft", "anthropic", f"{task.kind} for {task.subject}: {model}, "
                 f"{run.input_tokens} in / {run.output_tokens} out tokens, ${spent:.4f}",
                 request_id=r._request_id)
        return Draft(out, run)
    db.audit("ai_failed", "anthropic", f"{task.kind} for {task.subject}: failed checks twice, "
             f"${cost(model, tokens):.4f} spent")
    raise AiError("Claude's answer failed the grounding check twice: " + " ".join(problems[:3]))
