from __future__ import annotations

import json

import pytest

from filings_agent.agent import Agent
from filings_agent.brief import (
    SECTION_ORDER,
    ExtractiveBriefWriter,
    ground_check,
    parse_sections,
    write_narrative,
)
from filings_agent.llm import LLMError, OllamaClient, OpenAICompatibleClient, make_client
from filings_agent.models import FactSheet
from filings_agent.sources.samples import SampleSource


@pytest.fixture(scope="module")
def fact_sheet(source: SampleSource) -> FactSheet:
    result = Agent(source).run("AAPL")
    assert result.state.fact_sheet is not None
    return result.state.fact_sheet


class FakeClient:
    name = "fake:test"

    def __init__(self, reply: str | Exception) -> None:
        self.reply, self.calls = reply, []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def grounded_reply(fs: FactSheet) -> str:
    rev = next(m for m in fs.metrics if m["key"] == "revenue")
    return "\n".join(
        f"## {s}\n{'Revenue was ' + rev['current'] + ' (' + rev['yoy'] + ').' if s == 'Bottom line' else 'See the snapshot.'}"
        for s in SECTION_ORDER
    )


def test_mock_writer_is_deterministic_and_labelled(fact_sheet: FactSheet) -> None:
    a, b = ExtractiveBriefWriter().write(fact_sheet), ExtractiveBriefWriter().write(fact_sheet)
    assert a.sections == b.sections
    assert "MOCK" in a.writer and set(a.sections) == set(SECTION_ORDER)


def test_ground_check_accepts_only_numbers_from_the_fact_sheet(fact_sheet: FactSheet) -> None:
    assert ground_check("Revenue was $109.4B, up +16.4%.", fact_sheet) == []
    assert ground_check("Revenue was $119.9B.", fact_sheet) == ["119.9"]
    assert ground_check("Three risks: 1. a 2. b", fact_sheet) == []  # small integers are list numbers


def test_llm_output_that_passes_the_grounding_check_is_used(fact_sheet: FactSheet) -> None:
    client = FakeClient(grounded_reply(fact_sheet))
    n = write_narrative(fact_sheet, client)
    assert n.grounding_ok and n.fallback_reason is None and "fake:test" in n.writer
    system, user = client.calls[0]
    assert "ONLY the facts" in system and json.loads(user)["ticker"] == "AAPL"


def test_ungrounded_numbers_trigger_fallback_to_mock(fact_sheet: FactSheet) -> None:
    bad = grounded_reply(fact_sheet).replace("See the snapshot.", "Margins hit 61.3% last year.", 1)
    n = write_narrative(fact_sheet, FakeClient(bad))
    assert not n.grounding_ok and "61.3" in n.ungrounded and "MOCK" in n.writer
    assert "not in the fact sheet" in (n.fallback_reason or "")


def test_missing_sections_and_api_errors_fall_back(fact_sheet: FactSheet) -> None:
    n1 = write_narrative(fact_sheet, FakeClient("## Bottom line\nOnly one section."))
    assert "lacked sections" in (n1.fallback_reason or "") and "MOCK" in n1.writer
    n2 = write_narrative(fact_sheet, FakeClient(LLMError("HTTP 500")))
    assert "LLM call failed" in (n2.fallback_reason or "") and "MOCK" in n2.writer


def test_parse_sections_is_case_insensitive() -> None:
    parsed = parse_sections("## bottom LINE\nA\n### What moved\nB\n## Unknown\nC")
    assert parsed == {"Bottom line": "A", "What moved": "B"}


def test_make_client_is_off_unless_configured() -> None:
    assert make_client(None, env={}) is None
    assert make_client("mock", env={"OPENAI_API_KEY": "sk-test"}) is None
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        make_client("openai", env={})
    with pytest.raises(LLMError, match="unknown"):
        make_client("gpt", env={})
    c = make_client(
        "openai", env={"OPENAI_API_KEY": "sk-test", "OPENAI_MODEL": "m1", "OPENAI_BASE_URL": "http://x/v1/"}
    )
    assert isinstance(c, OpenAICompatibleClient) and c.base_url == "http://x/v1" and c.model == "m1"
    assert isinstance(make_client("ollama", env={"OLLAMA_MODEL": "phi"}), OllamaClient)
    assert make_client(None, env={"LLM_PROVIDER": "ollama"}) is not None


def test_openai_client_parses_chat_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    from filings_agent import llm

    seen = {}

    def fake_post(url, payload, headers, timeout):
        seen.update(url=url, auth=headers["Authorization"], temp=payload["temperature"])
        return {"choices": [{"message": {"content": "hello"}}]}

    monkeypatch.setattr(llm, "_post_json", fake_post)
    assert OpenAICompatibleClient("k", "m", "http://h/v1").complete("s", "u") == "hello"
    assert seen == {"url": "http://h/v1/chat/completions", "auth": "Bearer k", "temp": 0}
    monkeypatch.setattr(llm, "_post_json", lambda *a, **k: {"unexpected": 1})
    with pytest.raises(LLMError):
        OpenAICompatibleClient("k", "m").complete("s", "u")
