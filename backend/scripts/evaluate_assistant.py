import argparse
import json
import statistics
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any

from backend.app.services.assistant_router import route_question

CATEGORY_IDS = {"汉服": 1, "礼服": 2, "西装": 3, "婚纱": 4, "民族服装": 5, "演出服": 6}
ANCHOR = date(2026, 6, 30)


def load_questions() -> list[dict[str, str]]:
    path = Path(__file__).parents[1] / "tests" / "fixtures" / "assistant_questions.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("评测集必须是数组")
    return data


def evaluate(use_ollama: bool) -> dict[str, Any]:
    questions = load_questions()
    latencies: list[float] = []
    attempts = 0
    json_failures = 0
    fallback_count = 0
    mismatches: list[dict[str, Any]] = []
    for item in questions:
        started = perf_counter()
        decision = route_question(
            item["question"],
            category_ids=CATEGORY_IDS,
            anchor=ANCHOR,
            use_llm=use_ollama,
        )
        latencies.append((perf_counter() - started) * 1000)
        attempts += decision.llm_attempts
        json_failures += decision.json_failures
        fallback_count += int(decision.fallback)
        actual = "fallback" if decision.fallback else decision.intent
        if actual != item["intent"]:
            mismatches.append({"question": item["question"], "expected": item["intent"], "actual": actual})
    ordered_latencies = sorted(latencies)
    p95_index = max(0, (len(ordered_latencies) * 95 + 99) // 100 - 1)
    return {
        "total": len(questions),
        "accuracy": round(1 - len(mismatches) / len(questions), 4),
        "json_failure_rate": round(json_failures / attempts, 4) if attempts else 0.0,
        "fallback_rate": round(fallback_count / len(questions), 4),
        "llm_attempts": attempts,
        "json_failures": json_failures,
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 3),
            "p50": round(statistics.median(latencies), 3),
            "p95": round(ordered_latencies[p95_index], 3),
            "max": round(max(latencies), 3),
        },
        "mismatches": mismatches,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="织机中文助手固定问题路由评测")
    parser.add_argument("--ollama", action="store_true", help="规则未命中时调用本地 Ollama")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.ollama), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
