"""Run one retained, non-destructive coverage case for every patent agent."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import httpx
import redis.asyncio as redis

from app.account_workspace import AccountWorkspaceManager
from run_effect_cases import BASE, CASES, MODEL, OUT, USER

CASE_ID = "case1_education"
WORKSPACE_ID = f"project_{CASE_ID}"
COVERAGE_DIR = f"outputs/{CASE_ID}/coverage"
REPORT_PATH = OUT / "patent_agent_coverage_result.json"
FIGURE_SESSIONS = {
    "case1_education": "31dc247ed4244a9cb2467f8dc0b02d9c",
    "case2_tool_wear": "912ff0a44f7e4899bef2769581956101",
    "case3_fault_prediction": "1d4aeba501a24468ad8e974b413c795d",
}

STAGES = [
    {
        "agent": "专利技术信息提取智能体",
        "name": "00技术信息提取",
        "output": "00_技术信息提取.json",
        "kind": "extraction",
    },
    {
        "agent": "专利技术方案分析智能体",
        "name": "01技术方案分析",
        "output": "01_技术方案分析.json",
        "kind": "analysis",
    },
    {
        "agent": "专利方案融合评估智能体",
        "name": "02方案融合评估",
        "output": "02_方案融合评估.md",
        "kind": "fusion",
    },
    {
        "agent": "专利方案润色智能体",
        "name": "03方案润色",
        "output": "03_方案润色.md",
        "kind": "polish",
    },
    {
        "agent": "专利划界检索智能体",
        "name": "04划界检索",
        "output": "04_划界检索.md",
        "kind": "search",
    },
    {
        "agent": "专利差异化独权骨架智能体",
        "name": "05差异化独权骨架",
        "output": "05_差异化独权骨架.md",
        "kind": "skeleton",
    },
    {
        "agent": "专利上位概括智能体",
        "name": "06上位概括",
        "output": "06_上位概括.md",
        "kind": "generalization",
    },
    {
        "agent": "专利权利要求智能体",
        "name": "07权利要求",
        "output": "07_权利要求书.md",
        "kind": "claims",
    },
    {
        "agent": "专利背景技术智能体",
        "name": "08背景技术",
        "output": "08_背景技术.md",
        "kind": "background",
    },
    {
        "agent": "专利发明内容智能体",
        "name": "09发明内容",
        "output": "09_发明内容.md",
        "kind": "invention",
    },
    {
        "agent": "专利具体实施方式智能体",
        "name": "10具体实施方式",
        "output": "10_具体实施方式.md",
        "kind": "embodiment",
    },
    {
        "agent": "专利AI去除智能体",
        "name": "11AI去除",
        "output": "11_去AI化.md",
        "kind": "deai",
    },
    {
        "agent": "专利参考文献校对智能体",
        "name": "12参考文献校对",
        "output": "12_参考文献校对.md",
        "kind": "references",
    },
    {
        "agent": "专利说明书摘要智能体",
        "name": "13说明书摘要",
        "output": "13_说明书摘要.md",
        "kind": "abstract",
    },
    {
        "agent": "专利撰写主理人",
        "name": "14主理人整合",
        "output": "14_主理人整合说明书.md",
        "kind": "leader",
        "timeout": 1800,
    },
    {
        "agent": "专利权利要求智能体 v1",
        "name": "15发布物V1权利要求",
        "output": "15_发布物V1_权利要求书.md",
        "kind": "claims",
        "case_id": "case2_tool_wear",
    },
]

EXPECTED_GROUPS = {
    "专利": {
        "专利权利要求智能体",
        "专利发明内容智能体",
        "专利具体实施方式智能体",
        "专利背景技术智能体",
        "专利技术信息提取智能体",
        "专利技术方案分析智能体",
        "专利说明书摘要智能体",
    },
    "未分组": {
        "专利上位概括智能体",
        "专利参考文献校对智能体",
        "专利AI去除智能体",
        "专利差异化独权骨架智能体",
        "专利撰写主理人",
        "专利划界检索智能体",
        "专利方案融合评估智能体",
        "专利公式图表智能体",
        "专利方案润色智能体",
        "专利权利要求智能体 v1",
    },
}


def prompt_for(stage: dict, case: dict) -> str:
    case_id = stage.get("case_id", CASE_ID)
    root = f"outputs/{case_id}"
    coverage = f"{root}/coverage"
    output = f"{coverage}/{stage['output']}"
    kind = stage["kind"]
    execution_rule = (
        "按主理人职责组建串行团队，不创建任务清单。"
        if kind == "leader"
        else "不得组队或创建任务清单。"
    )
    base = (
        f"读取当前项目工作区的 case_input.md 以及 {root} 中已有上游文件，完成{case['title']}的当前阶段。"
        f"{execution_rule}不得修改 {root} 根目录中的既有交付文件。"
        f"将本次完整交付写入 {output}，对话中同时给出完整结果或对应交付摘要。"
    )
    if kind == "extraction":
        content = [{"pubid": "CASE1-EDU-001", "tech_info": case["input"]}]
        return (
            "仅依据以下 content 提取技术信息，不检索、不编造。最终回复必须是合法 JSON，"
            f"并将同一 JSON 写入 {output}，不要写 Markdown。\n"
            + json.dumps({"content": content}, ensure_ascii=False)
        )
    if kind == "analysis":
        payload = {
            "problem": "如何将虚拟机构或六艺内容的发展变化转化为可组织、可评估的学科学习活动",
            "cur_solution_arr": [{
                "pubid": "CASE1-EDU-001",
                "技术背景": "教育游戏需要把虚拟内容变化与学科知识点关联",
                "技术领域": "教育游戏数据处理",
                "技术问题": "虚拟内容变化难以转化为可评估的学习活动",
                "技术方法": case["input"],
                "技术效果": "形成变化分析、知识关联、学习活动与评估的闭环",
            }],
            "key_solution_arr": [],
        }
        return (
            "完成问题关系与方案聚合复核，本次不联网检索，不引入输入外特征。"
            f"最终回复必须是合法 JSON，并将同一 JSON 写入 {output}，不要写 Markdown。\n"
            + json.dumps(payload, ensure_ascii=False)
        )
    prompts = {
        "fusion": f"以 case_input.md 为子方案A，以 {coverage}/01_技术方案分析.json 为子方案B，围绕同一技术问题去重融合，输出带来源标注的 Final_result、冲突取舍与可专利性缺口。",
        "polish": f"读取 {coverage}/02_方案融合评估.md，仅做不改变技术事实的专利语言与技术链润色，输出 Final_result 终稿和自查结果。",
        "search": f"读取 {coverage}/03_方案润色.md 和 {coverage}/01_技术方案分析.json，执行一次划界检索，输出真实 D1、特征覆盖矩阵、竞争地位与撰写策略；检索失败按既有降级规则交付，不得虚构文献。",
        "skeleton": f"读取 {coverage}/03_方案润色.md、{coverage}/04_划界检索.md 和 {root}/02_上位映射.md，基于真实 D1 输出灰度定级、R2 分类及独权骨架，不得生成完整权利要求。",
        "generalization": f"读取 {coverage}/03_方案润色.md 和 {coverage}/05_差异化独权骨架.md，对每个区别特征执行三层概括，输出术语映射表、上位映射桥与边界自检，不得生成完整权利要求。",
        "claims": f"读取 {coverage}/03_方案润色.md、{coverage}/05_差异化独权骨架.md 和 {coverage}/06_上位概括.md，起草完整权利要求书，覆盖方法、装置、电子设备和存储介质中实际有依据的主题，并完成编号引用核验。",
        "background": f"读取 {coverage}/03_方案润色.md 和 {coverage}/07_权利要求书.md，只写背景技术章节及检索核验，不得把本申请方案写成现有技术。",
        "invention": f"读取 {coverage}/07_权利要求书.md 和 {coverage}/03_方案润色.md，只写发明内容，逐项覆盖权利要求并保持方法、装置、设备/介质方面一致。",
        "embodiment": f"读取 {coverage}/07_权利要求书.md、{coverage}/09_发明内容.md 和 {root}/figure_manifest.json，写完整具体实施方式，按实施例组织并支持权利要求及现有附图，不调用附图工具、不重建 DOCX。",
        "deai": f"读取 {coverage}/10_具体实施方式.md，只做专利语言去 AI 化清理，保留技术事实、编号和附图标记，不重写权利要求。",
        "references": f"读取 {coverage}/08_背景技术.md 和 {coverage}/04_划界检索.md，以其中真实检索到的 D1/D2 为依据校对公开号、著录项和正文引用；不得虚构文献，输出校对报告和润色后的引用段落。",
        "abstract": f"读取 {coverage}/07_权利要求书.md 和 {root}/figure_manifest.json，撰写不超过300字的说明书摘要并指定已有摘要附图，保持图号一致。",
        "leader": "以 case_input.md 为原始交底，按主理人既定串行流程邀请所需小A完成摘要、权利要求、发明内容、具体实施方式和背景技术，最后整合完整说明书。各阶段必须使用当前项目已有文件时可复用，但主理人必须实际完成团队调度、术语检查和整合交付。",
    }
    if stage["agent"].endswith(" v1"):
        return base + "依据 case_input.md 起草并核验完整权利要求书，验证已发布 V1 的实际对话产出。"
    return base + prompts[kind]


def validate_output(stage: dict, workdir: Path) -> dict:
    case_id = stage.get("case_id", CASE_ID)
    path = workdir / "outputs" / case_id / "coverage" / stage["output"]
    checks = {"file_exists": path.is_file() and path.stat().st_size > 100}
    if not checks["file_exists"]:
        return {"passed": False, "checks": checks, "path": str(path)}
    text = path.read_text(encoding="utf-8")
    kind = stage["kind"]
    if kind in {"extraction", "analysis"}:
        try:
            payload = json.loads(text)
            checks["valid_json"] = isinstance(payload, dict)
            checks["has_result"] = isinstance(payload.get("result"), list) and bool(payload["result"])
            if kind == "extraction":
                checks["pubid_preserved"] = payload["result"][0].get("pubid") == "CASE1-EDU-001"
            else:
                checks["domain_present"] = bool(payload.get("technical_domain"))
                records = payload["result"][0].get("source_records") or []
                expected_method = next(case["input"] for case in CASES if case["id"] == CASE_ID)
                checks["source_records_preserved"] = bool(records) and (
                    "".join(records[0].get("技术方法", "").split())
                    == "".join(expected_method.split())
                )
        except (json.JSONDecodeError, IndexError, TypeError):
            checks["valid_json"] = False
    else:
        required = {
            "fusion": ["Final_result", "冲突"],
            "polish": ["Final_result", "自查"],
            "search": ["D1", "覆盖", "竞争"],
            "skeleton": ["灰度", "R2", "其特征在于"],
            "generalization": ["术语映射", "上位"],
            "claims": ["权利要求", "装置"],
            "background": ["背景技术"],
            "invention": ["发明内容", "第一方面"],
            "embodiment": ["具体实施方式", "实施例"],
            "deai": ["具体实施方式", "实施例"],
            "references": ["校对", "对比文件"],
            "abstract": ["摘要", "图"],
            "leader": ["技术领域", "背景技术", "发明内容", "具体实施方式"],
        }[kind]
        checks["required_content"] = all(term in text for term in required)
    return {"passed": all(checks.values()), "checks": checks, "path": str(path), "chars": len(text)}


async def run_stage(client, headers, agents, credential, stage, case):
    case_id = stage.get("case_id", CASE_ID)
    agent_id = agents[stage["agent"]]
    started = time.perf_counter()
    created = await client.post(BASE + "/sessions/", headers=headers, json={
        "agent_id": agent_id,
        "name": f"{case_id}-{stage['name']}",
        "workspace_id": f"project_{case_id}",
        "chat_model_config": {
            "type": "ark_credential",
            "credential_id": credential["id"],
            "model": MODEL,
            "parameters": {"temperature": 0.2},
        },
    })
    assert created.status_code == 201, created.text
    session_id = created.json()["session_id"]
    result = {"agent": stage["agent"], "case_id": case_id, "session_id": session_id, "passed": False}
    try:
        triggered = await client.post(BASE + "/chat/", headers=headers, json={
            "agent_id": agent_id,
            "session_id": session_id,
            "input": {"role": "user", "name": "user", "content": [{"type": "text", "text": prompt_for(stage, case)}]},
        })
        assert triggered.status_code == 200, triggered.text
        messages = {}
        timeout = stage.get("timeout", 900)
        while time.perf_counter() - started < timeout:
            await asyncio.sleep(5)
            response = await client.get(
                BASE + f"/sessions/{session_id}/messages",
                headers=headers,
                params={"agent_id": agent_id, "limit": 100},
            )
            response.raise_for_status()
            messages = response.json()
            if not messages.get("is_running"):
                break
        assistant = [m for m in messages.get("messages", []) if m.get("role") == "assistant"]
        last = assistant[-1] if assistant else {}
        tools = Counter()
        errors = []
        text = []
        for message in assistant:
            for block in message.get("content") or []:
                if block.get("type") in ("tool_call", "tool_use"):
                    tools[block.get("name") or block.get("tool_name") or "unknown"] += 1
                if block.get("type") == "text":
                    text.append(block.get("text", ""))
                if block.get("type") == "error":
                    errors.append(block)
        workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case_id}"))
        result.update({
            "seconds": round(time.perf_counter() - started, 1),
            "running": bool(messages.get("is_running")),
            "finished_reason": last.get("finished_reason"),
            "usage": last.get("usage") or {},
            "tools": dict(tools),
            "errors": errors,
            "text_tail": "\n".join(text)[-1000:],
            "validation": validate_output(stage, workdir),
        })
        result["passed"] = (
            not result["running"]
            and not errors
            and result["finished_reason"] == "completed"
            and result["validation"]["passed"]
        )
    except Exception as exc:
        result["seconds"] = round(time.perf_counter() - started, 1)
        result["exception"] = f"{type(exc).__name__}: {exc}"
    return result


async def reuse_stage(client, headers, agents, stage):
    case_id = stage.get("case_id", CASE_ID)
    workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case_id}"))
    validation = validate_output(stage, workdir)
    if not validation["passed"]:
        return None
    agent_id = agents[stage["agent"]]
    response = await client.get(BASE + "/sessions/", headers=headers, params={"agent_id": agent_id})
    response.raise_for_status()
    expected_name = f"{case_id}-{stage['name']}"
    records = response.json().get("sessions", [])
    record = next((
        item for item in records
        if item["session"]["config"].get("name") == expected_name
        and item["session"]["config"].get("workspace_id") == f"project_{case_id}"
        and not item.get("is_running")
    ), None)
    if record is None:
        return None
    session = record["session"]
    session_id = session["id"]
    response = await client.get(
        BASE + f"/sessions/{session_id}/messages",
        headers=headers,
        params={"agent_id": agent_id, "limit": 100},
    )
    response.raise_for_status()
    messages = response.json()
    assistant = [m for m in messages.get("messages", []) if m.get("role") == "assistant"]
    last = assistant[-1] if assistant else {}
    tools = Counter()
    errors = []
    for message in assistant:
        for block in message.get("content") or []:
            if block.get("type") in ("tool_call", "tool_use"):
                tools[block.get("name") or block.get("tool_name") or "unknown"] += 1
            if block.get("type") == "error":
                errors.append(block)
    created_at = session["created_at"].replace("Z", "+00:00")
    updated_at = session["updated_at"].replace("Z", "+00:00")
    seconds = (datetime.fromisoformat(updated_at) - datetime.fromisoformat(created_at)).total_seconds()
    return {
        "agent": stage["agent"],
        "case_id": case_id,
        "session_id": session_id,
        "reused": True,
        "seconds": round(seconds, 1),
        "running": False,
        "finished_reason": last.get("finished_reason"),
        "usage": {
            key: sum((message.get("usage") or {}).get(key, 0) for message in assistant)
            for key in ("input_tokens", "output_tokens", "cache_input_tokens", "cache_creation_input_tokens")
        },
        "tools": dict(tools),
        "errors": errors,
        "validation": validation,
        "passed": last.get("finished_reason") == "completed" and not errors,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", action="append", choices=[stage["agent"] for stage in STAGES])
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--reuse-existing", action="store_true")
    args = parser.parse_args()
    selected = [stage for stage in STAGES if not args.only or stage["agent"] in args.only]
    if args.list:
        print(json.dumps({
            "groups": {key: sorted(value) for key, value in EXPECTED_GROUPS.items()},
            "selected": [stage["agent"] for stage in selected],
            "reused_figure_sessions": FIGURE_SESSIONS,
        }, ensure_ascii=False, indent=2))
        return

    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    await store.set("agentforge:sess:" + token, USER, ex=6 * 3600)
    report = {
        "passed": True,
        "scope": {key: sorted(value) for key, value in EXPECTED_GROUPS.items()},
        "figure_sessions": FIGURE_SESSIONS,
        "stages": [],
    }
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            client.cookies.set("agentforge_session", token)
            headers = {"X-User-ID": USER}
            response = await client.get(BASE + "/agent/", headers=headers)
            response.raise_for_status()
            records = response.json()
            if isinstance(records, dict):
                records = records.get("agents", records.get("items", []))
            agents = {record["data"]["name"]: record["id"] for record in records}
            missing = [stage["agent"] for stage in selected if stage["agent"] not in agents]
            if missing:
                raise RuntimeError(f"缺少智能体: {missing}")
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            for stage in selected:
                case_id = stage.get("case_id", CASE_ID)
                case = next(item for item in CASES if item["id"] == case_id)
                print(f"START {stage['agent']} {case_id}", flush=True)
                result = await reuse_stage(client, headers, agents, stage) if args.reuse_existing else None
                if result is not None:
                    print(f"REUSE {stage['agent']} {result['session_id']}", flush=True)
                else:
                    result = await run_stage(client, headers, agents, credential, stage, case)
                report["stages"].append(result)
                report["passed"] = report["passed"] and result["passed"]
                REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps(result, ensure_ascii=False), flush=True)
                if not result["passed"]:
                    break
    finally:
        await store.delete("agentforge:sess:" + token)
        await store.aclose()
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
