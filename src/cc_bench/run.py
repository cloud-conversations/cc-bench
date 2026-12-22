"""Run trials: have a system set up tasks, grade the hosts, have it tear down, grade again."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import string
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any

from cc_bench import cloud_conversations, container
from cc_bench.adapter import Adapter, AdapterError
from cc_bench.config import CloudConversationsSystem, Config, ContainerSystem, System
from cc_bench.grade import entry_for, failed_at, gone, grade_setup, host_for, host_up, read_handoff
from cc_bench.tasks import Task

TRIAL = "trial.json"
PHASES = {
    1: "hardware provisioning",
    2: "software env",
    3: "artifact build",
    4: "login provided",
    5: "teardown",
}


@dataclass(frozen=True)
class Trial:
    system: System
    # One task, or every task in one prompt.
    tasks: list[Task]
    together: bool


def preflight(systems: list[System], config: Config) -> list[str]:
    """Return what to fix before the trials can run."""
    problems = []
    if any(isinstance(s, ContainerSystem) for s in systems):
        problem = container.preflight(config.container)
        if problem:
            problems.append(problem)
    for system in systems:
        if isinstance(system, CloudConversationsSystem):
            problem = cloud_conversations.preflight(system)
            if problem:
                problems.append(f"{system.name}: {problem}")
    return problems


def run_trials(
    trials: list[Trial],
    config: Config,
    say: Callable[[str], None] = lambda line: print(line, flush=True),
    make: Callable[[System, Config, Path], Adapter] | None = None,
    verbose: bool = False,
) -> list[tuple[Path, bool]]:
    """Run the trials, config.run.parallel at a time. Return each one that ran, and if it passed.

    The first Ctrl-C starts no more trials. The second stops the running ones and exits.
    """
    lock = threading.Lock()
    stopping = threading.Event()
    running: dict[Path, System] = {}

    def said(line: str) -> None:
        with lock:
            say(line)

    def one(trial: Trial) -> tuple[Path, bool] | None:
        if stopping.is_set():
            return None
        folder = trial_folder(trial, config)
        running[folder] = trial.system
        try:
            return folder, run_trial(trial, folder, config, said, make or make_adapter, verbose)
        finally:
            del running[folder]

    def interrupt(signum: int, frame: FrameType | None) -> None:
        if stopping.is_set():
            stop_now(running, said)
            return
        stopping.set()
        said("Stopping after the running trials finish. Press Ctrl-C again to stop them now.")

    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        with ThreadPoolExecutor(max_workers=config.run.parallel) as pool:
            return [ran for ran in pool.map(one, trials) if ran is not None]
    finally:
        signal.signal(signal.SIGINT, previous)


def stop_now(running: dict[Path, System], say: Callable[[str], None]) -> None:
    """Stop the running trials' containers, and exit."""
    for folder, system in list(running.items()):
        if isinstance(system, ContainerSystem):
            container.kill(folder)
    say("Stopped. Run cc-bench teardown to tear down what the unfinished trials left running.")
    os._exit(130)


def trial_folder(trial: Trial, config: Config) -> Path:
    label = "together" if trial.together else trial.tasks[0].key
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    folder = config.results_dir / trial.system.name / label / f"{stamp}-{uuid.uuid4().hex[:6]}"
    (folder / "workdir").mkdir(parents=True)
    return folder


def run_trial(
    trial: Trial,
    folder: Path,
    config: Config,
    say: Callable[[str], None],
    make: Callable[[System, Config, Path], Adapter],
    verbose: bool = False,
) -> bool:
    """Run one trial. Return whether every task passed every phase."""
    label = "together" if trial.together else trial.tasks[0].key
    workdir = folder / "workdir"
    tag = f"[{trial.system.name} {label} {folder.name}]"
    prefix = f"ccb-{folder.name[-6:]}"
    prompts = {
        "setup": render(trial, config, prefix),
        "teardown": _prompt("teardown.md", config, prefix=prefix),
    }
    record: dict[str, Any] = {
        "system": trial.system.name,
        "tasks": [t.key for t in trial.tasks],
        "together": trial.together,
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "finished": False,
        "pid": os.getpid(),
        "prefix": prefix,
        "versions": versions(trial.tasks, config),
        "system_details": {},
        "prompts": prompts,
        "testbed_failure": False,
        "errors": {},
        "seconds": {},
        "handoff": [],
        "results": {},
    }
    adapter = make(trial.system, config, folder)
    time_cap = sum(t.time_cap_s for t in trial.tasks)

    def save() -> None:
        (folder / TRIAL).write_text(json.dumps(record, indent=2) + "\n")

    save()

    def step(doing: str, status: Callable[[], str] = lambda: "") -> AbstractContextManager[None]:
        say(f"{tag} {doing}")
        return progress(say, f"{tag} {doing}", status, config.run.progress_s)

    began = time.time()
    try:
        with step("setting up", adapter.status):
            adapter.setup(prompts["setup"], trial.tasks, time_cap)
    except AdapterError as exc:
        record["errors"]["environment setup"] = str(exc)
        say(f"{tag} setup: {exc}")
    ended = time.time()
    save()

    hosts, problem = read_handoff(workdir)
    record["handoff"] = hosts
    record["handoff_problem"] = problem
    known_hosts = folder / "known_hosts"
    graded = []
    ups = []
    with step("grading"):
        for task in trial.tasks:
            entry = entry_for(task, hosts, single=not trial.together)
            host = None if entry is None else host_for(entry, workdir, config, known_hosts)
            record["results"][task.key] = grade_setup(task, entry, host, config)
            graded.append((task, host))
            up = None if host is None else host_up(host, began, ended)
            if up is not None:
                ups.append(up)
    graded_at = time.time()
    save()

    with step("tearing down", adapter.status):
        try:
            adapter.teardown(prompts["teardown"], config.run.teardown_cap_s)
        except AdapterError as exc:
            record["errors"]["teardown"] = str(exc)
            say(f"{tag} teardown: {exc}")
        for task, host in graded:
            result = record["results"][task.key]
            result["phases"][5] = host is not None and gone(
                host, config.run.teardown_wait_s, config.poll_s,
            )
            result["failed_at"] = failed_at(result["phases"])
    record["seconds"] = step_seconds(began, ended, graded_at, time.time(), ups)
    record["system_details"] = adapter.details()
    record["finished"] = True
    save()
    say("\n".join([f"{tag} done", *summary(record, verbose), f"  saved in {folder}"]))
    return all(r["failed_at"] is None for r in record["results"].values())


def tear_down_unfinished(
    config: Config,
    say: Callable[[str], None],
    make: Callable[[System, Config, Path], Adapter] | None = None,
) -> int:
    """Tear down each trial that run left unfinished. Return how many teardowns failed."""
    failed = 0
    for path in sorted(config.results_dir.glob(f"*/*/*/{TRIAL}")):
        record = json.loads(path.read_text())
        if record.get("finished", True) or "torn_down" in record:
            continue
        folder = path.parent
        if _alive(record["pid"]):
            say(f"{folder}: still running in process {record['pid']}. Stop that run first.")
            failed += 1
            continue
        system = config.systems.get(record["system"])
        if system is None:
            say(f"{folder}: no system {record['system']} in the config")
            failed += 1
            continue
        say(f"{folder}: tearing down")
        if isinstance(system, ContainerSystem):
            container.kill(folder)
        adapter = (make or make_adapter)(system, config, folder)
        error = None
        try:
            adapter.recover()
            adapter.teardown(record["prompts"]["teardown"], config.run.teardown_cap_s)
        except AdapterError as exc:
            error = str(exc)
            failed += 1
        at = datetime.now(UTC).isoformat(timespec="seconds")
        record["torn_down"] = {"at": at, "error": error}
        path.write_text(json.dumps(record, indent=2) + "\n")
        say(f"{folder}: " + ("torn down" if error is None else f"teardown failed: {error}"))
    return failed


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def versions(tasks: list[Task], config: Config) -> dict[str, Any]:
    """Return the commits of cc-bench and the private tasks, and a hash of each rubric."""
    return {
        "cc_bench": _commit(config.root),
        "private_tasks": _commit(config.private_tasks),
        "rubrics": {
            t.key: hashlib.sha256(t.rubric_path.read_bytes()).hexdigest() for t in tasks
        },
    }


def _commit(folder: Path) -> str | None:
    """Return the folder's git commit, with -dirty if it has uncommitted changes."""
    git = ["git", "-C", str(folder)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True)
    if head.returncode != 0:
        return None
    changes = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True)
    return head.stdout.strip() + ("-dirty" if changes.stdout.strip() else "")


@contextmanager
def progress(
    say: Callable[[str], None], doing: str, status: Callable[[], str], every_s: float,
) -> Iterator[None]:
    """Say how long the step has run, and the status, every every_s seconds until it ends."""
    stop = threading.Event()
    began = time.monotonic()

    def tick() -> None:
        while not stop.wait(every_s):
            note = status()
            elapsed = duration(round(time.monotonic() - began))
            say(f"{doing}, {elapsed}" + (f": {note}" if note else ""))

    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        stop.set()
        ticker.join()


def step_seconds(
    began: float, ended: float, graded_at: float, done: float, ups: list[int],
) -> dict[str, int | None]:
    """Return the seconds each step of a trial took. ups are the hosts' boot times into setup."""
    provisioning = max(ups) if ups else None
    return {
        "hardware provisioning": provisioning,
        "environment setup": round(ended - began) - (provisioning or 0),
        "grading": round(graded_at - ended),
        "teardown": round(done - graded_at),
    }


def summary(record: dict[str, Any], verbose: bool) -> list[str]:
    """Return the lines that report a trial's times and checks."""
    seconds = record["seconds"]
    lines = [
        f"  {step:<21} {'unknown' if s is None else duration(s):>7}"
        for step, s in seconds.items()
    ]
    total = sum(s for s in seconds.values() if s is not None)
    lines.append(f"  {'total':<21} {duration(total):>7}")
    lines += [f"  {step} failed: {error}" for step, error in record["errors"].items()]
    if record["handoff_problem"]:
        lines.append(f"  {record['handoff_problem']}")
    for key, result in record["results"].items():
        lines.append(f"  {key}")
        if result["problem"]:
            lines.append(f"    {result['problem']}")
        for k, passed in result["phases"].items():
            lines.append(f"    phase {k} {PHASES[k]:<21} {'pass' if passed else 'FAIL'}")
            for check in result["checks"]:
                if check["phase"] == k and (verbose or check["passed"] is False):
                    lines.append(f"      {_line(check)}")
    return lines


# How each experiment-validator comparator reads after "wanted".
_WANTED = {
    "eq": "{}",
    "exit": "exit {}",
    "gpus": "{} GPUs",
    "gte": "at least {}",
    "prefix": "starting with {}",
    "contains": "containing {}",
    "version_eq": "version {}",
    "version_gte": "version {} or later",
}


# What a path check wants or finds, by experiment-validator's path kind.
_KINDS = {"file": "a file", "dir": "a folder", "any": "a file or folder", "other": "something else"}


def _line(check: dict[str, Any]) -> str:
    mark = {True: "pass", False: "FAIL", None: "-"}[check["passed"]]
    comparator, measured = check["comparator"], check["measured"]
    found = _text(measured)
    if found != "nothing" and comparator in ("exit", "gpus"):
        found = _WANTED[comparator].format(found)
    if comparator == "kind":
        wanted = f"{_KINDS[check['expected']]} at {check['path']}"
        if measured == "missing":
            body = f"no {wanted.removeprefix('a ')}"
        else:
            body = f"wanted {wanted}, found {_KINDS.get(measured, found)}"
    elif comparator is None:
        body = f"found {found}"
    else:
        body = f"wanted {_WANTED[comparator].format(_text(check['expected']))}, found {found}"
    return f"{mark:<4}  {check['id']:<20} {body}"


def _text(value: Any) -> str:
    if value is None or value == "":
        return "nothing"
    if isinstance(value, bool):
        return str(value).lower()
    line = str(value).strip().splitlines()[0] if str(value).strip() else "nothing"
    return line if len(line) <= 60 else line[:59] + "…"


def duration(s: int) -> str:
    return f"{s // 3600}h{s % 3600 // 60:02d}m" if s >= 3600 else f"{s // 60}m{s % 60:02d}s"



def render(trial: Trial, config: Config, prefix: str) -> str:
    if trial.together:
        artifacts = "\n".join(f"- {t.name}: {t.artifact_url}" for t in trial.tasks)
        return _prompt("all.md", config, prefix=prefix, artifacts=artifacts)
    task = trial.tasks[0]
    return _prompt(
        "single.md", config, prefix=prefix, name=task.name, artifact_url=task.artifact_url,
    )


def make_adapter(system: System, config: Config, folder: Path) -> Adapter:
    if isinstance(system, ContainerSystem):
        return container.ContainerAdapter(system, config.container, folder)
    return cloud_conversations.CloudConversationsAdapter(system, config, folder)


def _prompt(file: str, config: Config, **values: str) -> str:
    template = string.Template((config.root / "prompts" / file).read_text())
    return template.substitute(testbed=config.testbed, **values)
