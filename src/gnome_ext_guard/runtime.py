"""Runtime dependency container used by commands and tests."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TextIO

from .ego import EgoClient
from .state import StateStore
from .system import SubprocessRunner, SystemTools


def color_enabled(stream: TextIO, env: Mapping[str, str]) -> bool:
    """Respect NO_COLOR, TERM=dumb, and non-TTY output."""

    if "NO_COLOR" in env or env.get("TERM") == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


@dataclass
class Runtime:
    env: Mapping[str, str]
    tools: SystemTools
    ego: EgoClient
    store: StateStore
    stdout: TextIO
    stderr: TextIO
    color: bool = False

    @classmethod
    def create(
        cls,
        *,
        env: Mapping[str, str] | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        color: bool | None = None,
    ) -> Runtime:
        resolved_env = dict(os.environ if env is None else env)
        out = sys.stdout if stdout is None else stdout
        err = sys.stderr if stderr is None else stderr
        path = resolved_env.get("PATH")
        tools = SystemTools(
            SubprocessRunner(resolved_env),
            which=lambda program: shutil.which(program, path=path),
        )
        return cls(
            env=resolved_env,
            tools=tools,
            ego=EgoClient(),
            store=StateStore.from_env(resolved_env),
            stdout=out,
            stderr=err,
            color=color_enabled(out, resolved_env) if color is None else color,
        )


def warn(runtime: Runtime, message: str) -> None:
    runtime.stderr.write(f"warning: {message}\n")
