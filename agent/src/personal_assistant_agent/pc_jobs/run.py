"""One look at the queue. ``scripts/install_pc_jobs_task.ps1`` has Windows do it every few minutes.

    python -m personal_assistant_agent.pc_jobs.run

Keeps its log and its record of jobs in %LOCALAPPDATA%\\pc-jobs.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from personal_assistant_agent.pc_jobs.kinds import Pc, local_app_data, on
from personal_assistant_agent.pc_jobs.queue import JobFailedError, Record, work_through
from personal_assistant_agent.tools.linear_cli import LinearClient, LinearError

logger = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[4]


def linear_key(env_file: Path) -> str:
    """The key from the repo's .env, as ``tools/linear`` reads it."""
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise JobFailedError("the repo has no .env file with the Linear key") from None
    for line in lines:
        name, _, value = line.partition("=")
        if name.strip() == "LINEAR_API_KEY" and value.strip():
            return value.strip().strip('"')
    raise JobFailedError("the repo's .env file has no LINEAR_API_KEY")


def main() -> int:
    folder = local_app_data() / "pc-jobs"
    folder.mkdir(exist_ok=True)
    handler = RotatingFileHandler(
        folder / "log.txt", maxBytes=500_000, backupCount=2, encoding="utf-8"
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(message)s")
    try:
        board = LinearClient(repo_root=REPO, api_key=linear_key(REPO / ".env"))
        pc = Pc(REPO, local_app_data())
        work_through(board, Record(folder / "taken.json"), on(pc))
    except (JobFailedError, LinearError) as exc:
        logger.error("stopped: %s", exc)
        return 1
    except Exception:
        # The task has no window, so the log is the only place where this can show.
        logger.exception("stopped by a fault")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
