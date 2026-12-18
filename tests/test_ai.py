"""AI layer: grounding checks, retry, cache and cost, the wire format, and the pages."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from streamlit.testing.v1 import AppTest

from deel_signal.ai import briefs, llm, sequences, talk_tracks
from deel_signal.ai.lookalikes import lookalikes
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.models import Company, utcnow
from deel_signal.core.scoring import active_config

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")
SNAPSHOT = Path(__file__).parent / "snapshots" / "ai_schemas.json"


def lumora() -> Company:
    c = db.get_company_by_domain("lumorapay.example")
    assert c
    return c


def good_brief(c: Company) -> dict[str, Any]:
    sid = str(c.signals[0].id)
    return {"why_now": [{"text": f"{c.signals[0].description}.", "signal_ids": [sid]}],
            "product": "EOR",
            "product_reason": {"text": "EOR fits where they have no entity.", "signal_ids": [sid]},
            "pain_point": {"text": "Offers wait on entities.", "signal_ids": [sid]},
            "not_confirmed": []}


class FakeClient:
    """Stands in for anthropic.Anthropic: replays canned answers and records each request."""

    def __init__(self, *answers: tuple[str, Any]) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw: Any) -> SimpleNamespace:
        self.calls.append(kw)
        stop, body = self.answers.pop(0)
        return SimpleNamespace(
            model=kw["model"], stop_reason=stop,
            stop_details=SimpleNamespace(category="general_harms") if stop == "refusal" else None,
            content=[] if stop == "refusal" else [SimpleNamespace(type="text",
                                                                  text=json.dumps(body))],
            usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                                  cache_creation_input_tokens=0, cache_read_input_tokens=0),
            _request_id="req_test")


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Sets a fake key and returns a function that installs a FakeClient with given answers."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    get_settings.cache_clear()

    def install(*answers: tuple[str, Any]) -> FakeClient:
        fake = FakeClient(*answers)
        monkeypatch.setattr(llm, "make_client", lambda: fake)
        return fake
    return install


def test_ai_output_schemas_match_snapshot() -> None:
    """What we send as output_config.format. Rerun with UPDATE_SNAPSHOTS=1 after a change."""
    now = {m.__name__: anthropic.transform_schema(m)
           for m in (briefs.Brief, talk_tracks.TalkTracks, sequences.SequenceDraft)}
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(now, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert now == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_invented_numbers() -> None:
    source = "Raised a $48M Series B; 20 open roles across 6 countries on 2026-10-29"
    assert llm.invented_numbers("They raised $48M and have 20 roles in 6 countries.", source) == []
    assert llm.invented_numbers("Worth a 15-minute call? 3 quick questions.", source) == []
    assert llm.invented_numbers("They have 37 open roles and grew 140%.", source) == ["37", "140"]


def test_grounding_rejects_unknown_ids_and_numbers(seeded_db: Path) -> None:
    c = lumora()
    t = briefs.task(c)
    bad = briefs.Brief.model_validate(good_brief(c))
    bad.why_now[0] = llm.Claim(text="They plan 37 new hires.", signal_ids=["not-a-signal"])
    problems = t.check(bad)
    assert any("not-a-signal" in p for p in problems)
    assert any("37" in p for p in problems)
    assert t.check(briefs.Brief.model_validate(good_brief(c))) == []


def test_template_drafts_are_grounded_for_every_account(seeded_db: Path) -> None:
    checked = 0
    for c in db.list_companies():
        if not c.signals:
            continue
        people = db.list_contacts(c.id)
        for t in [briefs.task(c), talk_tracks.task(c, people),
                  *(sequences.task(c, p) for p in people)]:
            assert t.check(t.template_draft()) == [], (c.domain, t.kind)
            checked += 1
    assert checked > 50


def test_no_key_gives_template_without_a_call(seeded_db: Path) -> None:
    d = llm.draft(briefs.task(lumora()))
    assert d and not d.by_claude and d.note is None and d.run.cost_usd == 0


def test_retry_with_problems_then_cache(seeded_db: Path, claude: Any) -> None:
    c = lumora()
    t = briefs.task(c)
    bad = good_brief(c) | {"why_now": [{"text": "Hiring.", "signal_ids": ["made-up"]}]}
    fake = claude(("end_turn", bad), ("end_turn", good_brief(c)))
    assert llm.draft(t) is None  # key set, nothing written yet: the page shows a button

    d = llm.draft(t, write=True)
    assert d and d.by_claude and not d.cached
    assert len(fake.calls) == 2 and "made-up" in fake.calls[1]["messages"][0]["content"]
    first = fake.calls[0]
    assert first["model"] == "claude-sonnet-5-5" and first["fallbacks"] == "default"
    assert first["betas"] == ["server-side-fallback-2026-07-01"]
    assert first["output_config"]["effort"] == "low" and "temperature" not in first
    assert "work_email" not in json.dumps(first)  # no contact data in a brief request
    assert d.run.input_tokens == 200 and d.run.output_tokens == 100
    assert d.run.cost_usd == pytest.approx((200 * 2 + 100 * 10) / 1e6)
    assert any(a.action == "ai_draft" and a.request_id == "req_test" for a in db.list_audit())

    again = llm.draft(t)
    assert again and again.cached and len(fake.calls) == 2  # served from cache, no new call


def test_refusal_and_repeat_failures_fall_back_to_template(seeded_db: Path, claude: Any) -> None:
    t = briefs.task(lumora())
    claude(("refusal", None))
    d = llm.draft(t, write=True)
    assert d and not d.by_claude and d.note and "declined" in d.note

    bad = {"why_now": []}  # fails the schema both times
    claude(("end_turn", bad), ("end_turn", bad))
    d = llm.draft(t, write=True)
    assert d and not d.by_claude and d.note and "twice" in d.note
    assert db.get_ai_output(t.key()) is None


def test_real_sdk_request_shape(seeded_db: Path) -> None:
    """The actual SDK against a mock transport: headers, body and parsing, no network."""
    c = lumora()
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": json.dumps(good_brief(c))}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 300,
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": 900}})

    client = anthropic.Anthropic(api_key="test-key", max_retries=0,
                                 http_client=httpx2.Client(transport=httpx2.MockTransport(handler)))
    d = llm._write(briefs.task(c), "k1", client)
    body = json.loads(seen[0].content)
    assert "server-side-fallback-2026-07-01" in seen[0].headers["anthropic-beta"]
    assert body["fallbacks"] == "default" and body["model"] == "claude-sonnet-5-5"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "temperature" not in body and "thinking" not in body
    assert d.output.product == "EOR" and d.run.cache_read_tokens == 900
    assert d.run.cost_usd == pytest.approx((1200 * 2 + 900 * 0.10 + 300 * 10) / 1e6)


def test_sequence_template_and_opt_out(seeded_db: Path) -> None:
    c = lumora()
    for p in db.list_contacts(c.id):
        seq = sequences.to_sequence(sequences.task(c, p).template_draft(), p, "template")
        assert len(seq.linkedin_note) <= 300 and seq.signal_ids
        assert seq.email_body.endswith(sequences.opt_out(p))
        if p.region_rule in ("GDPR", "UK_GDPR"):
            assert "found your work email through" in seq.email_body
        assert "@" not in seq.email_body  # never paste their address into the draft


def test_lookalikes_exclude_top_and_explain(seeded_db: Path) -> None:
    ranked = db.list_companies()
    like = lookalikes(ranked, active_config(), utcnow())
    top = {c.domain for c in ranked[:5]}
    assert like and all(x.company.domain not in top and x.like.domain in top for x in like)
    assert all(0 < x.similarity <= 1 and x.shared for x in like)


def test_account_page_shows_template_brief_and_tracks(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = "lumorapay.example"
    at.run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "(https://lumorapay.example/" in text  # claims link to their evidence
    assert any("Template brief" in c.value for c in at.caption)
    c = lumora()
    personas = talk_tracks.personas_for(db.list_contacts(c.id))
    labels = [t.label for t in at.tabs]
    assert labels[labels.index(personas[0]):][:len(personas)] == personas
    assert not [b for b in at.button if b.label == "Write with Claude"]  # no key, no button


def test_account_page_writes_with_claude(seeded_db: Path, claude: Any) -> None:
    c = lumora()
    fake = claude(("end_turn", good_brief(c)))
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = "lumorapay.example"
    at.run()
    assert any("Not written yet" in x.value for x in at.caption)
    at.button(key="write_brief").click().run()
    assert not at.exception and len(fake.calls) == 1
    assert any("Written by claude-sonnet-5-5" in x.value for x in at.caption)


def test_sequences_page_edit_and_save(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/sequences.py")
    at.query_params["company"] = "lumorapay.example"
    at.run()
    assert not at.exception
    assert "Subject:" in at.code[0].value and "[Your name]" in at.code[0].value
    at.toggle[0].set_value(True).run()
    body = next(t for t in at.text_area if t.label == "Body")
    body.set_value("Hi there, my own words.\n\n[Your name]").run()
    next(b for b in at.button if b.label == "Save edits").click().run()
    assert not at.exception
    p = at.selectbox[1].value
    saved = db.get_sequence(p.id)
    assert saved and saved.edited and saved.email_body.startswith("Hi there, my own words.")
    assert "Hi there, my own words." in at.code[0].value  # the saved version is shown


def test_home_lists_lookalikes(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("look like your top 5" in h.value for h in at.subheader)
    assert len(at.dataframe[-1].value) == 5
