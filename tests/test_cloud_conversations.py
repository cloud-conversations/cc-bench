import json
from pathlib import Path
from typing import Any

import pytest

from cc_bench.cloud_conversations import CloudConversationsAdapter, repository_for
from cc_bench.config import CloudConversationsSystem, load_config
from cc_bench.tasks import Task

CONFIG = load_config(Path(__file__).parents[1] / "etc" / "config.toml")
SYSTEM = CloudConversationsSystem("cloud-conversations", "http://localhost:8080/api", 3)
INSTANCE = {"kind": "instance", "provider_id": "i-1", "site": "CHI@TACC"}


class FakeService:
    """A chat that offers a description once the user answers its first reply."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.sent: list[str] = []
        self.built: list[dict[str, Any]] = []
        self.released: list[Any] = []
        self.deleted: list[str] = []
        self.held = [INSTANCE]
        self.states = ["passed"]

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        if (method, path) == ("POST", "/threads"):
            return {"thread_id": "t-1"}
        if path == "/threads/t-1/messages":
            self.sent.append(body["text"] if body else "")
            if len(self.sent) == 2:
                for version in (1, 2):
                    self.messages.append({
                        "role": "assistant", "kind": "description",
                        "description_id": "d-1", "description_version": version,
                    })
            return {}
        if path == "/threads/t-1" and method == "GET":
            runs = []
            if self.built:
                state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
                runs = [{"run_id": "r-1", "state": state}]
            return {"messages": self.messages, "jobs": [], "runs": runs, "versions": [
                {"description_id": "d-1", "version": v, "requirements": {"items": [
                    {"key": "repository", "value": {
                        "url": f"https://example.org/demo-v{v}.git", "ref": "main",
                        "path": f"demo-v{v}",
                    }},
                    {"key": "pip_package", "value": "numpy"},
                ]}} for v in (1, 2)
            ]}
        if path == "/threads/t-1/builds":
            self.built.append(body or {})
            return {}
        if path == "/runs/r-1" and method == "GET":
            return {
                "state": "passed", "live_resources": self.held,
                "connection": {"host": "192.0.2.10", "user": "cc", "port": 22},
            }
        if path == "/runs/r-1/teardown":
            self.released.append(body)
            self.held = []
            return {}
        if method == "DELETE":
            self.deleted.append(path)
        return {}


def test_answers_until_offered_a_description_then_builds_and_releases_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "workdir").mkdir()
    service = FakeService()
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    adapter = CloudConversationsAdapter(
        SYSTEM, CONFIG, tmp_path, sleep=sleep, clock=lambda: now[0],
    )
    monkeypatch.setattr(adapter, "client", service)
    monkeypatch.setattr(
        adapter, "_find_repo", lambda target, task, repository: f"/home/cc/{repository['path']}",
    )
    task = Task("demo", "demo", "https://example.org/demo", "A demo", 600, tmp_path, tmp_path)

    adapter.setup("Set up demo.", [task], 600)
    adapter.teardown("Tear it down.", 600)

    assert service.sent == ["Set up demo.", "Choose for me."]
    assert service.built == [{"description_id": "d-1", "version": 2}]
    assert json.loads((tmp_path / "workdir" / "handoff.json").read_text()) == {"hosts": [
        {"artifact": "demo", "ssh": "cc@192.0.2.10", "key": "cc-bench-key",
         "repo": "/home/cc/demo-v2"},
    ]}
    assert service.released == [{"resources": [INSTANCE]}]
    assert service.deleted == [f"/keys/cc-bench-{tmp_path.name}?at_sites=true"]
    assert adapter.details() == {
        "adapter": "cloud-conversations", "url": SYSTEM.url, "max_exchanges": SYSTEM.max_exchanges,
        "thread": "t-1", "runs": ["r-1"],
    }


def test_reports_the_run_state_while_a_build_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "workdir").mkdir()
    service = FakeService()
    service.states = ["provisioning", "passed"]
    statuses: list[str] = []
    adapter = CloudConversationsAdapter(
        SYSTEM, CONFIG, tmp_path, sleep=lambda _: statuses.append(adapter.status()),
    )
    monkeypatch.setattr(adapter, "client", service)
    monkeypatch.setattr(adapter, "_find_repo", lambda target, task, repository: None)
    task = Task("demo", "demo", "https://example.org/demo", "A demo", 600, tmp_path, tmp_path)

    adapter.setup("Set up demo.", [task], 600)

    assert statuses == ["waiting for the build (provisioning)"]


def test_picks_the_repository_named_like_the_task() -> None:
    task = Task("rfuse", "rfuse", "https://example.org/rfuse", "rfuse", 600, Path(), Path())
    libfuse = {"url": "https://example.org/libfuse.git", "ref": "main", "path": "libfuse"}
    rfuse = {"url": "https://example.org/RFUSE.git", "ref": "main", "path": "RFUSE"}

    assert repository_for(task, [libfuse, rfuse]) is rfuse
    assert repository_for(task, [libfuse]) is libfuse
    assert repository_for(task, [libfuse, libfuse]) is None


def test_a_new_process_releases_every_run_in_the_chat_and_deletes_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "workdir").mkdir()
    service = FakeService()
    first = CloudConversationsAdapter(SYSTEM, CONFIG, tmp_path, sleep=lambda _: None)
    monkeypatch.setattr(first, "client", service)
    monkeypatch.setattr(first, "_find_repo", lambda target, task, repository: None)
    task = Task("demo", "demo", "https://example.org/demo", "A demo", 600, tmp_path, tmp_path)
    first.setup("Set up demo.", [task], 600)

    later = CloudConversationsAdapter(SYSTEM, CONFIG, tmp_path, sleep=lambda _: None)
    monkeypatch.setattr(later, "client", service)
    later.recover()
    later.teardown("Tear it down.", 600)

    assert service.released == [{"resources": [INSTANCE]}]
    assert service.deleted == [f"/keys/cc-bench-{tmp_path.name}?at_sites=true"]
