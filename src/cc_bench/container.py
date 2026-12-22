"""Run a CLI agent in a Docker container that sees only the trial's workdir."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from cc_bench.adapter import AdapterError
from cc_bench.config import ContainerSettings, ContainerSystem
from cc_bench.tasks import Task

HOME = "/home/agent"
# Image labels holding the versions the agent image was built with.
LABELS = {"claude_code": "cc-bench.claude-code", "testbed_skills": "cc-bench.testbed-skills"}


def preflight(settings: ContainerSettings) -> str | None:
    """Return what to fix before running trials in the container."""
    image = _inspect(settings.image)
    if image is None:
        return f"no Docker image {settings.image}: build it as the README says"
    if not all(_labels(image).get(label) for label in LABELS.values()):
        return f"the image {settings.image} has no version labels: rebuild it as the README says"
    for mount in settings.mounts:
        if not mount.src.exists():
            return f"{mount.src} does not exist: create it or remove it from container.mounts"
    if not any(os.environ.get(name) for name in settings.env):
        return f"set one of {', '.join(settings.env)} for the agent to log in with"
    return None


class ContainerAdapter:
    def __init__(self, system: ContainerSystem, settings: ContainerSettings, trial: Path) -> None:
        self.system = system
        self.settings = settings
        self.trial = trial
        self.session: str | None = None
        self.log: Path | None = None

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        log = self.trial / "setup.jsonl"
        try:
            self._claude([prompt], log, time_cap_s)
        finally:
            self.session = _session(log)

    def recover(self) -> None:
        self.session = _session(self.trial / "setup.jsonl")

    def teardown(self, prompt: str, time_cap_s: int) -> None:
        if self.session is None:
            raise AdapterError("setup recorded no session to resume")
        self._claude(["--resume", self.session, prompt], self.trial / "teardown.jsonl", time_cap_s)

    def status(self) -> str:
        """Return the agent's latest message."""
        if self.log is None:
            return ""
        texts = [
            c["text"] for e in _events(self.log) if e.get("type") == "assistant"
            for c in e["message"].get("content", []) if c.get("type") == "text"
        ]
        line = texts[-1].strip().splitlines()[0] if texts and texts[-1].strip() else ""
        return line if len(line) <= 100 else line[:99] + "…"

    def details(self) -> dict[str, Any]:
        image = _inspect(self.settings.image) or {}
        labels = _labels(image)
        return {
            "adapter": "container",
            "model": self.system.model,
            "claude_config": self.system.claude_config,
            "image": self.settings.image,
            "image_id": image.get("Id"),
            **{key: labels.get(label) for key, label in LABELS.items()},
            "usage": {step: _usage(self.trial / f"{step}.jsonl") for step in ("setup", "teardown")},
        }

    def command(self, claude_args: list[str]) -> list[str]:
        """The docker run command for one claude call."""
        args = [
            "docker", "run", "--rm", "--init", "--name", _name(self.trial),
            "-e", f"CLAUDE_CONFIG_DIR={HOME}/.claude",
            "-e", f"CC_BENCH_CLAUDE_CONFIG={self.system.claude_config}",
            "--mount", f"type=bind,src={self.trial / 'workdir'},dst=/work",
            "--mount", f"type=bind,src={self.trial / 'claude'},dst={HOME}/.claude",
        ]
        for name in self.settings.env:
            args += ["-e", name]
        for mount in self.settings.mounts:
            args += ["--mount", f"type=bind,src={mount.src},dst={mount.dst},readonly"]
        return [
            *args, "-w", "/work", self.settings.image,
            "claude", "-p", "--model", self.system.model, "--output-format", "stream-json",
            "--verbose", "--dangerously-skip-permissions", *claude_args,
        ]

    def _claude(self, claude_args: list[str], log: Path, time_cap_s: int) -> None:
        (self.trial / "claude").mkdir(exist_ok=True)
        self.log = log
        errors = log.with_suffix(".stderr")
        with log.open("w") as out, errors.open("w") as err:
            try:
                done = subprocess.run(
                    self.command(claude_args), stdout=out, stderr=err, timeout=time_cap_s,
                    start_new_session=True,
                )
            except subprocess.TimeoutExpired as exc:
                kill(self.trial)
                raise AdapterError(f"ran past the {time_cap_s} s time cap") from exc
        if done.returncode != 0:
            said = _result(log) or (errors.read_text().strip().splitlines() or ["no output"])[-1]
            raise AdapterError(f"claude exited {done.returncode}: {said}")


def kill(trial: Path) -> None:
    """Stop the trial's container, if it is running."""
    subprocess.run(["docker", "kill", _name(trial)], capture_output=True)


def _name(trial: Path) -> str:
    return f"cc-bench-{trial.name}"


def _inspect(image: str) -> dict[str, Any] | None:
    inspected = subprocess.run(
        ["docker", "image", "inspect", image], capture_output=True, text=True,
    )
    return json.loads(inspected.stdout)[0] if inspected.returncode == 0 else None


def _labels(image: dict[str, Any]) -> dict[str, str]:
    return (image.get("Config") or {}).get("Labels") or {}


def _usage(log: Path) -> dict[str, Any] | None:
    """Return the cost, turns and tokens from claude's final result event."""
    results = [e for e in _events(log) if e.get("type") == "result"]
    if not results:
        return None
    result = results[-1]
    tokens = result.get("usage") or {}
    return {
        "cost_usd": result.get("total_cost_usd"),
        "turns": result.get("num_turns"),
        **{k: tokens.get(k) for k in (
            "input_tokens", "output_tokens",
            "cache_creation_input_tokens", "cache_read_input_tokens",
        )},
    }


def _session(log: Path) -> str | None:
    sessions = [e["session_id"] for e in _events(log) if isinstance(e.get("session_id"), str)]
    return sessions[0] if sessions else None


def _result(log: Path) -> str | None:
    """The text of claude's final result event."""
    results = [e["result"] for e in _events(log) if isinstance(e.get("result"), str)]
    return results[-1] if results else None


def _events(log: Path) -> list[dict[str, Any]]:
    if not log.is_file():
        return []
    events = []
    for line in log.read_text().splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events
