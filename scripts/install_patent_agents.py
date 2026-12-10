"""Install or refresh maintained patent agents with explicit leader/member types."""

import argparse
import asyncio
from datetime import datetime
from pathlib import Path
import sys

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agentscope.agent import ContextConfig, ReActConfig
from agentscope.app.storage import RedisStorage
from agentscope.app.storage._model import AgentData, AgentRecord

from app.agent_type import AgentTypeStore, LEADER, MEMBER
from app.prompt_templates import list_prompt_templates


PATENT_AGENT_NAMES = (
    "专利撰写主理人",
    "专利说明书摘要智能体",
    "专利权利要求智能体",
    "专利背景技术智能体",
    "专利发明内容智能体",
    "专利具体实施方式智能体",
    "专利技术信息提取智能体",
    "专利技术方案分析智能体",
    "专利划界检索智能体",
    "专利差异化独权骨架智能体",
    "专利上位概括智能体",
    "专利方案融合评估智能体",
    "专利方案润色智能体",
    "专利参考文献校对智能体",
    "专利公式图表智能体",
    "专利AI去除智能体",
)

# 历史遗留：背景技术 + 发明内容曾合并为一个 agent（「专利背景与发明内容
# 智能体」）。拆分回两个独立小A 后，该合并 agent 应被删除。
DEPRECATED_PATENT_AGENT_NAMES = ("专利背景与发明内容智能体",)
PATENT_REACT_LIMITS = {
    "专利上位概括智能体": 20,
    "专利公式图表智能体": 20,
    "专利背景技术智能体": 20,
    "专利具体实施方式智能体": 20,
    "专利AI去除智能体": 20,
    "专利差异化独权骨架智能体": 12,
}

USERS_DIR = BASE_DIR / "data" / "users"


def _max_iters(name: str) -> int:
    return PATENT_REACT_LIMITS.get(name, ReActConfig().max_iters)


def _agent_type(name: str) -> str:
    return LEADER if name == "专利撰写主理人" else MEMBER


def _templates() -> dict[str, str]:
    all_templates = {item["name"]: item["content"] for item in list_prompt_templates()}
    missing = [name for name in PATENT_AGENT_NAMES if name not in all_templates]
    if missing:
        raise RuntimeError(f"缺少专利智能体模板: {', '.join(missing)}")
    return {name: all_templates[name] for name in PATENT_AGENT_NAMES}


async def install(users: list[str], host: str, port: int, dry_run: bool) -> int:
    templates = _templates()
    missing_users = [user for user in users if not (USERS_DIR / f"{user}.txt").is_file()]
    if missing_users:
        print(f"账号不存在，已跳过: {', '.join(missing_users)}")
    valid_users = [user for user in users if user not in missing_users]
    async with RedisStorage(host=host, port=port) as storage:
        for user in valid_users:
            existing = {record.data.name: record for record in await storage.list_agents(user)}
            agent_types = AgentTypeStore()
            created = updated = unchanged = 0
            for name, prompt in templates.items():
                record = existing.get(name)
                if record is None:
                    created += 1
                    if not dry_run:
                        data = AgentData(
                            name=name,
                            system_prompt=prompt,
                            context_config=ContextConfig(),
                            react_config=ReActConfig(max_iters=_max_iters(name)),
                        )
                        record = AgentRecord(user_id=user, data=data)
                        await storage.upsert_agent(user, record)
                        existing[name] = record
                elif (
                    record.data.system_prompt != prompt
                    or record.data.react_config.max_iters != _max_iters(name)
                ):
                    updated += 1
                    if not dry_run:
                        react_config = record.data.react_config.model_copy(
                            update={"max_iters": _max_iters(name)},
                        )
                        data = record.data.model_copy(update={
                            "system_prompt": prompt,
                            "react_config": react_config,
                        })
                        refreshed = record.model_copy(update={"data": data, "updated_at": datetime.now()})
                        await storage.upsert_agent(user, refreshed)
                        existing[name] = refreshed
                else:
                    unchanged += 1
                if not dry_run and existing.get(name) is not None:
                    agent_types.set(existing[name].id, _agent_type(name))
            mode = "预演" if dry_run else "完成"
            print(f"{user}: {mode}，新增 {created}，更新 {updated}，未变化 {unchanged}")
            for deprecated_name in DEPRECATED_PATENT_AGENT_NAMES:
                record = existing.get(deprecated_name)
                if record is not None:
                    if not dry_run:
                        await storage.delete_agent(user, record.id)
                    print(f"{user}: 删除已拆分的旧 agent「{deprecated_name}」")
    return 1 if missing_users else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("users", nargs="+", help="目标账号")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=6379)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return asyncio.run(install(args.users, args.host, args.port, args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
