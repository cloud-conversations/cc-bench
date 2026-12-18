"""Load a task and find its rubric and reference setup."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from experiment_validator import Rubric, RubricError, parse_rubric

from cc_bench.config import Config

_FIELDS = {"name", "artifact_url", "description", "time_cap_s"}


class TaskError(ValueError):
    """A task that is missing or invalid."""


@dataclass(frozen=True)
class Task:
    # The task's folder name under tasks/.
    key: str
    # The repo name the prompt gives the system.
    name: str
    artifact_url: str
    description: str
    time_cap_s: int
    rubric_path: Path
    setup_path: Path


def task_keys(config: Config) -> list[str]:
    return sorted(p.parent.name for p in (config.root / "tasks").glob("*/task.toml"))


def load_task(key: str, config: Config) -> Task:
    """Raises TaskError with what to fix."""
    path = config.root / "tasks" / key / "task.toml"
    if not path.is_file():
        known = ", ".join(task_keys(config))
        raise TaskError(f"no task {key!r}. Tasks: {known}")
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise TaskError(f"{path}: {exc}") from exc
    unknown = sorted(set(data) - _FIELDS)
    if unknown:
        raise TaskError(f"{path}: unknown field {unknown[0]!r}. Use {', '.join(sorted(_FIELDS))}.")
    for field in ("name", "artifact_url", "description"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise TaskError(f"{path}: set {field} to a non-empty string")
    if not data["artifact_url"].startswith(("https://", "http://")):
        raise TaskError(f"{path}: set artifact_url to a web address")
    cap = data.get("time_cap_s")
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        raise TaskError(f"{path}: set time_cap_s to a whole number of seconds, 1 or more")
    return Task(
        key=key,
        name=data["name"],
        artifact_url=data["artifact_url"],
        description=data["description"],
        time_cap_s=cap,
        rubric_path=_find(key, "rubric.toml", config),
        setup_path=_find(key, "setup.sh", config),
    )


def load_rubric(task: Task, repo: str) -> Rubric:
    """The task's rubric with {repo} replaced. Raises TaskError."""
    try:
        data = tomllib.loads(task.rubric_path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise TaskError(f"{task.rubric_path}: {exc}") from exc
    checks = data.get("checks")
    if isinstance(checks, list):
        data["checks"] = [_with_repo(check, repo) for check in checks]
    try:
        return parse_rubric(data)
    except RubricError as exc:
        raise TaskError(f"{task.rubric_path}: {exc}") from exc


def _with_repo(check: Any, repo: str) -> Any:
    if not isinstance(check, dict):
        return check
    return {
        k: v.replace("{repo}", repo) if k in ("run", "path", "target") and isinstance(v, str) else v
        for k, v in check.items()
    }


def _find(key: str, filename: str, config: Config) -> Path:
    found = [
        p for p in (config.root / "tasks" / key / filename, config.private_tasks / key / filename)
        if p.is_file()
    ]
    if len(found) == 2:
        raise TaskError(f"{key} has two {filename} files: {found[0]} and {found[1]}. Delete one.")
    if not found:
        raise TaskError(
            f"no {filename} for {key}: clone cc-bench-tasks to {config.private_tasks} "
            "or set private_tasks in etc/config.toml"
        )
    return found[0]
