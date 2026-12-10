"""生产部署形态 B：AgentScope 官方 agent-service（多租户/多会话）+ Web UI。

- 存储：Redis（docker: agentforge-redis，:6379；AOF 每秒刷盘）
- 消息总线：Redis（事件、任务队列与 SSE 回放日志可跨重启恢复）
- 知识库向量：Qdrant 本地持久化（默认 data/qdrant，可用环境变量覆盖）
- MCP：不在工作区默认注入任何 MCP；需要时在 UI 的「MCP」页显式添加
- Web UI：官方 examples/web_ui 构建产物挂载在同源 "/"（零配置，访问 :30000 即用）
- 用户管理：文件驱动（data/users/<用户名>.txt = 明文密码）+ Redis 会话 +
  ASGI 鉴权中间件（未登录 401/302 /login，伪造 X-User-ID 无效）
- 提示词模板：prompt_templates/*.yaml，创建 Agent 时可选（/prompt-templates）

启动前置：Redis 运行中。容器必须带 AOF 启动（2026-09-07 宿主机异常重启曾丢
41 分钟数据——RDB 快照窗口太长，「机械控制实验室」智能体因此丢失）：
  docker run -d --name agentforge-redis --restart unless-stopped \\
    -p 6379:6379 -v <redis数据卷>:/data \\
    redis:7 --appendonly yes --appendfsync everysec
模型凭据在 UI 的「凭据」页配置（豆包 = OpenAI 兼容：ARK key + base_url + 模型名）。
"""

import os
import sys
from pathlib import Path

import uvicorn
from fastapi.middleware import Middleware
from fastapi.middleware.cors import CORSMiddleware

# 以 `python agent_service_app.py` 直接启动时，本模块名是 __main__；
# app/ 子模块（team_archive._call_official、agent_share_mcp._official 等）
# 在请求期 `from agent_service_app import _official_app` 会重新执行本文件，
# 创建第二个 create_app() 实例——其 lifespan 从未运行，
# resource_access_service / chat_service 等生命周期属性缺失，
# save-version / freeze / publish 等内部调用官方端点的路由全部 500
# （2026-12-02 线上实锤：AttributeError: 'State' object has no
# attribute 'resource_access_service'）。把当前模块对象注册进
# sys.modules["agent_service_app"]，后续导入直接复用本实例；
# setdefault 保证作为 agent_service_app 被正常导入时行为不变。
sys.modules.setdefault("agent_service_app", sys.modules[__name__])

from agentscope.app import create_app
from agentscope.app.hub import GitHubMCPHub
from agentscope.app.message_bus import RedisMessageBus
from agentscope.app.rag.knowledge_base_manager import CollectionPerKbManager
from agentscope.app.storage import RedisStorage
from agentscope.rag import ApproxTokenChunker, QdrantStore
from fastapi import Request, Response
from fastapi.responses import HTMLResponse

from app.agent_share import (
    AgentShareDeleteCleanupMiddleware,
    RedisAgentSharePolicy,
    agent_share_router,
    reconcile_agent_share_delete_pending,
)
from app.agent_share_mcp import agent_share_mcp_router
from app.agent_share_chat import agent_share_chat_router
from app.agent_capabilities import (
    agent_capabilities_router,
    init_agent_capabilities,
)
from app.agent_skills import (
    agent_skills_router,
    init_agent_skills,
    patch_runtime_patent_skills,
)
from app.agent_type import AgentTypeMiddleware
from app.agent_group import AgentGroupMiddleware, agent_group_router
from app.account_workspace import AccountWorkspaceManager
from app.agent_version import AgentVersionMiddleware, agent_version_router
from app.auth import (
    AuthMiddleware,
    _LOGIN_HTML,
    auth_router,
    register_login_hook,
)
from app.ark_credential import ArkCredential, sync_ark_models
from app.chat_error_diagnostics import patch_chat_setup_diagnostics
from app.context_policy import ContextPolicyAgent
from app.delivery_contracts import (
    patch_json_contract_agent,
    patch_json_contract_storage,
)
from app.model_call_metrics import patch_ark_call_metrics
from app.model_error_diagnostics import patch_ark_model_diagnostics
from app.observability import (
    ObservabilityASGIMiddleware,
    patch_runtime_observability,
    setup_observability,
)
from app.knowledge_persistence import reconcile_knowledge_collections
from app.leader_team import LeaderTeamMiddleware, leader_team_router
from app.local_skill_hub import LocalSkillHub
from app.prompt_templates import (
    PromptTemplateSchemaMiddleware,
    prompt_templates_router,
)
from app.spa_static import SPAStaticFiles
from app.session_flow import session_flow_router
from app.session_defaults import patch_session_defaults
from app.skill_solidify import make_solidify_factory, patch_runtime_sop
from app.team_fork import team_fork_router
from app.tool_policy import patch_tool_policy
from app.startup_hook import StartupHook
from app.team_archive import team_archive_router
from app.team_preserve import patch_team_protection, team_history_router
from app.usage_metering import backfill_usage, patch_usage_metering, usage_router
from app.patent_observations import (
    backfill_patent_observations,
    patch_patent_observations,
    patent_observations_router,
)
from app.workspace_boundary import (
    WorkspaceBoundaryMiddleware,
    patch_chat_first_workspace_instructions,
)
from app.workspace_projects import workspace_project_router

BASE_DIR = Path(__file__).resolve().parent

redis_host = os.environ.get("AGENTFORGE_REDIS_HOST", "localhost")
redis_port = int(os.environ.get("AGENTFORGE_REDIS_PORT", "6379"))

storage = RedisStorage(host=redis_host, port=redis_port)
vector_store = QdrantStore(path=os.environ.get(
    "AGENTFORGE_QDRANT_PATH", str(BASE_DIR / "data" / "qdrant"),
))

# 技能固化（SolidifySkill）：所有 agent 的 toolkit 都带上——任务交付后
# "自我整理/抽象/工具化"的固定环节工具化，走官方 skills 分区链路
# （workspace_manager 官方单例，create_app 返回后注入工厂）
_solidify_factory = make_solidify_factory(storage)

# 普通对话拥有随会话删除的临时空间；显式项目空间长期保留。
patch_chat_first_workspace_instructions()
patch_session_defaults()
patch_chat_setup_diagnostics()
patch_ark_model_diagnostics()
patch_ark_call_metrics()
patch_tool_policy()

# 运行时 patch 链（必须在 create_app **之前**）：ChatService.__init__ 的
# ``self._agent_cls = custom_agent_cls or Agent`` 在构造时固化类引用，
# create_app 之后再 patch ``_chat.Agent`` 不会被使用（2026-11-11 排查：
# Jaeger 只有 HTTP span、LLM 指标为空、SOP 注入同样失效的根因）。
# 各运行时包装正交、可任意顺序组合；未启用观测时原样透传 ContextPolicyAgent。
setup_observability(
    os.environ.get("AGENTFORGE_OTLP_TRACES_ENDPOINT", ""),
    os.environ.get("AGENTFORGE_OTLP_METRICS_ENDPOINT", ""),
)
_runtime_agent_cls = patch_runtime_sop(ContextPolicyAgent)
_runtime_agent_cls = patch_json_contract_agent(_runtime_agent_cls)
_runtime_agent_cls = patch_runtime_patent_skills(_runtime_agent_cls)
_runtime_agent_cls = patch_runtime_observability(_runtime_agent_cls)


async def _refresh_ark_on_login(username: str) -> None:
    """Refresh ARK model cards using the account's current credential."""
    records = await storage.list_credentials(username)
    for record in records:
        if record.data.get("type") != "ark_credential":
            continue
        api_key = record.data.get("api_key")
        if isinstance(api_key, str) and api_key:
            await sync_ark_models(api_key)
            return


register_login_hook(_refresh_ark_on_login)

app = create_app(
    storage=storage,
    message_bus=RedisMessageBus(host=redis_host, port=redis_port),
    workspace_manager=AccountWorkspaceManager(
        basedir=str(BASE_DIR / "data" / "workspaces"),
        # 专利写作技能包（patent_skills/）作为全局技能种子：每个 agent
        # 首次装配技能分区时自动获得这 13 个 SKILL.md，经 skill_viewer
        # 渐进式读全文（仅 name/description 注入 <agent-skills>，不占
        # 过多上下文）。分配关系由 app/agent_skills.py 按 agent 名维护。
        skill_paths=sorted(
            str(p) for p in (BASE_DIR / "patent_skills").iterdir() if p.is_dir()
        ),
    ),
    knowledge_base_manager=CollectionPerKbManager(
        storage=storage,
        vector_store=vector_store,
    ),
    knowledge_chunkers=[ApproxTokenChunker],
    mcp_hubs=[GitHubMCPHub()],
    # 本地技能中心：skill_registry/ 目录（专利检索、智能写作），
    # 技能中心页安装 → 会话工作区装配 SKILL.md 全自动可用
    skill_hubs=[LocalSkillHub(BASE_DIR / "skill_registry")],
    # 跨账号共享（2026-09-07）：Redis 授权记录驱动官方 ResourceAccess
    # 链路——列表合并/只读 403/会话聊天 resolve_agent 全自动生效
    resource_access_policy=RedisAgentSharePolicy(storage),
    extra_middlewares=[
        Middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        ),
    ],
    extra_credentials=[ArkCredential],
    # 全局工具：SolidifySkill（技能固化，官方扩展点——每次会话组装
    # toolkit 时工厂产出实例，workspace_manager 见下方注入）
    extra_agent_tools=_solidify_factory,
    custom_agent_cls=_runtime_agent_cls,
)

# 官方 app 原始引用：team_archive 等叠加层进程内调用官方端点用
# （不带我们的中间件包装，避免循环鉴权；身份走 X-User-ID 头）
_official_app = app

# 官方健康检查把 X-User-ID 设为必填依赖，匿名探活会得到 422。
# 保留原组件检查，只移除这个与平台鉴权重复的依赖。
app.router.routes[:] = [
    route for route in app.router.routes if getattr(route, "path", "") != "/health"
]
for included in app.router.routes:
    original_router = getattr(included, "original_router", None)
    if original_router is not None:
        original_router.routes[:] = [
            route for route in original_router.routes
            if getattr(route, "path", "") != "/health"
        ]


@app.get("/health", include_in_schema=False)
async def health_check(request: Request, response: Response):
    from agentscope.app._router._health import get_health

    return await get_health(request, response, "health-probe")


# 技能固化工厂注入官方 workspace_manager（create_app 内建单例，
# 含缓存与生命周期；工厂在会话聊天时才被调用，届时必已注入）
_solidify_factory.services["workspace_manager"] = app.state.workspace_manager

# 用户管理：认证 API + 登录页（在静态挂载之前注册，确保路由优先匹配）
app.include_router(auth_router)

# 主理人预置团队：member 推荐 API（中间件见下方包装链）
app.include_router(leader_team_router)

# 小A 分组：分组 CRUD / 排序 / 移动 API（中间件见下方包装链）
app.include_router(agent_group_router)

# 团队封档：归档草稿/确认/列表 API
app.include_router(team_archive_router)

# 团队软解散（保留成员/会话培养资产）+ 团队历史查询 API
patch_team_protection()
app.include_router(team_history_router)

# Token 用量计量：实时钩子 + 查询 API（存量回填在 startup hook）
patch_usage_metering(storage)
app.include_router(usage_router)

# agent 版本封板：freeze/unfreeze/save-version/restore API
app.include_router(agent_version_router)

# 智能体共享管理：发布/取消/我的发布列表 API（策略已注入 create_app）
app.include_router(agent_share_router)
app.include_router(agent_share_mcp_router)
# 发布物公开对话直调（cURL/SSE）：POST /agent-share/chat/{id} + config
app.include_router(agent_share_chat_router)
init_agent_capabilities(storage)
app.include_router(agent_capabilities_router)
init_agent_skills(storage)
app.include_router(agent_skills_router)
app.include_router(patent_observations_router)

# 会话流程控制：任意位置重新对话（truncate）/ 流程重启（restart）/
# 团队暂停继续（team-flow pause/resume）/ 截断归档查询（2026-09-08 v3）
app.include_router(session_flow_router)
app.include_router(workspace_project_router)

# 工作流节点级分支：fork 新会话保留旧结果、团队调度权移交（2026-09-08）
app.include_router(team_fork_router)

# 会话运行安全补丁：迟到确认、重复消息、暂停穿透、停靠状态误唤醒与
# 成员失败通知重复推送
from app.chat_safety import patch_chat_safety  # noqa: E402

patch_chat_safety()
patch_json_contract_storage(storage)
patch_patent_observations(storage)

# 运行时技能沉淀 SOP 注入 + OpenTelemetry 可观测中间件：已在 create_app
# 之前的 _runtime_agent_cls 包装链完成（见上方 patch 链注释；create_app
# 之后再 patch _chat.Agent 无效）

# 提示词模板：列表 API + 注入 /agent/schema/v2（前端据此渲染模板下拉）
app.include_router(prompt_templates_router)

# MCP 工具清单查看：点开「我的 MCP」看内部工具/参数（GET /mcp-tools/{id}）
from app.mcp_tools import init_mcp_tools, mcp_tools_router  # noqa: E402

init_mcp_tools(storage)
app.include_router(mcp_tools_router)


def _start_ark_heartbeat() -> None:
    """lifespan startup 完成后启动 ARK 模型心跳（见 app/startup_hook.py）。"""
    import asyncio

    from app.ark_credential import start_heartbeat

    start_heartbeat()
    # 存量回填与删除 pending 恢复均后台执行，不阻塞启动
    loop = asyncio.get_running_loop()
    loop.create_task(backfill_usage(storage))
    loop.create_task(backfill_patent_observations(storage))
    loop.create_task(reconcile_agent_share_delete_pending(storage))
    loop.create_task(reconcile_knowledge_collections(
        storage, vector_store, _official_app.state.message_bus,
    ))


def _StartupHook(inner):
    return StartupHook(inner, _start_ark_heartbeat)


@app.get("/login", include_in_schema=False)
async def login_page() -> HTMLResponse:
    return HTMLResponse(_LOGIN_HTML)


# 官方 Web UI 构建产物（scripts/build_webui.sh 生成），同源挂载免配置。
# SPAStaticFiles：深链接（如 /chat/<agent>/<session>）刷新时回退 index.html，
# 由前端路由接管，不再 404。
_web_dir = BASE_DIR / "webui"
if (_web_dir / "index.html").exists():
    app.mount(
        "/",
        SPAStaticFiles(directory=str(_web_dir), html=True),
        name="webui",
    )

# 最外层：鉴权中间件（cookie 会话 → 身份注入；未登录 401 / 页面 302 /login）
#         + 提示词模板/agent_type 注入 /agent/schema/v2
#         + agent 版本封板（冻结中 PATCH 403 拦截、GET 注入 version 状态；
#           放最外层保证冻结拦截先于 agent_type/leader_team 处理，零副作用）
#         + agent 本体删除成功后清理共享授权与版本化发布索引
#         + agent_type 叠加（POST/PATCH 捕获、GET 注入、DELETE 清理）
#         + leader 预置团队叠加（team_members 捕获/提示词注入/GET 注入）
#         + startup 钩子（lifespan 完成后启动 ARK 模型心跳）
from app.spa_static import SPAPageFallbackMiddleware  # noqa: E402

# SPAPageFallbackMiddleware（鉴权内层）：浏览器刷新 /mcp、/skill 等与
# API 路径冲突的前端页面时返回 index.html 而不是 JSON；未登录仍先跳 /login
app = _StartupHook(
    # HTTP 入口可观测（最外层）：全请求 server span + RED 指标，
    # 未启用时直接透传
    ObservabilityASGIMiddleware(
        AuthMiddleware(
            WorkspaceBoundaryMiddleware(
                SPAPageFallbackMiddleware(
                    PromptTemplateSchemaMiddleware(
                        AgentVersionMiddleware(
                            AgentShareDeleteCleanupMiddleware(
                                LeaderTeamMiddleware(AgentTypeMiddleware(AgentGroupMiddleware(app))),
                                storage,
                            ),
                        ),
                    ),
                    index_path=str(_web_dir / "index.html"),
                ),
                # WorkspaceService is attached by AgentScope's lifespan, after
                # this middleware stack is constructed. Resolve it per request.
                lambda: _official_app.state.workspace_service,
            ),
        ),
    ),
)

if __name__ == "__main__":
    # 端口从环境变量读取（.env AGENTFORGE_SVC_PORT），默认 30000（对外开放段）
    port = int(os.environ.get("AGENTFORGE_SVC_PORT", "30000"))
    # 直接传 app，避免以脚本启动时 uvicorn 再导入一次本模块。重复导入会
    # 注册两套登录钩子，其中 __main__ 那套 storage 未进入 lifespan，导致
    # 登录刷新模型时报 ``RedisStorage._client is None``。
    uvicorn.run(app, host="0.0.0.0", port=port, reload=False)
