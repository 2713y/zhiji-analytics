import json
from datetime import date
from pathlib import Path

from backend.app.services.assistant_router import INTENTS, route_question

CATEGORIES = {"汉服": 1, "礼服": 2, "西装": 3, "婚纱": 4, "民族服装": 5, "演出服": 6}


def test_fixed_chinese_question_corpus_covers_all_intents() -> None:
    path = Path(__file__).parent / "fixtures" / "assistant_questions.json"
    questions = json.loads(path.read_text(encoding="utf-8"))

    assert len(questions) >= 100
    assert len({item["question"] for item in questions}) == len(questions)
    assert {item["intent"] for item in questions} == {*INTENTS, "fallback"}


def test_fixed_question_corpus_rule_and_fallback_accuracy() -> None:
    path = Path(__file__).parent / "fixtures" / "assistant_questions.json"
    questions = json.loads(path.read_text(encoding="utf-8"))
    mismatches = []
    for item in questions:
        decision = route_question(
            item["question"],
            category_ids=CATEGORIES,
            anchor=date(2026, 6, 30),
            use_llm=False,
        )
        actual = "fallback" if decision.fallback else decision.intent
        if actual != item["intent"]:
            mismatches.append({"question": item["question"], "expected": item["intent"], "actual": actual})

    assert mismatches == []
