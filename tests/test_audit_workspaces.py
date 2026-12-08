from pathlib import Path
from types import SimpleNamespace

import pytest

from app.account_workspace import AccountWorkspaceManager
from scripts.audit_workspaces import audit_workspaces


class _Storage:
    def __init__(self, workspace_id):
        self.workspace_id = workspace_id

    async def list_agents(self, user_id):
        return [SimpleNamespace(id="agent-1")]

    async def list_teams(self, user_id):
        return []

    async def list_sessions(self, user_id, agent_id):
        return [SimpleNamespace(
            id="session-1",
            config=SimpleNamespace(workspace_id=self.workspace_id),
        )]


@pytest.mark.asyncio
async def test_audit_marks_only_unreferenced_conversations_as_candidates(tmp_path):
    basedir = tmp_path / "workspaces"
    users_dir = tmp_path / "users"
    users_dir.mkdir()
    (users_dir / "alice.txt").write_text("not-a-real-password")
    manager = AccountWorkspaceManager(str(basedir))
    active = Path(manager.workdir_for("alice", "ws-active"))
    orphan = Path(manager.workdir_for("alice", "ws-orphan"))
    project = Path(manager.workdir_for("alice", "project_archive"))
    for path, payload in ((active, b"active"), (orphan, b"orphan"), (project, b"project")):
        path.mkdir(parents=True)
        (path / "artifact.md").write_bytes(payload)

    report = await audit_workspaces(
        _Storage("ws-active"),
        basedir=basedir,
        users_dir=users_dir,
    )
    entries = {entry["workspace_id"]: entry for entry in report["entries"]}

    assert entries["ws-active"]["referenced"] is True
    assert entries["ws-active"]["cleanup_candidate"] is False
    orphan_entry = next(
        entry for entry in report["entries"]
        if entry["workspace_id"] is None and entry["kind"] == "conversations"
    )
    assert orphan_entry["cleanup_candidate"] is True
    assert orphan_entry["bytes"] == len(b"orphan")
    project_entry = next(entry for entry in report["entries"] if entry["kind"] == "projects")
    assert project_entry["retained_project"] is True
    assert project_entry["cleanup_candidate"] is False
    assert report["summary"]["orphan_conversations"] == 1
    assert report["summary"]["unreferenced_projects_retained"] == 1
    assert report["mode"] == "read-only"
    assert (orphan / "artifact.md").read_bytes() == b"orphan"
    assert (project / "artifact.md").read_bytes() == b"project"


@pytest.mark.asyncio
async def test_unknown_account_directory_is_not_a_cleanup_candidate(tmp_path):
    basedir = tmp_path / "workspaces"
    users_dir = tmp_path / "users"
    users_dir.mkdir()
    unknown = basedir / "legacy-agent-directory"
    unknown.mkdir(parents=True)
    (unknown / "keep.md").write_text("keep")

    report = await audit_workspaces(
        _Storage("unused"),
        basedir=basedir,
        users_dir=users_dir,
    )

    assert report["entries"] == []
    assert report["summary"]["orphan_conversations"] == 0
    assert report["summary"]["unknown_account_directories"] == 1
    assert report["unknown_account_directories"][0]["directory"] == "legacy-agent-directory"
    assert (unknown / "keep.md").read_text() == "keep"
