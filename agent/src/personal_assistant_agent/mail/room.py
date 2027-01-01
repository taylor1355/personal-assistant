"""Whether the PC has room for the sorter's model right now.

The user comes first, then Folkways, then this. Until the shared compute pool
(PA-147) decides that, the sorter looks at what is free: graphics memory, which
games and other models use, and the memory that Windows can still promise, which
many test runs at once can use up. A reading that fails never counts as free.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from personal_assistant_agent.mail.local_model import LocalModel, LocalModelError

GIB = 1024**3
# On top of its weights, the model needs room for the email and the answer.
_GRAPHICS_TO_LOAD = 2 * GIB
# Loading reserves about half as much again in Windows as the weights take.
_MEMORY_TO_LOAD = 8 * GIB
# Once it is loaded, less than this free means that something else wants the room.
_GRAPHICS_TO_STAY = 1 * GIB
_MEMORY_TO_STAY = 4 * GIB


def free_graphics() -> int | None:
    """Free memory of the graphics card with the most, in bytes."""
    tool = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
    command = [str(tool) if tool.exists() else "nvidia-smi"]
    command += ["--query-gpu=memory.free", "--format=csv,noheader,nounits"]
    try:
        answer = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
            # Without this, a window flashes up for every email.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return max(int(line) for line in answer.stdout.split()) * 1024**2
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class _MemoryStatus(ctypes.Structure):
    """Windows' MEMORYSTATUSEX."""

    _fields_ = [
        ("length", ctypes.c_uint32),
        ("load", ctypes.c_uint32),
        ("total_physical", ctypes.c_uint64),
        ("free_physical", ctypes.c_uint64),
        ("total_commit", ctypes.c_uint64),
        ("free_commit", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("free_virtual", ctypes.c_uint64),
        ("free_extended", ctypes.c_uint64),
    ]


def free_memory() -> int | None:
    """Bytes that Windows can still promise: memory and page file together."""
    if sys.platform != "win32":
        return None
    status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.free_commit)


class Room:
    """Ask before each email. ``why_not`` says what was short the last time it said no.

    Time is one of those things: after ``minutes``, there is no more room in this run.
    """

    def __init__(
        self,
        model: LocalModel,
        graphics: Callable[[], int | None] = free_graphics,
        memory: Callable[[], int | None] = free_memory,
        minutes: float = 45,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._graphics = graphics
        self._memory = memory
        self._clock = clock
        self._end = clock() + minutes * 60
        self.why_not: str | None = None

    def __call__(self) -> bool:
        if self._clock() >= self._end:
            self.why_not = "this run's time is up, and the next one goes on"
            return False
        try:
            weights = self._model.check_local()
            loaded = self._model.loaded() is not None
        except LocalModelError as exc:
            self.why_not = str(exc)
            return False
        needs = {
            "graphics memory": (
                self._graphics(),
                _GRAPHICS_TO_STAY if loaded else weights + _GRAPHICS_TO_LOAD,
            ),
            "memory": (self._memory(), _MEMORY_TO_STAY if loaded else weights + _MEMORY_TO_LOAD),
        }
        for name, (free, needed) in needs.items():
            if free is None:
                self.why_not = f"can't tell how much {name} is free"
                return False
            if free < needed:
                self.why_not = (
                    f"{free / GIB:.0f} GB of {name} free, and the model needs {needed / GIB:.0f}"
                )
                return False
        self.why_not = None
        return True
