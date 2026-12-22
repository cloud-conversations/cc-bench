import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cc_bench import run
from cc_bench.adapter import Adapter, AdapterError
from cc_bench.config import Config, System, load_config
from cc_bench.report import report
from cc_bench.run import (
    Trial,
    progress,
    render,
    run_trial,
    run_trials,
    step_seconds,
    stop_now,
    summary,
    tear_down_unfinished,
    trial_folder,
    versions,
)
from cc_bench.tasks import Task

CONFIG = load_config(Path(__file__).parents[1] / "etc" / "config.toml")
RUBRIC = Path(__file__).parents[1] / "tasks" / "marconi" / "rubric.toml"
TASKS = [
    Task("demo", "demo", "https://example.org/demo", "A demo", 600, RUBRIC, Path()),
    Task("other", "Other", "https://example.org/other", "Another", 600, RUBRIC, Path()),
]


class BrokenAdapter:
    """A system that fails to set anything up and has nothing to tear down."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.recovered = False

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        self.prompts.append(prompt)
        raise AdapterError("claude exited 1: out of credit")

    def recover(self) -> None:
        self.recovered = True

    def teardown(self, prompt: str, time_cap_s: int) -> None:
        self.prompts.append(prompt)

    def status(self) -> str:
        return ""

    def details(self) -> dict[str, Any]:
        return {"adapter": "broken"}


def test_records_a_failed_setup_as_phase_0(tmp_path: Path) -> None:
    config = replace(CONFIG, results_dir=tmp_path)
    broken = BrokenAdapter()

    def make(system: System, config: Config, folder: Path) -> Adapter:
        return broken

    trial = Trial(config.systems["claude-code"], TASKS[:1], together=False)
    said: list[str] = []
    folder = trial_folder(trial, config)
    passed = run_trial(trial, folder, config, said.append, make)

    record = json.loads((folder / "trial.json").read_text())
    assert not passed
    assert record["finished"]
    assert record["errors"] == {"environment setup": "claude exited 1: out of credit"}
    assert record["handoff_problem"] == "the system wrote no handoff.json"
    assert record["results"]["demo"]["failed_at"] == 1
    assert record["seconds"]["hardware provisioning"] is None
    assert record["system_details"] == {"adapter": "broken"}
    assert record["prompts"]["setup"] == broken.prompts[0]
    assert record["prompts"]["teardown"] == broken.prompts[1]
    assert broken.prompts[1].startswith("I'm done with the environment.")
    assert said[-1].splitlines()[1] == "  hardware provisioning unknown"
    assert said[-1].splitlines()[-1] == f"  saved in {folder}"
    assert said[-1].splitlines()[6:10] == [
        "  environment setup failed: claude exited 1: out of credit",
        "  the system wrote no handoff.json",
        "  demo",
        "    no handoff entry for this task",
    ]


def test_lists_every_artifact_in_the_together_prompt() -> None:
    prompt = render(Trial(CONFIG.systems["claude-code"], TASKS, together=True), CONFIG, "ccb-1")

    assert prompt.endswith(
        "- demo: https://example.org/demo\n- Other: https://example.org/other\n"
    )
    assert "on Chameleon Cloud for the artifacts below" in prompt
    assert "Start the name of everything you create on Chameleon Cloud with ccb-1." in prompt


def test_report_counts_failed_phases_times_and_costs(tmp_path: Path) -> None:
    trials = (
        ("a", None, False, True, 1200, 0.50),
        ("b", 4, False, True, 1800, 0.70),
        ("c", None, False, False, 60, 0.10),
        ("d", 1, True, True, 60, 0.10),
    )
    for name, failed, failure, finished, seconds, cost in trials:
        folder = tmp_path / "claude-code" / "demo" / name
        folder.mkdir(parents=True)
        (folder / "trial.json").write_text(json.dumps({
            "system": "claude-code", "testbed_failure": failure, "finished": finished,
            "seconds": {"environment setup": seconds, "hardware provisioning": None},
            "system_details": {"usage": {
                "setup": {"cost_usd": cost}, "teardown": {"cost_usd": None},
            }},
            "results": {"demo": {"failed_at": failed}},
        }))

    assert report(tmp_path) == [
        "task             system                   trials passed  failed at phase 1 2 3 4 5"
        "  median time  mean cost",
        "demo             claude-code                   2      1                  0 0 0 1 0"
        "       25m00s      $0.60",
        "Left out 1 trials marked testbed_failure.",
        "Left out 1 unfinished trials.",
    ]


RECORD: dict[str, Any] = {
    "seconds": {
        "hardware provisioning": 362,
        "environment setup": 1398,
        "grading": 65,
        "teardown": 165,
    },
    "errors": {},
    "handoff_problem": None,
    "results": {"demo": {
        "failed_at": 2,
        "problem": None,
        "phases": {1: True, 2: False, 3: True, 4: True, 5: True},
        "checks": [
            {"id": "ubuntu", "phase": 1, "description": "Ubuntu is installed",
             "comparator": "prefix", "expected": "Ubuntu 24.04",
             "passed": True, "measured": "Ubuntu 24.04"},
            {"id": "cpu_count", "phase": 1, "description": "CPU count",
             "comparator": None, "expected": None, "passed": None, "measured": 96},
            {"id": "conda", "phase": 2, "description": "conda is on the PATH",
             "comparator": "exit", "expected": 0, "passed": False, "measured": 1},
            {"id": "rfuse-commit", "phase": 3, "description": "RFUSE is at d9f1df6",
             "comparator": "eq", "expected": "d9f1df6", "passed": False, "measured": None},
            {"id": "fxmark-built", "phase": 3, "description": "fxmark is built",
             "comparator": "kind", "expected": "file", "path": "/home/cc/rfuse/bin/fxmark",
             "passed": False, "measured": "missing"},
            {"id": "results", "phase": 3, "description": "results is a folder",
             "comparator": "kind", "expected": "dir", "path": "/home/cc/rfuse/results",
             "passed": False, "measured": "file"},
        ],
    }},
}


def test_summary_lists_times_and_failed_checks() -> None:
    assert summary(RECORD, verbose=False) == [
        "  hardware provisioning   6m02s",
        "  environment setup      23m18s",
        "  grading                 1m05s",
        "  teardown                2m45s",
        "  total                  33m10s",
        "  demo",
        "    phase 1 hardware provisioning pass",
        "    phase 2 software env          FAIL",
        "      FAIL  conda                wanted exit 0, found exit 1",
        "    phase 3 artifact build        pass",
        "      FAIL  rfuse-commit         wanted d9f1df6, found nothing",
        "      FAIL  fxmark-built         no file at /home/cc/rfuse/bin/fxmark",
        "      FAIL  results              wanted a folder at /home/cc/rfuse/results, found a file",
        "    phase 4 login provided        pass",
        "    phase 5 teardown              pass",
    ]


def test_verbose_summary_lists_every_check() -> None:
    assert summary(RECORD, verbose=True)[6:9] == [
        "    phase 1 hardware provisioning pass",
        "      pass  ubuntu               wanted starting with Ubuntu 24.04, found Ubuntu 24.04",
        "      -     cpu_count            found 96",
    ]


def test_provisioning_lasts_until_the_last_host_boots() -> None:
    assert step_seconds(1000, 2760, 2825, 2990, ups=[300, 362]) == {
        "hardware provisioning": 362,
        "environment setup": 1398,
        "grading": 65,
        "teardown": 165,
    }


def test_says_how_long_a_step_has_run_and_what_the_system_is_doing() -> None:
    said: list[str] = []
    ticked = threading.Event()

    def say(line: str) -> None:
        said.append(line)
        ticked.set()

    with progress(say, "[claude-code demo] setting up", lambda: "The lease is active.", 0.01):
        assert ticked.wait(5)

    assert said[0] == "[claude-code demo] setting up, 0m00s: The lease is active."


class HandingOff(BrokenAdapter):
    """A system that writes a handoff, then deletes it when it tears down."""

    def __init__(self, workdir: Path) -> None:
        super().__init__()
        self.handoff = workdir / "handoff.json"

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        self.handoff.write_text(json.dumps({"hosts": [{"artifact": "demo", "repo": "~/demo"}]}))

    def teardown(self, prompt: str, time_cap_s: int) -> None:
        self.handoff.unlink()


def test_keeps_the_handoff_the_system_deletes_at_teardown(tmp_path: Path) -> None:
    config = replace(CONFIG, results_dir=tmp_path)

    def make(system: System, config: Config, folder: Path) -> Adapter:
        return HandingOff(folder / "workdir")

    trial = Trial(config.systems["claude-code"], TASKS[:1], together=False)
    folder = trial_folder(trial, config)
    run_trial(trial, folder, config, lambda _: None, make)

    record = json.loads((folder / "trial.json").read_text())
    assert record["handoff"] == [{"artifact": "demo", "repo": "~/demo"}]


def test_records_the_commit_with_uncommitted_changes_and_each_rubric_hash(
    tmp_path: Path,
) -> None:
    git = [
        "git", "-C", str(tmp_path), "-c", "user.name=alice", "-c", "user.email=alice@example.org",
    ]
    rubric = tmp_path / "rubric.toml"
    rubric.write_text("[[checks]]\n")
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "Add a rubric"], check=True)
    head = subprocess.run(
        [*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
    ).stdout.strip()
    (tmp_path / "notes.txt").write_text("draft")
    task = replace(TASKS[0], rubric_path=rubric)

    found = versions([task], replace(CONFIG, root=tmp_path, private_tasks=tmp_path / "missing"))

    assert found == {
        "cc_bench": f"{head}-dirty",
        "private_tasks": None,
        "rubrics": {"demo": "164228b3f1b235fa0551b521399ca790dbb439ede5915ced16c11bc3a208018b"},
    }


class Reading(BrokenAdapter):
    """A system that reads trial.json when setup starts."""

    def __init__(self, folder: Path) -> None:
        super().__init__()
        self.folder = folder
        self.seen: dict[str, Any] = {}

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        self.seen = json.loads((self.folder / "trial.json").read_text())


def test_saves_the_unfinished_trial_before_setup_starts(tmp_path: Path) -> None:
    config = replace(CONFIG, results_dir=tmp_path)
    trial = Trial(config.systems["claude-code"], TASKS[:1], together=False)
    folder = trial_folder(trial, config)
    reading = Reading(folder)

    run_trial(trial, folder, config, lambda _: None, lambda *_: reading)

    assert reading.seen["finished"] is False
    assert reading.seen["pid"] == os.getpid()
    assert reading.seen["prompts"]["teardown"] == (
        "I'm done with the environment. Tear down everything you created and tell me what, "
        "if anything, is still running. Leave alone anything whose name doesn't start with "
        f"ccb-{folder.name[-6:]}.\n"
    )


class Interrupting(BrokenAdapter):
    """A system that presses Ctrl-C during setup."""

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        os.kill(os.getpid(), signal.SIGINT)


def test_the_first_ctrl_c_starts_no_more_trials(tmp_path: Path) -> None:
    config = replace(CONFIG, results_dir=tmp_path, run=replace(CONFIG.run, parallel=1))
    trials = [Trial(config.systems["claude-code"], [t], together=False) for t in TASKS]
    said: list[str] = []

    ran = run_trials(trials, config, said.append, lambda *_: Interrupting())

    assert [folder.parent.name for folder, _ in ran] == ["demo"]
    assert "Stopping after the running trials finish. Press Ctrl-C again to stop them now." in said


def test_the_second_ctrl_c_kills_the_running_containers_and_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    killed: list[Path] = []
    monkeypatch.setattr(run.container, "kill", killed.append)

    def exit_(code: int) -> None:
        raise SystemExit(code)

    monkeypatch.setattr(run.os, "_exit", exit_)
    said: list[str] = []
    running = {
        Path("results/claude-code/demo/a"): CONFIG.systems["claude-code"],
        Path("results/cloud-conversations/demo/b"): CONFIG.systems["cloud-conversations"],
    }

    with pytest.raises(SystemExit) as stopped:
        stop_now(running, said.append)

    assert stopped.value.code == 130
    assert killed == [Path("results/claude-code/demo/a")]
    assert said == [
        "Stopped. Run cc-bench teardown to tear down what the unfinished trials left running."
    ]


def unfinished(tmp_path: Path, name: str, pid: int) -> Path:
    folder = tmp_path / "claude-code" / "demo" / name
    folder.mkdir(parents=True)
    (folder / "trial.json").write_text(json.dumps({
        "system": "claude-code", "finished": False, "pid": pid,
        "prompts": {"teardown": "Tear it down."},
    }))
    return folder


def test_tears_down_the_unfinished_trials_of_a_run_that_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gone = subprocess.Popen(["true"])
    gone.wait()
    folder = unfinished(tmp_path, "a", gone.pid)
    done = unfinished(tmp_path, "b", gone.pid)
    (done / "trial.json").write_text(json.dumps({"system": "claude-code", "finished": True}))
    killed: list[Path] = []
    monkeypatch.setattr(run.container, "kill", killed.append)
    adapter = BrokenAdapter()
    config = replace(CONFIG, results_dir=tmp_path)

    failed = tear_down_unfinished(config, lambda _: None, lambda *_: adapter)

    record = json.loads((folder / "trial.json").read_text())
    assert failed == 0
    assert killed == [folder]
    assert adapter.recovered
    assert adapter.prompts == ["Tear it down."]
    assert record["torn_down"]["error"] is None


def test_leaves_a_trial_whose_run_is_still_going(tmp_path: Path) -> None:
    folder = unfinished(tmp_path, "a", os.getpid())
    said: list[str] = []
    adapter = BrokenAdapter()

    failed = tear_down_unfinished(
        replace(CONFIG, results_dir=tmp_path), said.append, lambda *_: adapter,
    )

    assert failed == 1
    assert adapter.prompts == []
    assert said == [f"{folder}: still running in process {os.getpid()}. Stop that run first."]


class InterruptingTwice(BrokenAdapter):
    """A system that presses Ctrl-C twice during setup."""

    def setup(self, prompt: str, tasks: list[Task], time_cap_s: int) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.1)
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.1)


def test_the_second_ctrl_c_stops_the_running_trials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped: list[dict[Path, System]] = []
    monkeypatch.setattr(run, "stop_now", lambda running, say: stopped.append(dict(running)))
    config = replace(CONFIG, results_dir=tmp_path, run=replace(CONFIG.run, parallel=1))
    trial = Trial(config.systems["claude-code"], TASKS[:1], together=False)

    run_trials([trial], config, lambda _: None, lambda *_: InterruptingTwice())

    assert [list(running.values()) for running in stopped] == [[config.systems["claude-code"]]]


def test_shows_only_the_start_of_a_long_output() -> None:
    check = {
        "id": "bench", "phase": 3, "description": "The benchmark runs",
        "comparator": "contains", "expected": "PASSED", "passed": False,
    }
    checks = [
        {**check, "measured": "Traceback (most recent call last):\nRuntimeError: no GPU"},
        {**check, "measured": "x" * 80},
    ]
    result = {**RECORD["results"]["demo"], "checks": checks}

    assert summary({**RECORD, "results": {"demo": result}}, verbose=False)[9:11] == [
        "      FAIL  bench                wanted containing PASSED, "
        "found Traceback (most recent call last):",
        "      FAIL  bench                wanted containing PASSED, found " + "x" * 59 + "…",
    ]
