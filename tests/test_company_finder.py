"""Claude web-search company finder against the real SDK over a mock transport (no network)."""

import asyncio
import json
from pathlib import Path

import anthropic
import httpx2
import pytest

from deel_signal.ai.company_finder import ClaudeCompanySearch
from deel_signal.ai.llm import AiError
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.http import Http
from deel_signal.providers.base import IcpFilters
from deel_signal.providers.registry import company_search

USAGE = {"input_tokens": 1000, "output_tokens": 200, "cache_creation_input_tokens": 0,
         "cache_read_input_tokens": 0}


def message(stop: str, content: list[dict], **usage: object) -> dict:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "container": {"id": "container_1", "expires_at": "2026-12-17T00:00:00Z"},
            "usage": {**USAGE, **usage}}


PAUSED = message("pause_turn", [
    {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search",
     "input": {"query": "US fintech hiring in Europe"}}],
    server_tool_use={"web_search_requests": 3, "web_fetch_requests": 0},
    iterations=[{"type": "advisor_message", "model": "claude-opus-5-5", "input_tokens": 3000,
                 "output_tokens": 500, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0}])


def company(domain: str, hq: str = "US", evidence: str = "https://news.example.org/a") -> dict:
    return {"name": domain.split(".")[0].title(), "domain": domain, "hq_country": hq,
            "hq_state": "CA" if hq == "US" else "",
            "employee_estimate": 300, "industry": "Fintech", "reason": "Hiring in Poland.",
            "evidence_url": evidence}


SUBMITTED = message("tool_use", [{"type": "tool_use", "id": "toolu_1", "name": "submit_companies",
                                  "input": {"companies": [
    company("https://www.acmepay.com/careers"),
    company("acmepay.com"),                       # duplicate
    company("crunchbase.com"),                    # a directory, not a company
    company("www.linkedin.com"),
    company("lumorapay.example"),                 # fictional
    company("eurofirm.de", hq="DE"),              # outside the market
    company("bolt-ledger.io", evidence="https://www.linkedin.com/company/x"),
]}}])


def client_for(*responses: dict) -> tuple[anthropic.Anthropic, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []
    queue = list(responses)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=queue.pop(0))

    return anthropic.Anthropic(api_key="test-key", max_retries=0, http_client=httpx2.Client(
        transport=httpx2.MockTransport(handler))), seen


@pytest.fixture
def us_market(tmp_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONLY_HQ_COUNTRY", "US")
    get_settings.cache_clear()


def test_finds_validated_us_companies(us_market: None) -> None:
    client, seen = client_for(PAUSED, SUBMITTED)
    finder = ClaudeCompanySearch(client)
    hits = asyncio.run(finder.search_companies(IcpFilters(industries=["Fintech"], limit=5)))

    assert [h.domain for h in hits] == ["acmepay.com", "bolt-ledger.io"]
    assert hits[0].reason == "Hiring in Poland." and hits[0].hq_country == "US"
    assert hits[0].hq_state == "CA"
    assert hits[1].evidence_url is None  # LinkedIn is never kept, not even as evidence

    first, resumed = (json.loads(r.content) for r in seen)
    tools = {t["name"]: t for t in first["tools"]}
    assert tools["web_search"]["user_location"]["country"] == "US"
    assert "linkedin.com" in tools["web_search"]["blocked_domains"]
    assert tools["advisor"] == {"type": "advisor_20260301", "name": "advisor",
                                "model": "claude-opus-5-5", "max_uses": 1, "max_tokens": 2048}
    assert "advisor-tool-2026-03-01" in seen[0].headers["anthropic-beta"]
    assert tools["submit_companies"]["strict"] is True
    assert first["tool_choice"] == {"type": "auto"} and "container" not in first
    assert "United States" in first["messages"][0]["content"]
    # pause_turn: the paused turn goes back unchanged, in the same container
    assert resumed["container"] == "container_1"
    assert resumed["messages"][1]["content"][0]["type"] == "server_tool_use"

    executor = 2 * (1000 * 2 + 200 * 10) / 1e6
    advisor = (3000 * 4 + 500 * 20) / 1e6
    assert finder.spent == pytest.approx(executor + advisor + 3 * 0.01)
    [log] = [a for a in db.list_audit() if a.action == "ai_search"]
    assert "3 searches, 2 companies kept" in log.detail


def test_nudges_once_then_gives_up(us_market: None) -> None:
    chat = message("end_turn", [{"type": "text", "text": "Here are some companies..."}])
    client, seen = client_for(chat, chat)
    with pytest.raises(AiError, match="without returning a company list"):
        asyncio.run(ClaudeCompanySearch(client).search_companies(IcpFilters()))
    assert len(seen) == 2
    assert "submit_companies" in json.loads(seen[1].content)["messages"][-1]["content"]


def test_advisor_off_and_refusal(us_market: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_ADVISOR_MODEL", "")
    get_settings.cache_clear()
    client, seen = client_for(message("refusal", []))
    with pytest.raises(AiError, match="declined"):
        asyncio.run(ClaudeCompanySearch(client).search_companies(IcpFilters()))
    body = json.loads(seen[0].content)
    assert "advisor" not in {t["name"] for t in body["tools"]}
    assert "Advisor:" not in body["messages"][0]["content"]


def test_registry_prefers_claude_with_a_key(tmp_db: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    http = Http("DeelSignalBot/test", 0)
    assert company_search(http).name == "mock_apollo"  # demo mode, no key
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    get_settings.cache_clear()
    assert company_search(http).name == "claude_web_search"
