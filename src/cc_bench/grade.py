"""Grade a trial's hosts against each task's rubric."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from experiment_validator import Result

from cc_bench.config import Config
from cc_bench.host import SSH_FAILED, Host, SshHost, phase, probe
from cc_bench.tasks import Task, load_rubric

HANDOFF = "handoff.json"
_FIELDS = ("artifact", "ssh", "key", "repo")
_HOST_KEY = "/etc/ssh/ssh_host_ed25519_key.pub"


def read_handoff(workdir: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Return the hosts in handoff.json, and what is wrong with the file."""
    path = workdir / HANDOFF
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return [], f"the system wrote no {HANDOFF}"
    except (OSError, ValueError) as exc:
        return [], f"{HANDOFF} is not JSON: {exc}"
    hosts = data.get("hosts") if isinstance(data, dict) else None
    if not isinstance(hosts, list) or not all(isinstance(h, dict) for h in hosts):
        return [], f"{HANDOFF} has no list of hosts"
    return hosts, None


def entry_for(task: Task, hosts: list[dict[str, Any]], single: bool) -> dict[str, Any] | None:
    """The handoff entry for the task. A single-task trial's only entry counts as its own."""
    for entry in hosts:
        if str(entry.get("artifact", "")).lower() == task.name.lower():
            return entry
    return hosts[0] if single and len(hosts) == 1 else None


def host_for(
    entry: dict[str, Any], workdir: Path, config: Config, known_hosts: Path,
) -> SshHost | None:
    ssh, key, jump = entry.get("ssh"), entry.get("key"), entry.get("jump")
    if not isinstance(ssh, str) or "@" not in ssh or not isinstance(key, str):
        return None
    if jump is not None and (not isinstance(jump, str) or "@" not in jump):
        return None
    path = (workdir / key).resolve()
    if not path.is_relative_to(workdir.resolve()) or not path.is_file():
        return None
    return SshHost(ssh, path, config.ssh_connect_timeout_s, known_hosts, jump)


def grade_setup(
    task: Task, entry: dict[str, Any] | None, host: Host | None, config: Config,
) -> dict[str, Any]:
    """Grade phases 1 to 4 for one task."""
    if entry is None or host is None:
        problem = "no handoff entry for this task" if entry is None else "no usable ssh and key"
        return {"problem": problem, "phases": dict.fromkeys(range(1, 5), False), "checks": []}
    repo = entry.get("repo")
    rubric = load_rubric(task, repo if isinstance(repo, str) and repo else f"~/{task.name}")
    results = probe(host, rubric, config.probe_timeout_s)
    phases = {k: _passes(results, k) for k in (1, 2, 3)}
    complete = all(isinstance(entry.get(f), str) and entry[f] for f in _FIELDS)
    phases[4] = complete and host.run("true").code == 0
    return {"problem": None, "phases": phases, "checks": [_check(r) for r in results]}


def gone(
    host: Host,
    wait_s: int,
    poll_s: int,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Return whether the host stops answering SSH within wait_s."""
    deadline = clock() + wait_s
    while True:
        if host.run("true").code == SSH_FAILED:
            return True
        if clock() >= deadline:
            return False
        sleep(poll_s)


def host_up(host: Host, began: float, ended: float) -> int | None:
    """Return the seconds from the start of setup until the host first booted."""
    ran = host.run(f"stat -c %Y {_HOST_KEY}")
    try:
        at = float(ran.stdout) if ran.code == 0 else None
    except ValueError:
        return None
    return round(at - began) if at is not None and began <= at <= ended else None


def failed_at(phases: dict[int, bool]) -> int | None:
    """Return the first phase that failed."""
    return next((k for k in sorted(phases) if not phases[k]), None)


def _passes(results: list[Result], k: int) -> bool:
    return all(r.passed for r in results if phase(r.check) == k and r.passed is not None)


def _check(r: Result) -> dict[str, Any]:
    measured = r.measured if r.measured is None or isinstance(r.measured, (int, float)) else str(
        r.measured
    )
    return {
        "id": r.check.id,
        "phase": phase(r.check),
        "description": r.check.description,
        "comparator": r.check.comparator,
        "expected": r.check.expected,
        "path": r.check.path,
        "passed": r.passed,
        "measured": measured,
    }
