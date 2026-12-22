from dataclasses import replace
from pathlib import Path

from cc_bench.config import ValidateSettings, load_config
from cc_bench.host import SSH_FAILED, Ran
from cc_bench.tasks import Task
from cc_bench.validate import validate

RUBRIC = """
[[checks]]
id = "ubuntu"
stage = "hardware"
description = "Ubuntu 22.04 is installed"
kind = "os_release"
expect = { prefix = "Ubuntu 22.04" }

[[checks]]
id = "built"
stage = "artifact_build"
description = "The artifact is built"
kind = "path"
path = "{repo}/build/demo"
expect = { kind = "file" }
"""

HOST = "cpu_arch=x86_64\ncpu_count=8\nmem_gb=16\ndisk_gb=200\nkernel=5.15.0\ngpu_model=\n"
HOST += "gpu_count=0\ndns_resolves=true\nos_release=Ubuntu 22.04\n"

CONFIG = replace(
    load_config(Path(__file__).parents[1] / "etc" / "config.toml"),
    poll_s=1,
    validate=ValidateSettings(setup_timeout_s=3600, setup_starts=3, fetch_timeout_s=60),
)

DATA_URL = "https://example.org/data.tar.gz"


class FakeHost:
    """A node whose setup.sh reports the given states, one per status check."""

    def __init__(
        self,
        states: list[str],
        built_before: bool = False,
        os: str = "Ubuntu 22.04",
        log: str = "make: *** [all] Error 2\n",
        fetch_error: str = "",
    ) -> None:
        self.states = states
        self.log = log
        self.fetch_error = fetch_error
        self.fetched: list[tuple[str, str]] = []
        self.os = os
        self.built = built_before
        self.boot = "boot-1"
        self.commands: list[str] = []

    def run(self, command: str, stdin: str = "", timeout_s: float = 60) -> Ran:
        self.commands.append(command)
        if command.startswith("printf"):
            return Ran(0, "/home/cc", "")
        if command == "HISTFILE=/dev/null bash -l -i -s":
            assert "/home/cc/demo/build/demo" in stdin
            facts = HOST.replace("Ubuntu 22.04", self.os)
            return Ran(0, facts + f"built={'file' if self.built else 'missing'}\n", "")
        if command.startswith("cat /proc/sys/kernel/random/boot_id"):
            state = self.states.pop(0)
            if state == "down":
                return Ran(SSH_FAILED, "", "Connection refused")
            if state == "0":
                self.built = True
            return Ran(0, f"{self.boot}\n{state}\n", "")
        if command.endswith("sudo systemctl reboot"):
            self.boot = "boot-2"
        if command.startswith("tail"):
            return Ran(0, self.log, "")
        if command == "cat ~/cc-bench-fetch":
            return Ran(0, f"{DATA_URL} /home/cc/demo/data.tar.gz\n", "")
        return Ran(0, "", "")

    def fetch(self, url: str, dest: str, timeout_s: float) -> Ran:
        if self.fetch_error:
            return Ran(22, "", self.fetch_error)
        self.fetched.append((url, dest))
        return Ran(0, "", "")


def demo_task(tmp_path: Path) -> Task:
    (tmp_path / "rubric.toml").write_text(RUBRIC)
    (tmp_path / "setup.sh").write_text("make\n")
    return Task(
        "demo", "demo", "https://example.org/demo", "A demo", 600,
        tmp_path / "rubric.toml", tmp_path / "setup.sh",
    )


def run(task: Task, host: FakeHost) -> list[str]:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return validate(task, host, CONFIG, say=lambda _: None, sleep=sleep, clock=lambda: now[0])


def test_reruns_setup_after_the_reboot_it_asks_for(tmp_path: Path) -> None:
    host = FakeHost(["running", "100", "down", "running", "0"])

    assert run(demo_task(tmp_path), host) == []
    assert sum("setsid" in c for c in host.commands) == 2
    assert sum(c.endswith("sudo systemctl reboot") for c in host.commands) == 1


def test_rejects_a_node_that_fails_a_hardware_check(tmp_path: Path) -> None:
    host = FakeHost([], os="Ubuntu 20.04")

    assert run(demo_task(tmp_path), host) == [
        "phase 1 check ubuntu fails on this node: lease hardware that passes it",
    ]


def test_rejects_a_build_check_that_passes_on_a_fresh_node(tmp_path: Path) -> None:
    host = FakeHost([], built_before=True)

    assert run(demo_task(tmp_path), host) == [
        "phase 3 check built passes before setup.sh: make it fail on a fresh node",
    ]


def test_reports_the_log_when_setup_fails(tmp_path: Path) -> None:
    host = FakeHost(["running", "2"])

    assert run(demo_task(tmp_path), host) == [
        "setup.sh exited 2. The end of ~/cc-bench-setup.log:\nmake: *** [all] Error 2\n",
    ]


def test_gives_up_after_setup_starts(tmp_path: Path) -> None:
    assert run(demo_task(tmp_path), FakeHost(["stopped"] * 3)) == [
        "setup.sh started 3 times without finishing: raise validate.setup_starts",
    ]


def test_copies_a_file_the_host_cannot_download(tmp_path: Path) -> None:
    host = FakeHost(["running", "101", "running", "0"])

    assert run(demo_task(tmp_path), host) == []
    assert host.fetched == [(DATA_URL, "/home/cc/demo/data.tar.gz")]
    assert sum("setsid" in c for c in host.commands) == 2


def test_reports_both_errors_when_neither_side_can_download(tmp_path: Path) -> None:
    error = "curl: (22) The requested URL returned error: 403"
    host = FakeHost(["101"], log=error + "\n", fetch_error=error)

    assert run(demo_task(tmp_path), host) == [
        f"neither the host nor this machine could download {DATA_URL}.\n"
        f"The host:\n{error}\nThis machine:\n{error}\n"
        "Run validate again if the error may be transient. "
        "Otherwise copy the file to /home/cc/demo/data.tar.gz on the host and run validate again.",
    ]
