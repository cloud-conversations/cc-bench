import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from cc_bench import container
from cc_bench.config import ContainerSettings, ContainerSystem, Mount
from cc_bench.container import ContainerAdapter

SYSTEM = ContainerSystem("claude-code", "plain", "claude-opus-5-5")
SETTINGS = ContainerSettings(
    "cc-bench-agent", ("ANTHROPIC_API_KEY",),
    (Mount(Path("/secrets/clouds.yaml"), "/home/agent/.config/openstack/clouds.yaml"),),
)


def adapter(tmp_path: Path) -> ContainerAdapter:
    (tmp_path / "workdir").mkdir()
    return ContainerAdapter(SYSTEM, SETTINGS, tmp_path)


def test_mounts_only_the_workdir_the_config_folder_and_the_configured_files(
    tmp_path: Path,
) -> None:
    command = adapter(tmp_path).command(["Set it up."])

    mounts = [command[i + 1] for i, arg in enumerate(command) if arg == "--mount"]
    assert mounts == [
        f"type=bind,src={tmp_path / 'workdir'},dst=/work",
        f"type=bind,src={tmp_path / 'claude'},dst=/home/agent/.claude",
        "type=bind,src=/secrets/clouds.yaml,"
        "dst=/home/agent/.config/openstack/clouds.yaml,readonly",
    ]
    assert not any(arg.startswith(("-v", "--volume")) for arg in command)


def test_teardown_resumes_the_setup_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        kwargs["stdout"].write('{"type":"system","subtype":"init","session_id":"s-1"}\n')
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(container.subprocess, "run", fake_run)
    agent = adapter(tmp_path)

    agent.setup("Set it up.", [], 60)
    agent.teardown("Tear it down.", 60)

    assert commands[1][-3:] == ["--resume", "s-1", "Tear it down."]


def test_status_is_the_agents_latest_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = [
        "The CLI is installed.",
        "The lease is active. Next I'll launch the bare-metal instance with CC-Ubuntu24.04 "
        "and wait for it to boot.\n\nIt takes about ten minutes.",
    ]

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        for text in said:
            kwargs["stdout"].write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "text", "text": text}, {"type": "tool_use", "name": "Bash"},
            ]}}) + "\n")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(container.subprocess, "run", fake_run)
    agent = adapter(tmp_path)
    agent.setup("Set it up.", [], 60)

    assert agent.status() == (
        "The lease is active. Next I'll launch the bare-metal instance with CC-Ubuntu24.04 "
        "and wait for it t…"
    )


IMAGE = {"Id": "sha256:abc", "Config": {"Labels": {
    "cc-bench.claude-code": "2.1.353", "cc-bench.testbed-skills": "9982f5d",
}}}


def test_details_record_the_image_versions_and_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(args, 0, json.dumps([IMAGE]), "")
        kwargs["stdout"].write(json.dumps({
            "type": "result", "total_cost_usd": 0.51, "num_turns": 24,
            "usage": {"input_tokens": 30, "output_tokens": 9000,
                      "cache_creation_input_tokens": 400, "cache_read_input_tokens": 70000},
        }) + "\n")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(container.subprocess, "run", fake_run)
    agent = adapter(tmp_path)
    agent.setup("Set it up.", [], 60)

    assert agent.details() == {
        "adapter": "container", "model": "claude-opus-5-5", "claude_config": "plain",
        "image": "cc-bench-agent", "image_id": "sha256:abc",
        "claude_code": "2.1.353", "testbed_skills": "9982f5d",
        "usage": {
            "setup": {"cost_usd": 0.51, "turns": 24, "input_tokens": 30, "output_tokens": 9000,
                      "cache_creation_input_tokens": 400, "cache_read_input_tokens": 70000},
            "teardown": None,
        },
    }


def test_preflight_asks_to_rebuild_an_image_without_version_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unlabelled = {"Id": "sha256:abc", "Config": {"Labels": None}}
    monkeypatch.setattr(container.subprocess, "run", lambda args, **_: (
        subprocess.CompletedProcess(args, 0, json.dumps([unlabelled]), "")
    ))

    assert container.preflight(SETTINGS) == (
        "the image cc-bench-agent has no version labels: rebuild it as the README says"
    )


def test_a_new_process_resumes_the_saved_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(container.subprocess, "run", fake_run)
    agent = adapter(tmp_path)
    (tmp_path / "setup.jsonl").write_text(
        '{"type":"system","subtype":"init","session_id":"s-1"}\n'
    )

    agent.recover()
    agent.teardown("Tear it down.", 60)

    assert commands[0][-3:] == ["--resume", "s-1", "Tear it down."]
