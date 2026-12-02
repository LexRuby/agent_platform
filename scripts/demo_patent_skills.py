"""专利写作智能体技能演示：逐个 agent 跑一条代表输入，抓取输出与技能调用。

用法：
    python scripts/demo_patent_skills.py [--only "专利权利要求智能体"] [--user admin] [--pass admin123]

输出：
    - 每个 agent 的最终文本 + 检测到的工具调用（skill_viewer / search_patents / …）
    - 全量 transcript 落到 /tmp/patent_demo_<ts>/<agent>.json 供人工复核。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:30000"
MODEL = "doubao-seed-2-1-turbo-260628"

# 一个自洽的样例发明，贯穿全流程各阶段。
INVENTION = """一种基于深度学习的工业零件表面缺陷检测方法及装置。背景：零件表面缺陷
（划痕、凹坑、锈斑）目前靠人工目检，效率低、漏检率高。方案：用工业相机采集零件多角度
图像，输入训练好的卷积神经网络（CNN）做缺陷分类与定位，输出缺陷类别、位置框与置信度；
检测到缺陷时触发分拣机构把该零件拨入次品通道。装置含：传送带、工业相机、环形光源、
分拣气缸、控制柜。效果：单件检测时间从 30 秒降到 0.5 秒，漏检率从 5% 降到 0.3%。"""

INPUTS = {
    "专利技术信息提取智能体": f"""请从以下实测技术数据中提取结构化字段，只依据输入、不编造，
输出合法 JSON（含 pubid、技术背景、技术领域、技术问题、技术方法、技术效果）：
[{{"pubid":"CN-DEMO-001","tech_info":"{INVENTION}"}}]""",
    "专利技术方案分析智能体": f"""请基于以下技术方案完成问题-方案关系分析，输出合法 JSON；
本次可不联网检索，不能编造输入外特征。
{{"problem":"降低零件表面缺陷检测的人工成本与漏检率","cur_solution_arr":[
{{"pubid":"CN-DEMO-001","技术背景":"零件表面缺陷人工目检","技术领域":"机器视觉检测",
"技术问题":"人工目检效率低漏检率高","技术方法":"CNN 分类定位缺陷并触发分拣",
"技术效果":"检测提速、漏检率下降"}}]}}""",
    "专利背景技术智能体": f"""请基于以下发明撰写「背景技术」章节（现有技术及其缺陷，引出本发明的
技术问题）。发明内容：{INVENTION}""",
    "专利发明内容智能体": f"""请基于以下发明撰写「发明内容」章节（技术问题、技术方案、有益效果，
方案要写清步骤与结构特征）。发明内容：{INVENTION}""",
    "专利具体实施方式智能体": f"""请基于以下发明撰写「具体实施方式」章节（结合附图描述结构组成与
工作流程，含标号）。发明内容：{INVENTION}""",
    "专利权利要求智能体": f"""请基于以下发明撰写「权利要求书」（至少 1 条独立权利要求 + 若干
从属权利要求，独权要包含必要技术特征）。发明内容：{INVENTION}""",
    "专利说明书摘要智能体": f"""请基于以下发明撰写「说明书摘要」（不超过 300 字，概述技术问题、
技术方案与有益效果）。发明内容：{INVENTION}""",
    "专利撰写主理人": f"""你收到一项发明，请规划专利撰写的完整流程，并说明你会如何调度团队成员
（信息提取、方案分析、背景技术、发明内容、具体实施、权利要求、摘要）来交付一份完整申请文件。
发明内容：{INVENTION}""",
}


def _tools_used(content_blocks: list) -> list[str]:
    """从消息 content 块里抽取工具调用名（skill_viewer 等）。"""
    names: list[str] = []
    for b in content_blocks or []:
        if isinstance(b, dict):
            t = b.get("type")
            if t in ("tool_use", "tool_call"):
                names.append(str(b.get("name") or b.get("tool_name") or ""))
            elif t == "text":
                pass
    return [n for n in names if n]


async def run_one(
    client: httpx.AsyncClient,
    headers: dict,
    credential: dict,
    agent_id: str,
    agent_name: str,
    input_text: str,
    outdir: Path,
) -> dict:
    created = await client.post(
        f"{BASE}/sessions/",
        headers=headers,
        json={
            "agent_id": agent_id,
            "name": f"demo-{agent_name}",
            "chat_model_config": {
                "type": "ark_credential",
                "credential_id": credential["id"],
                "model": MODEL,
                "parameters": {"temperature": 0.2},
            },
        },
    )
    created.raise_for_status()
    session_id = created.json()["session_id"]
    try:
        started = await client.post(
            f"{BASE}/chat/",
            headers={**headers, "Content-Type": "application/json"},
            json={
                "agent_id": agent_id,
                "session_id": session_id,
                "input": {
                    "name": "admin",
                    "role": "user",
                    "content": [{"type": "text", "text": input_text}],
                },
            },
        )
        started.raise_for_status()

        messages = {}
        # 重型写作智能体（具体实施方式、背景与发明内容）要跑完整检索+2 次
        # 质量检查+长文输出，单轮可达 5 分钟以上，轮询窗口放宽到 10 分钟。
        for _ in range(120):
            await asyncio.sleep(5)
            messages = (await client.get(
                f"{BASE}/sessions/{session_id}/messages",
                headers=headers,
                params={"agent_id": agent_id, "limit": 50},
            )).json()
            if not messages.get("is_running"):
                break

        assistant = [m for m in messages.get("messages", []) if m.get("role") == "assistant"]
        last = assistant[-1] if assistant else {}
        blocks = last.get("content", []) or []
        text = "".join(
            b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
        )
        tools = _tools_used(blocks)
        (outdir / f"{agent_name}.json").write_text(
            json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {
            "agent": agent_name,
            "running": bool(messages.get("is_running")),
            "chars": len(text),
            "tools": tools,
            "text": text,
        }
    finally:
        await client.delete(
            f"{BASE}/sessions/{session_id}", headers=headers, params={"agent_id": agent_id},
        )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default=os.getenv("AGENTFORGE_SMOKE_USER", "admin"))
    parser.add_argument("--password", default=os.getenv("AGENTFORGE_SMOKE_PASS", "admin123"))
    parser.add_argument("--only", default=None, help="只跑某个 agent（名字精确匹配）")
    args = parser.parse_args()

    outdir = Path("/tmp") / f"patent_demo_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"transcript → {outdir}")

    limits = httpx.Limits(max_keepalive_connections=0, max_connections=3)
    async with httpx.AsyncClient(timeout=45.0, limits=limits) as client:
        login = await client.post(
            f"{BASE}/auth/login", json={"username": args.user, "password": args.password},
        )
        login.raise_for_status()
        headers = {"X-User-ID": args.user}
        agents = (await client.get(f"{BASE}/agent/", headers=headers)).json()["agents"]
        by_name = {a["data"]["name"]: a for a in agents}
        credentials = (await client.get(f"{BASE}/credential/", headers=headers)).json()["credentials"]
        credential = next(c for c in credentials if c["data"]["type"] == "ark_credential")

        names = [args.only] if args.only else list(INPUTS.keys())
        results = []
        for name in names:
            if name not in by_name:
                print(f"跳过（无此 agent）: {name}")
                continue
            print(f"\n=== {name} ===")
            r = await run_one(
                client, headers, credential, by_name[name]["id"], name, INPUTS[name], outdir,
            )
            results.append(r)
            print(f"running={r['running']} chars={r['chars']} tools={r['tools']}")
            print("----- 文本前 600 字 -----")
            print(r["text"][:600])

    print("\n\n===== 汇总：工具/技能调用 =====")
    for r in results:
        print(f"{r['agent']}: {r['tools']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
