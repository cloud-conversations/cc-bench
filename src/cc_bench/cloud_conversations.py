"""Drive a Cloud Conversations chat through its web API, as the chat page does."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

from cc_bench.adapter import AdapterError
from cc_bench.config import CloudConversationsSystem, Config
from cc_bench.grade import HANDOFF
from cc_bench.host import SshHost
from cc_bench.tasks import Task

# The environment variable holding a logged-in session cookie's value.
SESSION_ENV = "CC_BENCH_SESSION"
REPLY = "Choose for me."
KEY = "cc-bench-key"
# The file in the trial folder that holds the chat and key the adapter made.
STATE = "cloud-conversations.json"
# Run states the chat page stops polling at.
FINISHED = ("passed", "failed", "abandoned")


def preflight(system: CloudConversationsSystem) -> str | None:
    """Return what to fix before running trials against the service."""
    if not os.environ.get(SESSION_ENV):
        return f"set {SESSION_ENV} to the session cookie of a user logged in at {system.url}"
    try:
        _Client(system.url).call("GET", "/me")
    except AdapterError as exc:
        return str(exc)
    return None


class CloudConversationsAdapter:
    def __init__(
        self,
        system: CloudConversationsSystem,
        config: Config,
        trial: Path,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.system = system
        self.config = config
        self.trial = trial
        self.workdir = trial / "workdir"
        self.client = _Client(system.url)
        self.sleep = sleep
        self.clock = clock
        self.key_name = f"cc-bench-{trial.name}"
        self.thread: str | None = None
        self.runs: list[str] = []
        self.key_imported = False
        self.doing = ""

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        deadline = self.clock() + time_cap_s
        key = self.workdir / KEY
        made = subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", self.key_name, "-f", str(key)],
            capture_output=True, text=True,
        )
        if made.returncode != 0:
            raise AdapterError(f"ssh-keygen failed: {made.stderr.strip()}")
        call = self.client.call
        call("POST", "/keys", {
            "name": self.key_name, "public_key": key.with_suffix(".pub").read_text().strip(),
        })
        self.key_imported = True
        self._save()
        thread = call("POST", "/threads")["thread_id"]
        self.thread = thread
        self._save()
        call("PATCH", f"/threads/{thread}", {"ssh_key_ref": self.key_name})
        self._say(thread, prompt, deadline)
        for _ in range(self.system.max_exchanges):
            versions = latest_versions(call("GET", f"/threads/{thread}")["messages"])
            if versions:
                break
            self._say(thread, REPLY, deadline)
        else:
            raise AdapterError(f"no description after {self.system.max_exchanges} replies")
        for description_id, number in versions.items():
            self._build(thread, description_id, number, deadline)
        built = call("GET", f"/threads/{thread}")["versions"]
        self._write_handoff(self._hosts(), tasks, repositories(built, versions))

    def recover(self) -> None:
        path = self.trial / STATE
        if path.is_file():
            state = json.loads(path.read_text())
            self.thread, self.key_imported = state["thread"], state["key_imported"]

    def teardown(self, prompt: str, time_cap_s: int) -> None:
        deadline = self.clock() + time_cap_s
        runs = self.client.call("GET", f"/threads/{self.thread}")["runs"] if self.thread else []
        for run_id in [r["run_id"] for r in runs]:
            held = self.client.call("GET", f"/runs/{run_id}")["live_resources"]
            if held:
                self.client.call("POST", f"/runs/{run_id}/teardown", {"resources": held})
            while self.client.call("GET", f"/runs/{run_id}")["live_resources"]:
                self._wait(deadline, "the release")
        if self.key_imported:
            self.client.call("DELETE", f"/keys/{self.key_name}?at_sites=true")

    def status(self) -> str:
        return self.doing

    def details(self) -> dict[str, Any]:
        return {
            "adapter": "cloud-conversations",
            "url": self.system.url,
            "max_exchanges": self.system.max_exchanges,
            "thread": self.thread,
            "runs": self.runs,
        }

    def _save(self) -> None:
        state = {"thread": self.thread, "key_imported": self.key_imported}
        (self.trial / STATE).write_text(json.dumps(state) + "\n")

    def _say(self, thread: str, text: str, deadline: float) -> None:
        self.client.call("POST", f"/threads/{thread}/messages", {"text": text})
        while self.client.call("GET", f"/threads/{thread}")["jobs"]:
            self._wait(deadline, "the reply")

    def _build(self, thread: str, description_id: str, number: int, deadline: float) -> None:
        before = {r["run_id"] for r in self.client.call("GET", f"/threads/{thread}")["runs"]}
        self.client.call(
            "POST", f"/threads/{thread}/builds",
            {"description_id": description_id, "version": number},
        )
        while True:
            seen = self.client.call("GET", f"/threads/{thread}")
            new = [r for r in seen["runs"] if r["run_id"] not in before]
            building = any(j["kind"] == "build" for j in seen["jobs"])
            if new and not building and new[0]["state"] in FINISHED:
                self.runs.append(new[0]["run_id"])
                return
            if not new and not building:
                raise AdapterError(f"the build of {description_id} v{number} ended without a run")
            self._wait(deadline, f"the build ({new[0]['state']})" if new else "the build")

    def _hosts(self) -> list[str]:
        hosts = []
        for run_id in self.runs:
            run = self.client.call("GET", f"/runs/{run_id}")
            if ready(run):
                c = run["connection"]
                hosts.append(f"{c['user']}@{c['host']}" if c["port"] == 22 else (
                    f"ssh://{c['user']}@{c['host']}:{c['port']}"
                ))
        return hosts

    def _write_handoff(
        self, hosts: list[str], tasks: list[Task], repos: list[dict[str, str]],
    ) -> None:
        entries = []
        for task in tasks:
            for target in hosts:
                repo = self._find_repo(target, task, repository_for(task, repos))
                if repo is not None or (len(tasks) == 1 and len(hosts) == 1):
                    entries.append(
                        {"artifact": task.name, "ssh": target, "key": KEY, "repo": repo or ""}
                    )
                    break
        (self.workdir / HANDOFF).write_text(json.dumps({"hosts": entries}, indent=2) + "\n")

    def _find_repo(
        self, target: str, task: Task, repository: dict[str, str] | None,
    ) -> str | None:
        """Return the repo's folder on the host, or a folder named like the task."""
        host = SshHost(
            target, self.workdir / KEY, self.config.ssh_connect_timeout_s,
            self.trial / "known_hosts",
        )
        if repository is not None:
            folder = f'"$HOME"/{shlex.quote(repository["path"])}'
            found = host.run(f'[ -d {folder} ] && cd {folder} && pwd')
            if found.stdout.strip():
                return found.stdout.strip()
        pattern = shlex.quote(f"*{task.name}*")
        found = host.run(f"find ~ -maxdepth 3 -type d -iname {pattern} -print -quit")
        return found.stdout.strip() or None

    def _wait(self, deadline: float, what: str) -> None:
        self.doing = f"waiting for {what}"
        if self.clock() >= deadline:
            raise AdapterError(f"ran past the time cap waiting for {what}")
        self.sleep(self.config.poll_s)


def latest_versions(messages: list[dict[str, Any]]) -> dict[str, int]:
    """The newest version of each description the chat offered to build."""
    latest: dict[str, int] = {}
    for m in messages:
        if m["role"] == "assistant" and m["kind"] == "description" and m["description_id"]:
            latest[m["description_id"]] = max(
                latest.get(m["description_id"], 0), m["description_version"],
            )
    return latest


def repositories(built: list[dict[str, Any]], versions: dict[str, int]) -> list[dict[str, str]]:
    """The repository install items of the versions the adapter approved."""
    return [
        item["value"]
        for v in built if versions.get(v["description_id"]) == v["version"]
        for item in v["requirements"]["items"] if item["key"] == "repository"
    ]


def repository_for(task: Task, repos: list[dict[str, str]]) -> dict[str, str] | None:
    """The repository named like the task, or the only one."""
    named = [r for r in repos if task.name.lower() in r["url"].lower()]
    if named:
        return named[0]
    return repos[0] if len(repos) == 1 else None


def ready(run: dict[str, Any]) -> bool:
    """Return whether the run left a host to log in to."""
    return (
        run["state"] == "passed"
        and run["connection"] is not None
        and any(r["kind"] == "instance" for r in run["live_resources"])
    )


class _Client:
    def __init__(self, url: str) -> None:
        self.url = url
        parts = urllib.parse.urlsplit(url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.cookie = "__Host-cc_session" if parts.scheme == "https" else "cc_session"

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        request = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={
                "Cookie": f"{self.cookie}={os.environ.get(SESSION_ENV, '')}",
                "Origin": self.origin,
                "Content-Type": "application/json",
                "User-Agent": f"cc-bench/{version('cc-bench')}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace").strip()
            raise AdapterError(f"{method} {self.url}{path}: {exc.code} {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AdapterError(f"{method} {self.url}{path}: {exc}") from exc
        try:
            return json.loads(text) if text else None
        except ValueError as exc:
            raise AdapterError(f"{method} {self.url}{path}: the reply is not JSON") from exc
