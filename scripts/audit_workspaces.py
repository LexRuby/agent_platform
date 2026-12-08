"""Read-only audit of account workspace references and disk usage.

No document contents are read and no files or directories are deleted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from agentscope.app.storage import RedisStorage
from agentscope.app.storage._utils import _ensure_team_members

from app.account_workspace import AccountWorkspaceManager, _safe_component


def _stats(path: Path) -> dict[str, Any]:
    files = 0
    bytes_used = 0
    latest = path.stat().st_mtime
    for root, dirs, names in os.walk(path, followlinks=False):
        dirs[:] = [name for name in dirs if not (Path(root) / name).is_symlink()]
        for name in names:
            item = Path(root) / name
            if item.is_symlink() or not item.is_file():
                continue
            stat = item.stat()
            files += 1
            bytes_used += stat.st_size
            latest = max(latest, stat.st_mtime)
    return {
        "files": files,
        "bytes": bytes_used,
        "modified_at": datetime.fromtimestamp(latest, timezone.utc).isoformat(),
    }


async def _references(storage: Any, user_id: str) -> dict[str, list[str]]:
    agent_ids = {agent.id for agent in await storage.list_agents(user_id)}
    for team in await storage.list_teams(user_id):
        members = await _ensure_team_members(storage, user_id, team)
        agent_ids.update(member.agent_id for member in members)
    references: dict[str, list[str]] = {}
    for agent_id in sorted(agent_ids):
        for session in await storage.list_sessions(user_id, agent_id):
            workspace_id = session.config.workspace_id
            references.setdefault(workspace_id, []).append(session.id)
    return references


def _entry(
    *,
    user_id: str,
    kind: str,
    path: Path,
    basedir: Path,
    workspace_id: str | None,
    session_count: int,
) -> dict[str, Any]:
    referenced = workspace_id is not None
    return {
        "user_id": user_id,
        "kind": kind,
        "directory": str(path.relative_to(basedir)),
        "workspace_id": workspace_id,
        "referenced": referenced,
        "session_count": session_count,
        "cleanup_candidate": kind == "conversations" and not referenced,
        "retained_project": kind == "projects" and not referenced,
        **_stats(path),
    }


async def audit_workspaces(
    storage: Any,
    *,
    basedir: Path,
    users_dir: Path,
    only_user: str | None = None,
) -> dict[str, Any]:
    manager = AccountWorkspaceManager(str(basedir))
    users = sorted(
        path.stem for path in users_dir.glob("*.txt")
        if only_user is None or path.stem == only_user
    )
    if only_user is not None and not users:
        raise ValueError(f"账号不存在: {only_user}")

    entries = []
    for user_id in users:
        references = await _references(storage, user_id)
        expected: dict[Path, tuple[str, int]] = {}
        for workspace_id, session_ids in references.items():
            path = Path(manager.workdir_for(user_id, workspace_id)).resolve()
            expected[path] = (workspace_id, len(session_ids))
        for kind in ("conversations", "projects"):
            root = basedir / _safe_component(user_id) / kind
            for path in sorted(root.iterdir() if root.is_dir() else []):
                if not path.is_dir() or path.is_symlink():
                    continue
                resolved = path.resolve()
                workspace_id, session_count = expected.get(resolved, (None, 0))
                entries.append(_entry(
                    user_id=user_id,
                    kind=kind,
                    path=path,
                    basedir=basedir,
                    workspace_id=workspace_id,
                    session_count=session_count,
                ))

    unknown = []
    for account in sorted(basedir.iterdir() if basedir.is_dir() else []):
        if not account.is_dir() or account.name in {
            _safe_component(user) for user in users
        }:
            continue
        if account.name in {"projects", "conversations"}:
            continue
        unknown.append({
            "directory": account.name,
            **_stats(account),
        })

    candidates = [entry for entry in entries if entry["cleanup_candidate"]]
    retained_projects = [entry for entry in entries if entry["retained_project"]]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only",
        "basedir": str(basedir),
        "summary": {
            "users": len(users),
            "referenced_workspaces": sum(entry["referenced"] for entry in entries),
            "orphan_conversations": len(candidates),
            "orphan_conversation_bytes": sum(entry["bytes"] for entry in candidates),
            "unreferenced_projects_retained": len(retained_projects),
            "unreferenced_project_bytes": sum(entry["bytes"] for entry in retained_projects),
            "unknown_account_directories": len(unknown),
            "unknown_account_bytes": sum(entry["bytes"] for entry in unknown),
            "total_entries": len(entries),
            "total_bytes": sum(entry["bytes"] for entry in entries),
        },
        "entries": entries,
        "unknown_account_directories": unknown,
    }


async def _main(args: argparse.Namespace) -> dict[str, Any]:
    async with RedisStorage(host=args.redis_host, port=args.redis_port) as storage:
        return await audit_workspaces(
            storage,
            basedir=args.basedir.resolve(),
            users_dir=args.users_dir.resolve(),
            only_user=args.user,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--basedir", type=Path, default=Path("data/workspaces"))
    parser.add_argument("--users-dir", type=Path, default=Path("data/users"))
    parser.add_argument("--user")
    parser.add_argument("--redis-host", default=os.environ.get("AGENTFORGE_REDIS_HOST", "localhost"))
    parser.add_argument("--redis-port", type=int, default=int(os.environ.get("AGENTFORGE_REDIS_PORT", "6379")))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = asyncio.run(_main(args))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
        print(json.dumps({"output": str(args.output), **report["summary"]}, ensure_ascii=False))
    else:
        print(payload)


if __name__ == "__main__":
    main()
