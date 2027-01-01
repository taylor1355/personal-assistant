from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from personal_assistant_agent.memory.completion import StateType
from personal_assistant_agent.tools.linear_cli import LinearClient, LinearError


@pytest.fixture
def fake_repo(tmp_path: Path) -> Path:
    """Minimal directory shaped like the repo so LinearClient passes its file check."""
    cli = tmp_path / "tools" / "linear-pm" / "src" / "linear-cli.ts"
    cli.parent.mkdir(parents=True)
    cli.write_text("// stub", encoding="utf-8")
    return tmp_path


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replace subprocess.run with a recorder. Returns the list of captured calls."""
    calls: list[dict[str, Any]] = []

    def _fake(cmd, **kwargs):  # type: ignore[no-untyped-def]
        calls.append({"cmd": list(cmd), **kwargs})
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake)
    return calls


# --- Construction ---


def test_constructor_uses_env_when_args_missing(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LINEAR_API_KEY", "lin_api_xyz")
    monkeypatch.setenv("LINEAR_TEAM_KEY", "ZZ")
    c = LinearClient(repo_root=fake_repo)
    assert c._api_key == "lin_api_xyz"
    assert c._team_key == "ZZ"


def test_constructor_args_override_env(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LINEAR_API_KEY", "from_env")
    c = LinearClient(repo_root=fake_repo, api_key="explicit", team_key="EX")
    assert c._api_key == "explicit"
    assert c._team_key == "EX"


def test_constructor_defaults_team_key_to_PA(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LINEAR_TEAM_KEY", raising=False)
    c = LinearClient(repo_root=fake_repo, api_key="k")
    assert c._team_key == "PA"


def test_constructor_raises_when_no_api_key(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    with pytest.raises(ValueError):
        LinearClient(repo_root=fake_repo)


def test_constructor_raises_when_cli_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        LinearClient(repo_root=tmp_path, api_key="k")


# --- Command shaping ---


def test_command_invokes_tsx_through_node_directly(fake_repo: Path) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    cmd = c._command("status")
    # The command must run `node <tsx-cli> <linear-cli.ts>` — NOT via npx.
    # Spawning npx.cmd from the console-less gateway process stalls to 60s+;
    # node is a real .exe, so this shape is what keeps Linear calls fast.
    exe_basename = Path(cmd[0]).name.lower()
    assert exe_basename in {"node", "node.cmd", "node.exe"}
    assert "npx" not in exe_basename
    assert cmd[1].endswith(("cli.mjs", "cli.js"))
    assert "tsx" in cmd[1]
    assert cmd[2].endswith("linear-cli.ts")
    assert cmd[3] == "status"


def test_run_passes_api_key_and_team_key_via_env(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="lin_api_x", team_key="PA")
    c.status()
    env = fake_run[0]["env"]
    assert env["LINEAR_API_KEY"] == "lin_api_x"
    assert env["LINEAR_TEAM_KEY"] == "PA"


def test_run_uses_repo_root_as_cwd(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.status()
    assert fake_run[0]["cwd"] == str(fake_repo)


# --- Read methods ---


@pytest.mark.parametrize(
    "method,args,expected_tail",
    [
        ("whoami", (), ["whoami"]),
        ("status", (), ["status"]),
        ("todo", (), ["todo"]),
        ("next", (), ["next"]),
        ("blocked", (), ["blocked"]),
        ("search", ("test query",), ["search", "test query"]),
        ("issue", ("PA-42",), ["issue", "PA-42"]),
        ("project", ("Vault Cleanup",), ["project", "Vault Cleanup"]),
    ],
)
def test_read_methods_pass_args_through(
    fake_repo: Path,
    fake_run: list[dict[str, Any]],
    method: str,
    args: tuple,
    expected_tail: list[str],
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    getattr(c, method)(*args)
    assert fake_run[0]["cmd"][-len(expected_tail):] == expected_tail


# --- Write methods ---


def test_create_sends_json_on_stdin(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.create(
        title="Test issue",
        description="Body",
        priority=2,
        labels=["feature", "agent"],
        state="Todo",
    )
    call = fake_run[0]
    assert call["cmd"][-1] == "create"
    payload = json.loads(call["input"])
    assert payload == {
        "title": "Test issue",
        "description": "Body",
        "priority": 2,
        "labels": ["feature", "agent"],
        "state": "Todo",
    }


def test_create_omits_optional_fields(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.create(title="Bare title")
    payload = json.loads(fake_run[0]["input"])
    assert payload == {"title": "Bare title", "description": ""}


def test_create_life_task_sends_the_names_the_cli_reads(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.create_life_task(title="Descale the kettle", due_date="2027-02-01", estimate=1, parent="PA-5")
    assert fake_run[0]["cmd"][-1] == "create-life-task"
    payload = json.loads(fake_run[0]["input"])
    assert payload == {
        "title": "Descale the kettle",
        "description": "",
        "dueDate": "2027-02-01",
        "estimate": 1,
        "parent": "PA-5",
    }


def test_a_life_task_cannot_name_its_project(fake_repo: Path) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    with pytest.raises(TypeError):
        c.create_life_task(title="t", project="Dev")  # type: ignore[call-arg]


def test_update_includes_identifier_in_payload(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.update("PA-7", priority=1, state="In Progress")
    payload = json.loads(fake_run[0]["input"])
    assert payload == {"identifier": "PA-7", "priority": 1, "state": "In Progress"}


def test_pickup_supports_multiple_ids(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.pickup("PA-1", "PA-2", "PA-3")
    assert fake_run[0]["cmd"][-4:] == ["pickup", "PA-1", "PA-2", "PA-3"]


def test_done_passes_through(fake_repo: Path, fake_run: list[dict[str, Any]]) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.done("PA-9")
    assert fake_run[0]["cmd"][-2:] == ["done", "PA-9"]


def test_set_state_with_multiword_state(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.set_state("In Progress", "PA-1", "PA-2")
    # The CLI's set-state handler accepts multi-word state followed by IDs.
    assert fake_run[0]["cmd"][-4:] == ["set-state", "In Progress", "PA-1", "PA-2"]


def test_set_priority_stringifies_int(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.set_priority(2, "PA-1")
    assert fake_run[0]["cmd"][-3:] == ["set-priority", "2", "PA-1"]


def test_comment_routes_body_through_stdin(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    body = "Multiline\nbody with\nspecial \"chars\""
    c.comment("PA-5", body)
    call = fake_run[0]
    assert call["cmd"][-3:] == ["comment", "PA-5", "-"]
    assert call["input"] == body


def test_link_unlink_pass_args_in_order(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    c.link("PA-5", "PA-12")
    c.unlink("PA-5", "PA-12")
    assert fake_run[0]["cmd"][-3:] == ["link", "PA-5", "PA-12"]
    assert fake_run[1]["cmd"][-3:] == ["unlink", "PA-5", "PA-12"]


# --- Errors ---


def test_nonzero_exit_raises_LinearError(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fake(cmd, **kwargs):  # type: ignore[no-untyped-def]
        return subprocess.CompletedProcess(args=cmd, returncode=2, stdout="", stderr="boom")

    monkeypatch.setattr(subprocess, "run", _fake)
    c = LinearClient(repo_root=fake_repo, api_key="k")
    with pytest.raises(LinearError) as excinfo:
        c.status()
    assert excinfo.value.returncode == 2
    assert "boom" in str(excinfo.value)


def test_LinearError_carries_stdout_and_stderr(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fake(cmd, **kwargs):  # type: ignore[no-untyped-def]
        return subprocess.CompletedProcess(
            args=cmd, returncode=1, stdout="partial output", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", _fake)
    c = LinearClient(repo_root=fake_repo, api_key="k")
    with pytest.raises(LinearError) as excinfo:
        c.status()
    assert excinfo.value.stdout == "partial output"


def test_returns_stdout_on_success(
    fake_repo: Path, fake_run: list[dict[str, Any]]
) -> None:
    c = LinearClient(repo_root=fake_repo, api_key="k")
    out = c.status()
    assert out == "ok"


# --- project_states (PA-102) ---


def _project_states_client(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch, stdout: str
) -> LinearClient:
    def _fake(cmd, **kwargs):  # type: ignore[no-untyped-def]
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", _fake)
    return LinearClient(repo_root=fake_repo, api_key="k")


def test_project_states_happy_path(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdout = (
        '{"identifier": "PA-1", "title": "Buy milk", "state": "Done", '
        '"stateType": "completed", "updatedAt": "2026-10-08T00:00:00Z"}\n'
        '\n'  # blank lines are skipped
        '{"identifier": "PA-2", "title": "Write more", "state": "In Progress", '
        '"stateType": "started", "updatedAt": "2026-10-08T00:00:00Z"}\n'
    )
    c = _project_states_client(fake_repo, monkeypatch, stdout)
    states = c.project_states("Personal")
    assert [s.identifier for s in states] == ["PA-1", "PA-2"]
    assert states[0].state_type == StateType.COMPLETED
    assert states[1].state_type == StateType.STARTED


def test_project_states_unknown_state_type_becomes_unknown(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdout = (
        '{"identifier": "PA-1", "title": "t", "state": "Weird", '
        '"stateType": "from-the-future", "updatedAt": "2026-10-08T00:00:00Z"}\n'
    )
    c = _project_states_client(fake_repo, monkeypatch, stdout)
    (state,) = c.project_states("Personal")
    assert state.state_type == StateType.UNKNOWN


def test_project_states_malformed_line_raises_LinearError(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdout = (
        '{"identifier": "PA-1", "title": "t", "state": "Done", '
        '"stateType": "completed", "updatedAt": "2026-10-08T00:00:00Z"}\n'
        "this is not json\n"
    )
    c = _project_states_client(fake_repo, monkeypatch, stdout)
    with pytest.raises(LinearError) as excinfo:
        c.project_states("Personal")
    assert "this is not json" in excinfo.value.stdout


def test_project_states_missing_field_raises_LinearError(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # extra="forbid" + required fields: a record missing stateType is a
    # contract break, not something to silently accept.
    stdout = (
        '{"identifier": "PA-1", "title": "t", "state": "Done", '
        '"updatedAt": "2026-10-08T00:00:00Z"}\n'
    )
    c = _project_states_client(fake_repo, monkeypatch, stdout)
    with pytest.raises(LinearError):
        c.project_states("Personal")


def test_cli_only_looks_for_projects_within_its_team() -> None:
    # Two teams in one workspace can each have a "Personal" project. A lookup across
    # the workspace would put the other team's tasks in the briefing.
    source = (
        Path(__file__).resolve().parents[2] / "tools/linear-pm/src/linear-cli.ts"
    ).read_text(encoding="utf-8")
    assert "client.projects(" not in source
    assert "team.projects(" in source
