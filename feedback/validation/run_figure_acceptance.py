"""Run unattended patent figure + DOCX acceptance cases."""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import httpx
import redis.asyncio as redis
from docx import Document
from PIL import Image

from app.account_workspace import AccountWorkspaceManager
from run_effect_cases import BASE, CASES, MODEL, OUT, USER

AGENT_NAME = "专利公式图表智能体"
CONFIG = {
    "case1_education": {"seconds": 240},
    "case2_tool_wear": {"seconds": 240},
}


def prompt_for(case_id: str) -> str:
    case = next(item for item in CASES if item["id"] == case_id)
    case_name = f"{case_id}_figures_stable"
    return f"""读取当前隔离工作区的 case_input.md 和 04_去AI化.md，完成{case['title']}的附图与 DOCX 验收 case。
1. {case['figure_requirement']} 复杂结构必须使用 nodes/edges，不得只给 steps；纯黑白，摘要附图与内容一致。
2. 必须且只调用一次 render_patent_figures，case_name={case_name}，一次生成全部 {case['figure_count']} 幅图。然后只调用一次 build_patent_docx，以 04_去AI化.md 为源文档生成 {case_name}_含附图.docx。
3. 不组队、不检索、不逐图渲染、不重复读取说明书，不修改其他目录。工具失败时根据错误自行修正，不需要人工确认。
4. 最终回复给出 DOCX 和 manifest 路径，并逐幅用 Markdown 图片语法内联展示真实 PNG 相对路径，不能只给目录或图题。"""


async def run_case(case_id: str, model: str) -> dict:
    case = next(item for item in CASES if item["id"] == case_id)
    config = CONFIG[case_id]
    workspace_id = f"project_{case_id}_figure_acceptance"
    case_name = f"{case_id}_figures_stable"
    base = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case_id}"))
    workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, workspace_id))
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    for source, target in (
        ("case_input.md", "case_input.md"),
        (f"outputs/{case_id}/04_去AI化.md", "04_去AI化.md"),
    ):
        shutil.copy2(base / source, workdir / target)
    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    key = "agentforge:sess:" + token
    await store.set(key, USER, ex=1800)
    started = time.perf_counter()
    result = {
        "agent": AGENT_NAME, "case_id": case_id, "workspace_id": workspace_id,
        "model": model, "passed": False, "first_attempt": True,
        "retry_count": 0, "manual_recovery": False,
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
            agent_id = next(record["id"] for record in records if record["data"]["name"] == AGENT_NAME)
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            created = await client.post(BASE + "/sessions/", headers=headers, json={
                "agent_id": agent_id,
                "name": f"{case_id}-公式图表-稳定最终",
                "workspace_id": workspace_id,
                "chat_model_config": {
                    "type": "ark_credential", "credential_id": credential["id"],
                    "model": model, "parameters": {"temperature": 0.2},
                },
            })
            assert created.status_code == 201, created.text
            session_id = created.json()["session_id"]
            result["session_id"] = session_id
            triggered = await client.post(BASE + "/chat/", headers=headers, json={
                "agent_id": agent_id, "session_id": session_id,
                "input": {"role": "user", "name": "user", "content": [{"type": "text", "text": prompt_for(case_id)}]},
            })
            assert triggered.status_code == 200, triggered.text
            messages = {}
            while time.perf_counter() - started < config["seconds"] + 120:
                await asyncio.sleep(5)
                response = await client.get(BASE + f"/sessions/{session_id}/messages", headers=headers, params={"agent_id": agent_id, "limit": 100})
                response.raise_for_status()
                messages = response.json()
                if not messages.get("is_running"):
                    break
            assistant = [m for m in messages.get("messages", []) if m.get("role") == "assistant"]
            wall_seconds = round(time.perf_counter() - started, 1)
            seconds = wall_seconds
            if assistant and assistant[-1].get("finished_at") and messages.get("messages"):
                from datetime import datetime
                start_value = messages["messages"][0]["created_at"].replace("Z", "+00:00")
                end_value = assistant[-1]["finished_at"].replace("Z", "+00:00")
                seconds = round((datetime.fromisoformat(end_value) - datetime.fromisoformat(start_value)).total_seconds(), 3)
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
            root = workdir / "outputs" / case_name
            manifest = json.loads((root / "figure_manifest.json").read_text(encoding="utf-8"))
            figures = manifest.get("figures") or []
            monochrome = True
            dimensions = True
            for figure in figures:
                with Image.open(workdir / figure["png"]) as image:
                    rgb = image.convert("RGB")
                    monochrome = monochrome and all(r == g == b for r, g, b in rgb.getdata())
                    dimensions = dimensions and image.width >= 1200 and image.info.get("dpi", (0, 0))[0] >= 299
            document = Document(root / f"{case_name}_含附图.docx")
            checks = {
                "completed": bool(assistant) and assistant[-1].get("finished_reason") == "completed" and not messages.get("is_running"),
                "no_errors": not errors,
                "figure_count": len(figures) == case["figure_count"],
                "figure_sources": all((workdir / figure[key]).is_file() for figure in figures for key in ("png", "svg", "mmd")),
                "png_quality": dimensions,
                "pure_monochrome": monochrome,
                "docx_image_count": len(document.inline_shapes) == case["figure_count"],
                "all_figures_visible_in_reply": all(figure["png"] in final_text for figure in figures),
                "tool_budget": tools.get("render_patent_figures") == 1 and tools.get("build_patent_docx") == 1 and not tools.get("TeamCreate"),
                "speed": seconds < config["seconds"],
            }
            result.update({
                "seconds": seconds, "wall_seconds": wall_seconds,
                "usage": assistant[-1].get("usage") if assistant else {},
                "tools": dict(tools), "validation": {"passed": all(checks.values()), "checks": checks},
                "text_tail": final_text[-1000:], "passed": all(checks.values()),
            })
    except Exception as exc:
        result["wall_seconds"] = round(time.perf_counter() - started, 1)
        result["exception"] = f"{type(exc).__name__}: {exc}"
    finally:
        await store.delete(key)
        await store.aclose()
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case_id", choices=list(CONFIG))
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    result = await run_case(args.case_id, args.model)
    report = {"cases": [result], "passed": result["passed"]}
    path = OUT / f"figure_acceptance_{args.case_id}_stable_result.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
