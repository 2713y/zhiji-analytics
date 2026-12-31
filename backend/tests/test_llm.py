import json
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.core import llm


class FakeCompletions:
    def __init__(self, responses: list[str | Exception]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        response = self.responses[len(self.calls) - 1]
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=response))])


def fake_client(responses: list[str | Exception]) -> tuple[SimpleNamespace, FakeCompletions]:
    completions = FakeCompletions(responses)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def valid_payload(**overrides: Any) -> str:
    payload: dict[str, Any] = {
        "intent": "trend",
        "filters": {"metric": "revenue_cents"},
        "confidence": 0.91,
        "reason": "用户询问收入趋势",
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False)


def test_llm_uses_local_config_and_validates_structured_output(monkeypatch: pytest.MonkeyPatch) -> None:
    client, completions = fake_client([valid_payload()])
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("看看营收变化", category_names=["汉服", "礼服"])

    assert result.route is not None
    assert result.route.intent == "trend"
    assert result.route.filters == {"metric": "revenue_cents"}
    assert result.attempts == 1
    assert result.json_failures == 0
    request = completions.calls[0]
    assert request["response_format"] == {"type": "json_object"}
    assert request["temperature"] == 0
    assert "SQL" in request["messages"][0]["content"]
    assert "汉服、礼服" in request["messages"][0]["content"]


def test_bad_json_is_retried_at_most_twice_before_success(monkeypatch: pytest.MonkeyPatch) -> None:
    client, completions = fake_client(["not-json", valid_payload()])
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("看看近期表现", category_names=["汉服"])

    assert result.route is not None
    assert result.attempts == 2
    assert result.json_failures == 1
    assert len(completions.calls) == 2
    assert "上一次输出" in completions.calls[1]["messages"][1]["content"]


def test_consecutive_bad_json_returns_fallback_result(monkeypatch: pytest.MonkeyPatch) -> None:
    client, completions = fake_client(["bad", "still bad", "{}"])
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("模糊问题", category_names=["汉服"])

    assert result.route is None
    assert result.error == "invalid_response"
    assert result.attempts == 3
    assert result.json_failures == 3
    assert len(completions.calls) == 3


def test_out_of_whitelist_intent_is_rejected_and_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    client, completions = fake_client([valid_payload(intent="delete_database")] * 3)
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("越界问题", category_names=["汉服"])

    assert result.route is None
    assert result.error == "invalid_response"
    assert result.json_failures == 3
    assert len(completions.calls) == 3


def test_invalid_filter_types_enter_the_same_retry_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    client, completions = fake_client([
        valid_payload(filters={"type_id": "礼服"}),
        valid_payload(filters={"category": "礼服"}),
    ])
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("看看近期表现", category_names=["汉服", "礼服"])

    assert result.route is not None
    assert result.route.filters == {"category": "礼服"}
    assert result.attempts == 2
    assert result.json_failures == 1
    assert len(completions.calls) == 2


def test_ollama_failure_is_returned_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = fake_client([ConnectionError("offline")])
    monkeypatch.setattr(llm, "_create_client", lambda: client)

    result = llm.classify_question("模糊问题", category_names=["汉服"])

    assert result.route is None
    assert result.error == "unavailable"
    assert result.attempts == 1
