"""Run retained multi-agent effect cases for wangnan; never delete case sessions."""

import asyncio
import json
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
from docx import Document
from PIL import Image

from app.account_workspace import AccountWorkspaceManager

BASE = "http://127.0.0.1:30000"
USER = "wangnan"
MODEL = "doubao-seed-2-1-turbo-260628"
OUT = Path("feedback/validation")

CASES = [
    {
        "id": "case1_education",
        "title": "教育游戏设计",
        "figure_count": 9,
        "figure_requirement": "必须生成9幅图：1方法流程（含侧栏记录和可选回退）；2虚拟环境三种生成分支；3机构游戏与六艺游戏分类组织；4FOP功能语义知识图谱（功能/对象/属性/知识点节点）；5FOPNet功效分析模型分层结构；6变化结果与知识点或机构关联的四层推理；7学习活动与评估流程（含回退）；8教育游戏设计装置（800-807，主要模块实线、可选模块虚线）；9电子设备总线（900-907）。",
        "input": """发明名称：一种教育游戏设计方法、装置、电子设备及存储介质。
方法步骤：S101生成虚拟时空环境；S102在虚拟时空环境中配置机构游戏或六艺游戏，并按照分类规则组织；S103对机构发展变化或六艺内容发展变化进行功效分析，得到变化分析结果；S104将变化分析结果关联至学科知识点或机构，开展学习活动、输出成果并评估。
虚拟环境有三种生成方式：读取已有三维场景模型并调整；根据时间/空间参数筛选模板并实例化；通过图像、位置或姿态传感器采集现实场景并融合渲染。
分类规则包括行业分类（农业、手工业、商业、教育、军事、医药、文化艺术）与机构分类（官府、民间、教育、生产、商贸、文化机构）；一个内容对象可有多个标签，并据此组织基础认知、应用实践、综合创新三个层级。
FOP功能语义知识图谱包括功能节点（知识传授、数学教育、人才选拔、文化传播）、对象节点（国子监、算经十书、纺织作坊、虚拟人物/产品）、属性节点（规模、功能、结构、时间、空间）和学科知识点节点；支持功能-对象、功能-属性、功能-功能、功能-知识点、功能-功效关系。
FOPNet包括输入层、特征提取层、图谱推理层和输出层。输入包括对象标识、属性类型、变化值、时间戳；特征提取包括属性变化编码、对象-功能激活、功能特征聚合；推理包括变化传播和功效关联；输出包括变化类型、幅度评分、趋势、关联知识点和功效评估。
变化结果用于四层推理：功能节点激活、功能网络传播、功能-知识点推理、知识点分类聚合，并保存关联记录与推理路径。
学习活动包括模板检索与实例化、执行记录、成果关联输出、按知识点/机构/活动分组评估、即时反馈与后续调整；无有效数据时不能直接记零分。
装置包括环境生成801、游戏配置802、功效分析803、学习评估804，可选用户适配805、任务链管理806、反馈奖励807。
电子设备包括处理器901、存储器902、通信总线903、通信接口904、输入设备905、输出设备906、传感器组件907。""",
    },
    {
        "id": "case2_tool_wear",
        "title": "数控机床刀具磨损监测与补偿",
        "figure_count": 5,
        "figure_requirement": "必须生成5幅图：1磨损监测与补偿方法流程；2机床-传感器-边缘控制器-数控系统结构；3多源信号采集与特征提取分支；4磨损判定、寿命预测、补偿反馈闭环（含虚线回退）；5电子设备与传感器安装结构。",
        "input": """发明名称：一种数控机床刀具磨损监测与补偿方法、装置及电子设备。
采集主轴振动、主轴电流、切削声发射、进给位移和加工批次信息；采样记录带有机床、刀具、工件材料和加工工序标识。对多源信号执行去噪、时间对齐、滑动窗分割，提取均值、方差、峰值因子、频带能量和刀具啮合频率特征。
依据加工批次建立初始健康基线，融合规则阈值与磨损评估模型，输出磨损等级、置信度和剩余寿命区间；样本不足时保留区间和降级原因，不输出确定寿命点值。
当磨损等级达到补偿条件时，根据刀具编号、当前工序和磨损量生成进给速度、主轴转速或刀具半径补偿参数，经安全限幅后下发数控系统；采集实际加工质量与后续信号修正补偿，出现振动超限或置信度不足时停止自动补偿并报警。
装置包括多源采集、信号处理、磨损评估、补偿决策、安全校验、反馈更新模块；电子设备包括处理器、存储器、通信总线、振动/电流/声发射传感器、显示与报警接口、数控系统通信接口。""",
    },
    {
        "id": "case3_fault_prediction",
        "title": "工业设备故障预测",
        "figure_count": 4,
        "figure_requirement": "必须生成4幅图：1多源工业设备故障预测总体数据流；2训练与离线评估流程（数据版本、时间切分、指标复核）；3在线推理分支、异常解释与反馈闭环；4系统模块与电子设备架构。",
        "input": """发明名称：一种基于多源时序数据的工业设备故障预测方法、系统及电子设备。
采集设备振动、温度、压力、转速、控制系统告警和维护记录，为记录附加设备、测点、工况和时间标识；按统一时钟对齐并执行缺失标记、异常值处理和工况归一化。
训练阶段按设备和时间顺序切分训练、验证和测试数据，保存数据版本、特征版本和模型版本；利用卷积特征与工况注意力得到设备状态表示，输出故障类别、发生概率、提前量和关联测点证据。不得随机打散时间序列造成数据泄漏。
在线阶段当输入完整时输出故障概率及主要证据，当数据缺失或工况偏移超过阈值时进入降级分支，输出待复核状态并限制自动联动；将人工复核结果、实际维修结果和后续状态回流用于周期性评估与模型更新。
系统包括数据接入、质量检测、特征管理、训练评估、在线推理、解释反馈和版本治理模块；电子设备包括处理器、存储器、工业通信接口、传感器网关和报警输出接口。""",
    },
]

STAGES = [
    ("专利权利要求智能体", "01权利要求", "01_权利要求书.md"),
    ("专利上位概括智能体", "02上位映射", "02_上位映射.md"),
    ("专利具体实施方式智能体", "03具体实施", "03_具体实施方式.md"),
    ("专利AI去除智能体", "04AI去除", "04_去AI化.md"),
    ("专利公式图表智能体", "05附图DOCX", None),
    ("专利说明书摘要智能体", "06说明书摘要", "06_说明书摘要.md"),
]


def prompt_for(case, stage_index, output_name):
    base = f"读取当前项目工作区中的 case_input.md 以及已有上游文件，完成 {case['title']} 的当前阶段。所有产物写入 outputs/{case['id']}，不得组队或创建任务清单。"
    if stage_index == 0:
        return base + f"起草完整权利要求书，保存为 {output_name}。"
    if stage_index == 1:
        return base + f"依据权利要求和交底，形成区别特征上位映射、等同替代与兜底清单，保存为 {output_name}；不要重复检索循环。"
    if stage_index == 2:
        return base + f"撰写可支持权利要求和附图的完整具体实施方式，按实施例组织并明确标号，保存为 {output_name}。"
    if stage_index == 3:
        return base + f"对具体实施方式做专利语言清理，保留技术事实和标号，保存为 {output_name}。"
    if stage_index == 4:
        return base + f"调用 render_patent_figures 和 build_patent_docx，{case['figure_requirement']} case_name 使用 {case['id']}。复杂结构必须使用 nodes/edges，不得只给 steps。以 04_去AI化.md 为源文档生成 {case['id']}_含附图.docx，附图按实施例插入。"
    return base + f"撰写不超过300字说明书摘要并指定摘要附图，读取 figure_manifest.json 保持一致，保存为 {output_name}。"


async def run_stage(client, headers, agents, credential, case, stage_index, recovery=False):
    agent_name, stage_name, output_name = STAGES[stage_index]
    agent_id = agents[agent_name]
    started = time.perf_counter()
    created = await client.post(BASE + "/sessions/", headers=headers, json={
        "agent_id": agent_id,
        "name": f"{case['id']}-{stage_name}{'-修复' if recovery else ''}",
        "workspace_id": f"project_{case['id']}",
        "chat_model_config": {
            "type": "ark_credential",
            "credential_id": credential["id"],
            "model": MODEL,
            "parameters": {"temperature": 0.2},
        },
    })
    assert created.status_code == 201, created.text
    session_id = created.json()["session_id"]
    result = {"stage": stage_name, "agent": agent_name, "session_id": session_id, "passed": False}
    try:
        triggered = await client.post(BASE + "/chat/", headers=headers, json={
            "agent_id": agent_id,
            "session_id": session_id,
            "input": {"role": "user", "name": "user", "content": [{"type": "text", "text": prompt_for(case, stage_index, output_name)}]},
        })
        assert triggered.status_code == 200, triggered.text
        messages = {}
        while time.perf_counter() - started < 600:
            await asyncio.sleep(5)
            response = await client.get(
                BASE + f"/sessions/{session_id}/messages",
                headers=headers,
                params={"agent_id": agent_id, "limit": 50},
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
        result.update({
            "seconds": round(time.perf_counter() - started, 1),
            "running": bool(messages.get("is_running")),
            "finished_reason": last.get("finished_reason"),
            "usage": last.get("usage") or {},
            "tools": dict(tools),
            "errors": errors,
            "text_tail": "\n".join(text)[-800:],
            "output": f"outputs/{case['id']}/{output_name}" if output_name else None,
        })
        result["passed"] = not result["running"] and not errors and result["finished_reason"] == "completed"
    except Exception as exc:
        result["seconds"] = round(time.perf_counter() - started, 1)
        result["exception"] = f"{type(exc).__name__}: {exc}"
    return result


def validate_case(case, workdir):
    root = workdir / "outputs" / case["id"]
    required = [root / name for _, name, output in STAGES if output for name in [output]]
    checks = {
        "stage_files": all(path.is_file() and path.stat().st_size > 100 for path in required),
    }
    manifest_path = root / "figure_manifest.json"
    checks["manifest_exists"] = manifest_path.is_file()
    if not checks["manifest_exists"]:
        return {"passed": False, "checks": checks}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    figures = manifest.get("figures") or []
    checks["figure_count"] = len(figures) == case["figure_count"]
    checks["figure_numbers"] = [figure["number"] for figure in figures] == list(range(1, case["figure_count"] + 1))
    checks["editable_sources"] = all((workdir / figure[key]).is_file() for figure in figures for key in ("svg", "mmd"))
    checks["complex_nodes"] = all(figure.get("nodes") for figure in figures)
    checks["nonempty_png"] = True
    for figure in figures:
        with Image.open(workdir / figure["png"]) as image:
            if image.width < 1200 or image.info.get("dpi", (0, 0))[0] < 299:
                checks["nonempty_png"] = False
    docx_path = root / f"{case['id']}_含附图.docx"
    checks["docx_exists"] = docx_path.is_file()
    if checks["docx_exists"]:
        document = Document(docx_path)
        checks["docx_media_count"] = len(document.inline_shapes) == case["figure_count"]
        checks["docx_source_index"] = any("附图与可编辑源文件索引" in p.text for p in document.paragraphs)
    return {"passed": all(checks.values()), "checks": checks}


async def main():
    token = secrets.token_urlsafe(32)
    store = redis.Redis(host="localhost", port=6379, decode_responses=True)
    await store.set("agentforge:sess:" + token, USER, ex=6 * 3600)
    report = {"passed": True, "cases": []}
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            client.cookies.set("agentforge_session", token)
            headers = {"X-User-ID": USER}
            response = await client.get(BASE + "/agent/", headers=headers)
            response.raise_for_status()
            records = response.json()
            if isinstance(records, dict):
                records = records.get("agents", records.get("items", []))
            agents = {record["data"]["name"]: record["id"] for record in records}
            response = await client.get(BASE + "/credential/", headers=headers)
            response.raise_for_status()
            credentials = response.json()
            if isinstance(credentials, dict):
                credentials = credentials.get("credentials", credentials.get("items", []))
            credential = next(item for item in credentials if item["data"]["type"] == "ark_credential")
            for case in CASES:
                print(f"START {case['id']}", flush=True)
                workdir = Path(AccountWorkspaceManager("data/workspaces").workdir_for(USER, f"project_{case['id']}"))
                workdir.mkdir(parents=True, exist_ok=True)
                (workdir / "case_input.md").write_text(case["input"], encoding="utf-8")
                case_result = {"id": case["id"], "workdir": str(workdir), "stages": []}
                for index in range(len(STAGES)):
                    stage = await run_stage(client, headers, agents, credential, case, index)
                    case_result["stages"].append(stage)
                    print(json.dumps({"case": case["id"], **stage}, ensure_ascii=False), flush=True)
                    if not stage["passed"]:
                        break
                case_result["validation"] = validate_case(case, workdir)
                case_result["passed"] = len(case_result["stages"]) == len(STAGES) and case_result["validation"]["passed"]
                case_result["seconds"] = round(sum(stage["seconds"] for stage in case_result["stages"]), 1)
                case_result["usage"] = {
                    key: sum(stage["usage"].get(key, 0) for stage in case_result["stages"])
                    for key in ("input_tokens", "output_tokens", "cache_input_tokens")
                }
                case_result["passed"] = case_result["passed"] and case_result["validation"]["passed"]
                report["cases"].append(case_result)
                report["passed"] = report["passed"] and case_result["passed"]
                (OUT / "effect_cases_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        await store.delete("agentforge:sess:" + token)
        await store.aclose()
    (OUT / "effect_cases_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
