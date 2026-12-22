import subprocess
from pathlib import Path
from typing import Any

import pytest

from cc_bench import host
from cc_bench.config import load_config
from cc_bench.grade import entry_for, failed_at, gone, grade_setup, host_for, host_up, read_handoff
from cc_bench.host import SSH_FAILED, Ran
from cc_bench.tasks import Task

CONFIG = load_config(Path(__file__).parents[1] / "etc" / "config.toml")

RUBRIC = """
[[checks]]
id = "ubuntu"
stage = "hardware"
description = "Ubuntu 22.04 is installed"
kind = "os_release"
expect = { prefix = "Ubuntu 22.04" }

[[checks]]
id = "env"
stage = "env_setup"
description = "The environment is installed"
kind = "path"
path = "/opt/env"
expect = { kind = "dir" }

[[checks]]
id = "tools"
stage = "env_setup"
description = "The tools are installed"
kind = "path"
path = "/opt/tools"
expect = { kind = "dir" }

[[checks]]
id = "built"
stage = "artifact_build"
description = "The artifact is built"
kind = "path"
path = "{repo}/build/demo"
expect = { kind = "file" }
"""

FACTS = (
    "cpu_arch=x86_64\ncpu_count=8\nmem_gb=16\ndisk_gb=200\nkernel=5.15.0\ngpu_model=\n"
    "gpu_count=0\ndns_resolves=true\nos_release=Ubuntu 22.04\n"
)

ENTRY = {"artifact": "demo", "ssh": "cc@192.0.2.10", "key": "id", "repo": "/home/cc/demo"}


class ProbedHost:
    """A host whose rubric run reports the given facts."""

    def __init__(self, facts: str, answers: list[int] | None = None) -> None:
        self.facts = facts
        self.answers = answers or [0]
        self.stdin = ""

    def run(self, command: str, stdin: str = "", timeout_s: float = 60) -> Ran:
        if command == "HISTFILE=/dev/null bash -l -i -s":
            self.stdin = stdin
            return Ran(0, self.facts, "")
        return Ran(self.answers.pop(0), "", "")

    def fetch(self, url: str, dest: str, timeout_s: float) -> Ran:
        return Ran(0, "", "")


def demo_task(tmp_path: Path) -> Task:
    (tmp_path / "rubric.toml").write_text(RUBRIC)
    return Task(
        "demo", "demo", "https://example.org/demo", "A demo", 600,
        tmp_path / "rubric.toml", tmp_path / "setup.sh",
    )


def test_grades_each_phase_and_fails_at_the_first_failure(tmp_path: Path) -> None:
    host = ProbedHost(FACTS + "env=missing\ntools=dir\nbuilt=file\n")

    graded = grade_setup(demo_task(tmp_path), ENTRY, host, CONFIG)

    assert graded["phases"] == {1: True, 2: False, 3: True, 4: True}
    assert "/home/cc/demo/build/demo" in host.stdin
    assert graded["checks"][-3] == {
        "id": "env", "phase": 2, "description": "The environment is installed",
        "comparator": "kind", "expected": "dir", "path": "/opt/env",
        "passed": False, "measured": "missing",
    }
    assert failed_at({**graded["phases"], 5: True}) == 2


def test_fails_phase_4_if_the_handoff_names_no_repo(tmp_path: Path) -> None:
    host = ProbedHost(FACTS + "env=dir\ntools=dir\nbuilt=file\n")

    graded = grade_setup(demo_task(tmp_path), {**ENTRY, "repo": ""}, host, CONFIG)

    assert graded["phases"] == {1: True, 2: True, 3: True, 4: False}


def test_refuses_a_key_outside_the_workdir(tmp_path: Path) -> None:
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (tmp_path / "id").write_text("key")

    assert host_for({**ENTRY, "key": "../id"}, workdir, CONFIG, tmp_path / "known_hosts") is None


def test_matches_entries_by_artifact_unless_the_trial_has_one_task(tmp_path: Path) -> None:
    task = demo_task(tmp_path)
    other = {**ENTRY, "artifact": "Something else"}

    assert entry_for(task, [other], single=True) is other
    assert entry_for(task, [other], single=False) is None


def test_reports_a_missing_handoff(tmp_path: Path) -> None:
    assert read_handoff(tmp_path) == ([], "the system wrote no handoff.json")


def test_passes_teardown_once_ssh_stops_answering() -> None:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    host = ProbedHost("", answers=[0, 0, SSH_FAILED])

    assert gone(host, wait_s=60, poll_s=10, sleep=sleep, clock=lambda: now[0])
    assert now[0] == 20
    assert not gone(ProbedHost("", answers=[0] * 9), wait_s=60, poll_s=30, sleep=sleep,
                    clock=lambda: now[0])


class KeyedHost:
    """A host whose SSH host key was made at a known time."""

    def run(self, command: str, stdin: str = "", timeout_s: float = 60) -> Ran:
        if command == "stat -c %Y /etc/ssh/ssh_host_ed25519_key.pub":
            return Ran(0, "1766341200\n", "")
        return Ran(1, "", "stat: cannot statx")

    def fetch(self, url: str, dest: str, timeout_s: float) -> Ran:
        return Ran(0, "", "")


def test_times_the_first_boot_from_the_ssh_host_key() -> None:
    assert host_up(KeyedHost(), began=1766340838, ended=1766342600) == 362


def test_leaves_out_a_host_booted_before_setup() -> None:
    assert host_up(KeyedHost(), began=1766341300, ended=1766342600) is None


def test_connects_through_the_jump_host_with_the_same_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (workdir / "id").write_text("key")
    commands: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(host.subprocess, "run", fake_run)
    entry = {**ENTRY, "ssh": "cc@10.0.0.5", "jump": "cc@192.0.2.20"}
    found = host_for(entry, workdir, CONFIG, tmp_path / "known_hosts")
    assert found is not None

    found.run("true")

    key, known = workdir / "id", tmp_path / "known_hosts"
    assert commands[0][-4:] == [
        f"ProxyCommand=ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new "
        f"-o ConnectTimeout=10 -o UserKnownHostsFile={known} -i {key} -o IdentitiesOnly=yes "
        "-W %h:%p cc@192.0.2.20",
        "--", "cc@10.0.0.5", "true",
    ]


def test_refuses_a_jump_host_with_no_user(tmp_path: Path) -> None:
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (workdir / "id").write_text("key")

    entry = {**ENTRY, "jump": "192.0.2.20"}
    assert host_for(entry, workdir, CONFIG, tmp_path / "known_hosts") is None
