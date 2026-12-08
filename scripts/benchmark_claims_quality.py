"""Compare claims deliverables and reject cheaper-but-worse optimizations."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

REQUIRED_SECTIONS = (
    ("摘要附图",),
    ("术语表",),
    ("特征来源说明",),
    ("检索核验摘要",),
    ("潜在重复风险", "潜在风险点"),
    ("兜底假设清单",),
)
REQUIRED_FEATURES = (
    "知识关联图谱",
    "虚拟学习环境",
    "掌握度向量",
    "功效分析",
    "交互反馈",
    "阶段评估记录",
)
REQUIRED_THEMES = (
    ("第一方面",),
    ("第二方面",),
    ("计算设备", "计算机设备"),
    ("计算机可读存储介质",),
)


def quality(markdown: str) -> dict:
    claims_text = re.split(r"(?m)^#+\s*摘要附图.*$", markdown, maxsplit=1)[0]
    claim_numbers = [
        int(value) for value in re.findall(
            r"(?m)^\s*(?:\*\*)?(\d+)[.、](?:\*\*)?\s+", claims_text,
        )
    ]
    checks = {
        "sequential_claims": bool(claim_numbers) and claim_numbers == list(
            range(1, len(claim_numbers) + 1),
        ),
        "method_steps": all(f"S{index}" in markdown for index in range(1, 8)),
        "themes": all(
            any(alias in markdown for alias in aliases) for aliases in REQUIRED_THEMES
        ),
        "sections": all(
            any(alias in markdown for alias in aliases) for aliases in REQUIRED_SECTIONS
        ),
        "features": all(feature in markdown for feature in REQUIRED_FEATURES),
        "substantial_output": len(markdown.encode("utf-8")) >= 8_000,
    }
    weights = {
        "sequential_claims": 15,
        "method_steps": 15,
        "themes": 15,
        "sections": 25,
        "features": 20,
        "substantial_output": 10,
    }
    return {
        "score": sum(weights[name] for name, passed in checks.items() if passed),
        "checks": checks,
        "claim_count": len(claim_numbers),
    }


def compare(baseline_result: dict, baseline_markdown: str, current_result: dict, current_markdown: str) -> dict:
    baseline_quality = quality(baseline_markdown)
    current_quality = quality(current_markdown)
    baseline_usage = baseline_result["usage"]
    current_usage = current_result["usage"]
    checks = {
        "baseline_passed": baseline_result["passed"] is True,
        "current_passed": current_result["passed"] is True,
        "quality_not_worse": current_quality["score"] >= baseline_quality["score"],
        "faster": current_result["seconds"] < baseline_result["seconds"],
        "fewer_input_tokens": current_usage["input_tokens"] < baseline_usage["input_tokens"],
        "smaller_tool_schema": current_result["tool_schema_bytes"] < baseline_result["tool_schema_bytes"],
        "team_reporting_preserved": current_result.get("team_say_preserved") is True,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "baseline": {
            "seconds": baseline_result["seconds"],
            "input_tokens": baseline_usage["input_tokens"],
            "tool_schema_bytes": baseline_result["tool_schema_bytes"],
            "quality": baseline_quality,
        },
        "current": {
            "seconds": current_result["seconds"],
            "input_tokens": current_usage["input_tokens"],
            "tool_schema_bytes": current_result["tool_schema_bytes"],
            "quality": current_quality,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline_result", type=Path)
    parser.add_argument("baseline_markdown", type=Path)
    parser.add_argument("current_result", type=Path)
    parser.add_argument("current_markdown", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = compare(
        json.loads(args.baseline_result.read_text(encoding="utf-8")),
        args.baseline_markdown.read_text(encoding="utf-8"),
        json.loads(args.current_result.read_text(encoding="utf-8")),
        args.current_markdown.read_text(encoding="utf-8"),
    )
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
