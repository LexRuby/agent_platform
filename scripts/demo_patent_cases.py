"""专利写作智能体多 case 验证：N 个不同领域发明 × 8 个 agent，统计速度与效果。

用法：
    python scripts/demo_patent_cases.py [--user admin] [--pass admin123] [--only "专利权利要求智能体"]

输出：
    - 每个 (agent, case) 的端到端耗时 / 输出字数 / 工具调用 / 是否跑完
    - transcript 落到 /tmp/patent_cases_<ts>/<agent>__<case>.json
    - 末尾打印速度/效果汇总表（含跨 case 均值与最慢值）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:30000"
MODEL = "doubao-seed-2-1-turbo-260628"

# 3 个不同领域的自洽样例发明，交叉验证速度与效果（机械视觉 / 无线定位 / 自然语言处理）。
CASES = [
    {
        "id": "C1_缺陷检测",
        "invention": "一种基于深度学习的工业零件表面缺陷检测方法及装置。背景：零件表面缺陷"
        "（划痕、凹坑、锈斑）目前靠人工目检，效率低、漏检率高。方案：用工业相机采集零件多角度"
        "图像，输入训练好的卷积神经网络（CNN）做缺陷分类与定位，输出缺陷类别、位置框与置信度；"
        "检测到缺陷时触发分拣机构把该零件拨入次品通道。装置含：传送带、工业相机、环形光源、"
        "分拣气缸、控制柜。效果：单件检测时间从 30 秒降到 0.5 秒，漏检率从 5% 降到 0.3%。",
        "problem": "降低零件表面缺陷检测的人工成本与漏检率",
        "bg": "零件表面缺陷人工目检",
        "field": "机器视觉检测",
        "issue": "人工目检效率低漏检率高",
        "method": "CNN 分类定位缺陷并触发分拣",
        "effect": "检测提速、漏检率下降",
    },
    {
        "id": "C2_蓝牙定位",
        "invention": "一种基于低功耗蓝牙的室内定位方法及系统。背景：室内 GPS 信号弱，大型商场、"
        "停车场、医院内部导航困难。方案：在室内部署多个蓝牙信标（iBeacon），移动终端周期性扫描"
        "信标信号强度（RSSI），结合三边定位算法与卡尔曼滤波计算位置，并通过地图引擎显示导航"
        "路径。系统含：蓝牙信标、移动终端、定位服务器。效果：定位精度从 10 米提升到 1.5 米，"
        "信标功耗降低 40%。",
        "problem": "提升室内定位精度并降低信标功耗",
        "bg": "室内 GPS 信号弱，导航困难",
        "field": "无线定位",
        "issue": "GPS 在室内失效、定位精度差",
        "method": "蓝牙信标 RSSI 三边定位与卡尔曼滤波",
        "effect": "定位精度提升、功耗下降",
    },
    {
        "id": "C3_文本摘要",
        "invention": "一种基于深度学习的文本摘要生成方法。背景：长文档人工摘要费时，抽取式摘要"
        "信息不连贯。方案：用预训练语言模型编码原文，通过指针生成网络（Pointer-Generator）结合"
        "拷贝机制生成摘要，并用覆盖率机制减少重复。效果：ROUGE-L 从 0.32 提升到 0.41，生成速度"
        "提升 3 倍。",
        "problem": "提升长文档摘要的连贯性与生成效率",
        "bg": "长文档人工摘要费时，抽取式摘要不连贯",
        "field": "自然语言处理",
        "issue": "抽取式摘要信息不连贯、重复",
        "method": "指针生成网络结合拷贝与覆盖率机制",
        "effect": "ROUGE-L 提升、生成提速",
    },
]


def make_input(agent: str, c: dict) -> str:
    inv = c["invention"]
    if agent == "专利技术信息提取智能体":
        return (
            "请从以下实测技术数据中提取结构化字段，只依据输入、不编造，输出合法 JSON"
            f'（含 pubid、技术背景、技术领域、技术问题、技术方法、技术效果）：\n'
            f'[{{"pubid":"CN-DEMO-{c["id"]}","tech_info":"{inv}"}}]'
        )
    if agent == "专利技术方案分析智能体":
        return (
            "请基于以下技术方案完成问题-方案关系分析，输出合法 JSON；本次可不联网检索，"
            f'不能编造输入外特征。\n{{"problem":"{c["problem"]}","cur_solution_arr":['
            f'{{"pubid":"CN-DEMO-{c["id"]}","技术背景":"{c["bg"]}","技术领域":"{c["field"]}",'
            f'"技术问题":"{c["issue"]}","技术方法":"{c["method"]}","技术效果":"{c["effect"]}"}}]}}'
        )
    if agent == "专利背景技术智能体":
        return f"请基于以下发明撰写「背景技术」章节（现有技术及其缺陷，引出本发明的技术问题）。发明内容：{inv}"
    if agent == "专利发明内容智能体":
        return f"请基于以下发明撰写「发明内容」章节（技术问题、技术方案、有益效果，方案要写清步骤与结构特征）。发明内容：{inv}"
    if agent == "专利具体实施方式智能体":
        return f"请基于以下发明撰写「具体实施方式」章节（结合附图描述结构组成与工作流程，含标号）。发明内容：{inv}"
    if agent == "专利权利要求智能体":
        return f"请基于以下发明撰写「权利要求书」（至少 1 条独立权利要求 + 若干从属权利要求，独权要包含必要技术特征）。发明内容：{inv}"
    if agent == "专利说明书摘要智能体":
        return f"请基于以下发明撰写「说明书摘要」（不超过 300 字，概述技术问题、技术方案与有益效果）。发明内容：{inv}"
    if agent == "专利撰写主理人":
        return (
            "你收到一项发明，请规划专利撰写的完整流程，并说明你会如何调度团队成员"
            f"（信息提取、方案分析、背景技术、发明内容、具体实施、权利要求、摘要）来交付一份完整申请文件。发明内容：{inv}"
        )
    raise ValueError(f"未知 agent: {agent}")


def _tools_used(content_blocks: list) -> list[str]:
    names: list[str] = []
    for b in content_blocks or []:
        if isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call"):
            names.append(str(b.get("name") or b.get("tool_name") or ""))
    return [n for n in names if n]


async def run_one(
    client: httpx.AsyncClient,
    headers: dict,
    credential: dict,
    agent_id: str,
    agent_name: str,
    case_id: str,
    input_text: str,
    outdir: Path,
) -> dict:
    created = await client.post(
        f"{BASE}/sessions/",
        headers=headers,
        json={
            "agent_id": agent_id,
            "name": f"demo-{agent_name}-{case_id}",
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
    t0 = time.perf_counter()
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
        (outdir / f"{agent_name}__{case_id}.json").write_text(
            json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {
            "agent": agent_name,
            "case": case_id,
            "seconds": round(time.perf_counter() - t0, 1),
            "running": bool(messages.get("is_running")),
            "chars": len(text),
            "tools": tools,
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

    outdir = Path("/tmp") / f"patent_cases_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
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

        names = [args.only] if args.only else list(dict.fromkeys(
            [
                "专利撰写主理人",
                "专利技术信息提取智能体",
                "专利技术方案分析智能体",
                "专利背景技术智能体",
                "专利发明内容智能体",
                "专利具体实施方式智能体",
                "专利权利要求智能体",
                "专利说明书摘要智能体",
            ]
        ))

        results = []
        for name in names:
            if name not in by_name:
                print(f"跳过（无此 agent）: {name}")
                continue
            for c in CASES:
                r = await run_one(
                    client, headers, credential, by_name[name]["id"], name, c["id"],
                    make_input(name, c), outdir,
                )
                results.append(r)
                print(
                    f"[{r['agent']} | {r['case']}] {r['seconds']}s  chars={r['chars']}  "
                    f"running={r['running']}  tools={r['tools']}"
                )

    print("\n\n===== 速度/效果汇总 =====")
    by_agent: dict[str, list[dict]] = {}
    for r in results:
        by_agent.setdefault(r["agent"], []).append(r)
    print(f"{'agent':<22} {'cases':<6} {'均值s':<8} {'最慢s':<8} {'均值字数':<9} {'超时/未完成'}")
    for name, rs in by_agent.items():
        avg = sum(r["seconds"] for r in rs) / len(rs)
        mx = max(r["seconds"] for r in rs)
        avgc = int(sum(r["chars"] for r in rs) / len(rs))
        bad = sum(1 for r in rs if r["running"])
        print(f"{name:<22} {len(rs):<6} {avg:<8.1f} {mx:<8.1f} {avgc:<9} {bad}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
