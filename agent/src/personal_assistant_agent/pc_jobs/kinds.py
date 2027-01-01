"""The kinds of job that run without asking. Each one is fixed, down to its command.

The user chose the line on 2027-01-01: tests, read-only checks, updating to merged
code and restarting the assistant run by themselves, and so does reading. Anything
that needs an administrator, changes a system setting or deletes files is not a
kind and must not become one; it goes to the user as a handoff instead.

An answer goes to Linear. So no kind returns mail, journal text, names, paths or
what an error said.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from datetime import time as clock_time
from pathlib import Path
from types import ModuleType
from typing import Any

from personal_assistant_agent import mail
from personal_assistant_agent.pc_jobs.queue import JobFailedError

# The task and the folder that the email sorter's setup makes (docs/EMAIL_SORTER.md).
MAIL_TASK = "PA-EmailSorter"
MAIL_RESULTS = Path("mail", "results")
_MAX_RESULT_CHARS = 20_000
# The 7 AM briefing. A restart would cut it off.
_BRIEFING = (clock_time(6, 50), clock_time(7, 20))

Run = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


class Pc:
    """Everything the kinds do to the machine, so that tests can stand in for it."""

    def __init__(self, repo: Path, local_app_data: Path) -> None:
        self.repo = repo
        self.mail_results = local_app_data / MAIL_RESULTS

    def run(self, *command: str, minutes: float = 2) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                command,
                cwd=self.repo,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=minutes * 60,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise JobFailedError(f"{command[0]} didn't run: {type(exc).__name__}") from None

    def ollama(self, path: str) -> dict[str, Any] | None:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:11434{path}", timeout=10) as answer:
                found = json.load(answer)
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) else None

    def now(self) -> datetime:
        return datetime.now()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def supervisor(self) -> ModuleType:
        """``tools/hermes_gateway_supervisor.py``, which knows where the gateway is."""
        path = self.repo / "tools" / "hermes_gateway_supervisor.py"
        spec = importlib.util.spec_from_file_location("hermes_gateway_supervisor", path)
        if spec is None or spec.loader is None:
            raise JobFailedError("the repo has no gateway supervisor")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # its dataclasses look themselves up there
        spec.loader.exec_module(module)
        return module


def git(pc: Pc, *args: str) -> str:
    result = pc.run("git", *args)
    if result.returncode != 0:
        raise JobFailedError(f"git {args[0]} ended with code {result.returncode}")
    return result.stdout.strip()


def status(pc: Pc) -> list[str]:
    """What runs now. Changes nothing but git's note of what is on GitHub."""
    git(pc, "fetch", "--quiet", "origin", "main")
    behind = git(pc, "rev-list", "--count", "HEAD..origin/main")
    version, loaded = pc.ollama("/api/version"), pc.ollama("/api/ps")
    models = [str(m.get("name")) for m in (loaded or {}).get("models") or []]
    return [
        f"code: {git(pc, 'rev-parse', '--short', 'HEAD')}, {behind} commits behind main",
        f"assistant: {'running' if _gateway(pc)[1] else 'not running'}",
        f"ollama: {version.get('version', '?') if version else 'no answer'}"
        f", loaded: {', '.join(models) or 'nothing'}",
    ]


def tests(pc: Pc) -> list[str]:
    """The repo's own tests, on the code that the live assistant runs."""
    agent = pc.run(sys.executable, "-m", "pytest", "agent/tests", "-q", "--tb=no", minutes=15)
    names = re.findall(r"^FAILED (\S+)", agent.stdout, re.MULTILINE)
    last = agent.stdout.strip().splitlines()[-1:] or ["no result"]
    server = pc.run(
        sys.executable, "-m", "unittest", "discover", "-s", "pa_mcp/tests", minutes=10
    )
    return [
        f"code: {git(pc, 'rev-parse', '--short', 'HEAD')}",
        f"agent: {last[0]}",
        *(f"  failed: {name}" for name in names),
        f"tools server: {'passed' if server.returncode == 0 else 'failed'}",
    ]


def update(pc: Pc) -> list[str]:
    """Move the live checkout forward to what is merged on GitHub, and no other way."""
    if git(pc, "rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise JobFailedError("the live checkout isn't on main")
    if git(pc, "status", "--porcelain", "--untracked-files=no"):
        raise JobFailedError("files in the live checkout were changed by hand")
    before = git(pc, "rev-parse", "HEAD")
    git(pc, "fetch", "--quiet", "origin", "main")
    git(pc, "merge", "--ff-only", "--quiet", "origin/main")
    after = git(pc, "rev-parse", "HEAD")
    if before == after:
        return [f"already at {after[:7]}"]
    changed = git(pc, "diff", "--name-only", before, after).splitlines()
    lines = [f"updated: {before[:7]} to {after[:7]}"]
    if "agent/uv.lock" in changed:
        synced = pc.run("uv", "sync", "--project", "agent", "--locked", "--quiet", minutes=15)
        # Windows doesn't let go of packages that a running program has open.
        failed = "packages: NOT updated. Restart the assistant, then run uv sync by hand"
        lines.append("packages: updated" if synced.returncode == 0 else failed)
    if "tools/linear-pm/package-lock.json" in changed:
        lines.append("the Linear tool's packages changed too: they need npm ci by hand")
    if any(name.startswith(("pa_mcp/", "agent/src/")) for name in changed):
        lines.append("the assistant uses the new code after a restart")
    return lines


def restart(pc: Pc) -> list[str]:
    """Stop the assistant's gateway and start it again."""
    begin, end = _BRIEFING
    if begin <= pc.now().time() <= end:
        raise JobFailedError("the morning briefing may be running; ask again after 7:20")
    tool, alive, pid = _gateway(pc)
    config = tool.Config.from_env()
    if alive:
        # Only after the supervisor's own check that this is the gateway and not
        # another program that got its number.
        stopped = pc.run("taskkill", "/PID", str(pid), "/T", "/F")
        if stopped.returncode != 0:
            raise JobFailedError("the running assistant couldn't be stopped")
    if not _watchdog_runs(tool, config):
        tool.launch_detached(config.gateway_cmd_path)
    for _ in range(30):
        pc.sleep(5)
        _, running, new_pid = _gateway(pc)
        if running and new_pid != pid:
            return ["the assistant is running again"]
    raise JobFailedError("the assistant didn't come back within two and a half minutes")


def _gateway(pc: Pc) -> tuple[ModuleType, bool, int | None]:
    tool = pc.supervisor()
    record = tool.read_json(tool.Config.from_env().pid_path)
    pid = record.get("pid") if record else None
    process = tool.find_process(pid) if isinstance(pid, int) else None
    return tool, tool.classify_liveness(record, process) is tool.Liveness.ALIVE, pid


def _watchdog_runs(tool: ModuleType, config: Any) -> bool:
    """With it, a second start from here would make two gateways."""
    lock = tool.read_json(config.supervisor_lock_path)
    pid = lock.get("pid") if lock else None
    process = tool.find_process(pid) if isinstance(pid, int) else None
    return bool(tool.should_yield_to_existing(lock, process))


def sort_mail(pc: Pc) -> list[str]:
    """Start the sorter's scheduled task now, which gives way when the PC is busy."""
    if pc.run("schtasks", "/run", "/tn", MAIL_TASK).returncode != 0:
        raise JobFailedError("the email sorter isn't set up")
    return ["started. Ask for mail-counts in a while"]


def mail_counts(pc: Pc) -> list[str]:
    """What the sorter's last run left: counts, by design, and checked again here."""
    files = sorted(pc.mail_results.glob("*.txt"))
    if not files:
        raise JobFailedError("the email sorter has left no results yet")
    known = _sorter_words()
    lines: list[str] = []
    for file in files:
        text = file.read_text(encoding="utf-8")[:_MAX_RESULT_CHARS].splitlines()
        shown = [line for line in text if _is_ours(line, known)]
        held = len(text) - len(shown)
        lines += [f"== {file.stem}", *shown, *([f"held back: {held} lines"] if held else []), ""]
    return lines


def _sorter_words() -> set[str]:
    """Every word in the sorter's own code. What it prints is made of these and numbers."""
    code = "".join(f.read_text(encoding="utf-8") for f in Path(mail.__file__).parent.glob("*.py"))
    return set(re.findall(r"[a-z]+", code.lower()))


def _is_ours(line: str, known: set[str]) -> bool:
    """Whether the line can't hold a name, an address or a subject from someone's mail."""
    if re.fullmatch(r"model: [\w.:-]{1,60}", line):
        return True
    words = re.findall(r"[^\W\d_]+", line.lower())
    return "@" not in line and all(word in known for word in words)


KINDS: Mapping[str, Callable[[Pc], list[str]]] = {
    "status": status,
    "tests": tests,
    "update": update,
    "restart": restart,
    "sort-mail": sort_mail,
    "mail-counts": mail_counts,
}


def on(pc: Pc) -> dict[str, Callable[[], list[str]]]:
    def bound(kind: Callable[[Pc], list[str]]) -> Callable[[], list[str]]:
        return lambda: kind(pc)

    return {name: bound(kind) for name, kind in KINDS.items()}


def local_app_data() -> Path:
    found = os.environ.get("LOCALAPPDATA")
    if not found:
        raise JobFailedError("LOCALAPPDATA isn't set, so this isn't the PC")
    return Path(found)
