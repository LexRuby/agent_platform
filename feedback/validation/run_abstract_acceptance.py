"""Accept two patent abstract cases with consistent, visible abstract figures."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import secrets
import sys
import time
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import httpx
import redis.asyncio as redis

from app.account_workspace import AccountWorkspaceManager
from run_effect_cases import BASE, CASES, MODEL, OUT, USER

AGENT_NAME = "专利说明书摘要智能体"
CASE_CONFIG = {
    "case1_education": "case1_education_claims",
    "case2_tool_wear": "case2_tool_wear_claims",
}


def prompt_for(case_id: str) -> str:
    case = next(item for item in CASES if item["id"] == case_id)
    source = CASE_CONFIG[case_id]
    output = f"outputs/{case_id}_abstract"
    return f"""读取 outputs/{source}/权利要求书.md 和 outputs/{source}/figure_manifest.json，完成{case['title']}的说明书摘要 case。
1. 说明书摘要必须是单段中文 150–300 字，准确概括技术问题、核心技术步骤和效果，不添加权利要求之外的新技术特征；另写一段技术领域。无需追求特定字数或上限，不得为字数微调反复读写；Write 校验不合格时才修正。
2. 将结果写入 {output}/说明书摘要.md，文件中区分“说明书摘要”“技术领域”“摘要附图”和“兜底假设清单”。
3. 直接复用清单中 abstract_figure 对应的真实 PNG，不重新出图，不检索，不组队，不修改已有权利要求和图片。
4. 最终回复给出摘要文件路径和真实 PNG 相对路径，并用 Markdown 图片语法内联展示该图，不得只写“图1”。"""


async def run_case(case_id: str) -> dict:
    case = next(item for item in CASES if item["id"] == case_id)
    source = CASE_CONFIG[case_id]
    workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case_id}"))
    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    key = "agentforge:sess:" + token
    await store.set(key, USER, ex=900)
    started = time.perf_counter()
    result = {
        "agent": AGENT_NAME,
        "case_id": case_id,
        "passed": False,
        "first_attempt": True,
        "retry_count": 0,
        "manual_recovery": False,
    }
    try:
        async with httpx.AsyncClient(timeout=45) as client:
            client.cookies.set("agentforge_session", token)
            headers = {"X-User-ID": USER}
            response = await client.get(BASE + "/agent/", headers=headers)
            response.raise_for_status()
            records = response.json()
            if isinstance(records, dict):
                records = records.get("agents", records.get("items", []))
            agent_id = next(record["id"] for record in records if record["data"]["name"] == AGENT_NAME)
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            created = await client.post(BASE + "/sessions/", headers=headers, json={
                "agent_id": agent_id,
                "name": f"{case_id}-说明书摘要-最终",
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
            result["session_id"] = session_id
            triggered = await client.post(BASE + "/chat/", headers=headers, json={
                "agent_id": agent_id,
                "session_id": session_id,
                "input": {"role": "user", "name": "user", "content": [{"type": "text", "text": prompt_for(case_id)}]},
            })
            assert triggered.status_code == 200, triggered.text
            messages = {}
            while time.perf_counter() - started < 240:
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
            seconds = round(time.perf_counter() - started, 1)
            output_path = workdir / f"outputs/{case_id}_abstract/说明书摘要.md"
            text = output_path.read_text(encoding="utf-8") if output_path.is_file() else ""
            section = re.search(r"^#{1,2}\s*说明书摘要\s*\n+([\s\S]*?)(?=^#{1,2}\s*技术领域)", text, re.M)
            abstract = section.group(1).strip() if section else ""
            abstract_length = len(re.sub(r"\s", "", abstract))
            manifest = json.loads((workdir / f"outputs/{source}/figure_manifest.json").read_text(encoding="utf-8"))
            figure = next(item for item in manifest["figures"] if item["number"] == manifest["abstract_figure"])
            tools = Counter()
            errors = []
            final_text = ""
            for message in assistant:
                for block in message.get("content") or []:
                    if block.get("type") in ("tool_call", "tool_use"):
                        tools[block.get("name") or block.get("tool_name") or "unknown"] += 1
                    if block.get("type") == "error":
                        errors.append(block)
                    if block.get("type") == "text":
                        final_text = block.get("text", "") or final_text
            figure_relative = "../" + str(Path(figure["png"]).relative_to("outputs"))
            checks = {
                "completed": bool(assistant) and assistant[-1].get("finished_reason") == "completed" and not messages.get("is_running"),
                "no_errors": not errors,
                "abstract_file": len(text) > 200,
                "single_paragraph": bool(abstract) and "\n\n" not in abstract,
                "abstract_150_300_chars": 150 <= abstract_length <= 300,
                "technical_field": "技术领域" in text,
                "figure_consistent": figure["png"] in text or figure_relative in text,
                "figure_visible_in_reply": figure["png"] in final_text and "![" in final_text,
                "no_duplicate_work": not tools.get("render_patent_figures") and not tools.get("search_patents") and not tools.get("TeamCreate"),
                "speed_under_2_minutes": seconds < 120,
            }
            result.update({
                "seconds": seconds,
                "usage": assistant[-1].get("usage") if assistant else {},
                "abstract_length": abstract_length,
                "abstract": abstract,
                "figure_path": figure["png"],
                "tools": dict(tools),
                "validation": {"passed": all(checks.values()), "checks": checks},
                "text_tail": final_text[-800:],
                "passed": all(checks.values()),
            })
    except Exception as exc:
        result["seconds"] = round(time.perf_counter() - started, 1)
        result["exception"] = f"{type(exc).__name__}: {exc}"
    finally:
        await store.delete(key)
        await store.aclose()
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case_id", choices=list(CASE_CONFIG))
    args = parser.parse_args()
    result = await run_case(args.case_id)
    report = {"cases": [result], "passed": result["passed"]}
    path = OUT / f"abstract_acceptance_{args.case_id}_result.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
