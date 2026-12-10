"""Accept two complete claims cases with real, visible abstract figures."""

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
from PIL import Image

from app.account_workspace import AccountWorkspaceManager
from app.patent_quality_tools import ValidateClaimStructure
from run_effect_cases import BASE, CASES, MODEL, OUT, USER

AGENT_NAME = "专利权利要求智能体"
CASE_CONFIG = {
    "case1_education": {
        "session": "case1_education-权利要求-最终",
        "case_name": "case1_education_claims",
        "steps": "S101生成虚拟时空环境→S102配置机构游戏或六艺游戏并分类组织→S103功效分析→S104关联知识点并开展学习评估",
        "modules": ["环境生成模块", "游戏配置模块", "功效分析模块", "学习评估模块"],
    },
    "case2_tool_wear": {
        "session": "case2_tool_wear-权利要求-最终",
        "case_name": "case2_tool_wear_claims",
        "steps": "采集多源信号→预处理与特征提取→磨损评估与寿命区间→安全补偿与反馈更新",
        "modules": ["多源采集", "信号处理", "磨损评估", "补偿决策"],
    },
}


def case_name_for(case_id: str, agent_name: str) -> str:
    base = CASE_CONFIG[case_id]["case_name"]
    return base if agent_name == AGENT_NAME else f"{base}_v1"


def prompt_for(case_id: str, agent_name: str = AGENT_NAME) -> str:
    case = next(item for item in CASES if item["id"] == case_id)
    config = CASE_CONFIG[case_id]
    case_name = case_name_for(case_id, agent_name)
    return f"""读取当前项目工作区的 case_input.md，完成{case['title']}的正式权利要求书 case。要求：
1. 依据交底事实起草完整权利要求书，包含方法、装置、电子设备和计算机可读存储介质中实际有依据的主题；从权形成合理保护梯度，装置独权与技术限定和方法独权一致。
2. 将完整权利要求书写入 outputs/{case_name}/权利要求书.md。编号和引用必须核验，附录中的编号列表不得干扰权利要求正文。
3. 全过程 search_patents 最多1次、get_patent_details 最多1次；检索失败按规则降级，不得重复检索，不得组队。
4. 必须生成实际摘要附图，不能只写图号。调用一次 render_patent_figures，case_name={case_name}，只生成图1“{case['title']}整体流程图”，steps={config['steps']}，embodiments=["实施例一"]，abstract=true。不得修改其他目录的附图。
5. 最终回复必须包含权利要求文件路径、摘要附图的真实 PNG 相对路径，并以 Markdown 图片语法内联展示该 PNG，例如 ![摘要附图](outputs/{case_name}/figures/实际文件名.png)。
6. 先完成权利要求和附图，再交付一次，不重复输出全文。不得只给建议图号或声称已出图但没有文件。"""


def claims_section(text: str) -> str:
    match = re.search(r"(?m)^1[.、]\s", text)
    if not match:
        return ""
    body = text[match.start():]
    cut = re.search(r"(?m)^##\s*摘要附图|^---\s*$", body)
    return body[:cut.start()] if cut else body


async def validate(case_id: str, workdir: Path, assistant: list[dict], messages: dict, seconds: float, agent_name: str = AGENT_NAME) -> dict:
    config = CASE_CONFIG[case_id]
    root = workdir / "outputs" / case_name_for(case_id, agent_name)
    claims_path = root / "权利要求书.md"
    manifest_path = root / "figure_manifest.json"
    checks = {}
    claims = claims_path.read_text(encoding="utf-8") if claims_path.is_file() else ""
    checks["claims_file"] = len(claims) > 2000
    checks["required_topics"] = all(term in claims for term in ("教育游戏设计装置" if case_id == "case1_education" else "补偿", "电子设备", "计算机可读存储介质"))
    checks["method_device_alignment"] = all(term in claims for term in config["modules"])
    structure = {}
    if claims:
        chunk = await ValidateClaimStructure().call(claims=claims_section(claims))
        structure = json.loads(chunk.content[0].text)
    structural_errors = [
        issue for issue in structure.get("issues", [])
        if issue.get("code") != "DEPENDENCY_NOT_FOUND"
    ]
    checks["claim_structure"] = bool(structure) and not structural_errors
    checks["claim_count"] = structure.get("claim_count", 0) >= 10

    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    figures = manifest.get("figures") or []
    checks["one_abstract_figure"] = (
        len(figures) == 1
        and figures[0].get("abstract") is True
        and manifest.get("abstract_figure") == 1
    )
    png_path = workdir / figures[0]["png"] if figures else Path("")
    checks["png_exists"] = png_path.is_file()
    if checks["png_exists"]:
        with Image.open(png_path) as image:
            rgb = image.convert("RGB")
            checks["png_quality"] = image.width >= 1200 and image.info.get("dpi", (0, 0))[0] >= 299
            checks["pure_monochrome"] = all(r == g == b for r, g, b in rgb.getdata())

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
    checks["completed"] = bool(assistant) and assistant[-1].get("finished_reason") == "completed"
    checks["no_errors"] = not errors and not messages.get("is_running")
    checks["figure_visible_in_reply"] = bool(figures) and figures[0]["png"] in final_text and "![" in final_text
    checks["tool_budget"] = (
        tools.get("search_patents", 0) <= 1
        and tools.get("get_patent_details", 0) <= 1
        and tools.get("render_patent_figures", 0) == 1
        and not tools.get("TeamCreate")
        and not tools.get("AgentCreate")
    )
    checks["speed_under_6_minutes"] = seconds < 360
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "claim_structure": structure,
        "figure_path": figures[0]["png"] if figures else None,
        "claims_path": str(claims_path.relative_to(workdir)),
        "tools": dict(tools),
        "errors": errors,
        "text_tail": final_text[-1200:],
    }


async def run_case(case_id: str, agent_name: str = AGENT_NAME, model: str = MODEL) -> dict:
    case = next(item for item in CASES if item["id"] == case_id)
    config = CASE_CONFIG[case_id]
    workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case_id}"))
    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    key = "agentforge:sess:" + token
    await store.set(key, USER, ex=1800)
    result = {
        "agent": agent_name,
        "case_id": case_id,
        "passed": False,
        "first_attempt": True,
        "retry_count": 0,
        "manual_recovery": False,
        "model": model,
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            client.cookies.set("agentforge_session", token)
            headers = {"X-User-ID": USER}
            response = await client.get(BASE + "/agent/", headers=headers)
            response.raise_for_status()
            records = response.json()
            if isinstance(records, dict):
                records = records.get("agents", records.get("items", []))
            agent_id = next(record["id"] for record in records if record["data"]["name"] == agent_name)
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            created = await client.post(BASE + "/sessions/", headers=headers, json={
                "agent_id": agent_id,
                "name": config["session"] if agent_name == AGENT_NAME else f"{case_id}-V1权利要求-最终",
                "workspace_id": f"project_{case_id}",
                "chat_model_config": {
                    "type": "ark_credential",
                    "credential_id": credential["id"],
                    "model": model,
                    "parameters": {"temperature": 0.2},
                },
            })
            assert created.status_code == 201, created.text
            session_id = created.json()["session_id"]
            result["session_id"] = session_id
            triggered = await client.post(BASE + "/chat/", headers=headers, json={
                "agent_id": agent_id,
                "session_id": session_id,
                "input": {"role": "user", "name": "user", "content": [{"type": "text", "text": prompt_for(case_id, agent_name)}]},
            })
            assert triggered.status_code == 200, triggered.text
            messages = {}
            while time.perf_counter() - started < 480:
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
            result.update({
                "seconds": seconds,
                "usage": assistant[-1].get("usage") if assistant else {},
                "validation": await validate(case_id, workdir, assistant, messages, seconds, agent_name),
            })
            result["passed"] = result["validation"]["passed"]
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
    parser.add_argument("--agent", default=AGENT_NAME)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    result = await run_case(args.case_id, args.agent, args.model)
    report = {"cases": [result], "passed": result["passed"]}
    prefix = "claims_acceptance" if args.agent == AGENT_NAME else "published_v1_claims_acceptance"
    report_path = OUT / f"{prefix}_{args.case_id}_result.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
