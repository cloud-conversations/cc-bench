"""Check that a task's rubric fails on a fresh node and passes after its setup.sh."""

from __future__ import annotations

import shlex
import time
from collections.abc import Callable

from experiment_validator import Result

from cc_bench.config import Config, ValidateSettings
from cc_bench.host import SSH_FAILED, Host, phase, probe
from cc_bench.tasks import Task, load_rubric

SCRIPT = "~/cc-bench-setup.sh"
LOG = "~/cc-bench-setup.log"
EXIT = "~/cc-bench-setup.exit"
PID = "~/cc-bench-setup.pid"
# The URL and host path setup.sh asks cc-bench to copy, on one line.
FETCH_REQUEST = "~/cc-bench-fetch"

# setup.sh's exit code for "reboot the host and run me again".
REBOOT = 100
# setup.sh's exit code for "copy the file in FETCH_REQUEST and run me again".
FETCH = 101

_STATUS = (
    "cat /proc/sys/kernel/random/boot_id; "
    f"if [ -f {EXIT} ]; then cat {EXIT}; "
    f'elif kill -0 "$(cat {PID} 2>/dev/null)" 2>/dev/null; then echo running; '
    "else echo stopped; fi"
)


def validate(
    task: Task,
    host: Host,
    config: Config,
    say: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Return what is wrong with the task. An empty list means it validates."""
    home = host.run('printf %s "$HOME"')
    if home.code != 0:
        return [f"cannot log in to the host: {home.stderr.strip()}"]
    repo = f"{home.stdout}/{task.name}"
    rubric = load_rubric(task, repo)

    say("Before setup.sh:")
    before = probe(host, rubric, config.probe_timeout_s)
    _show(before, say)
    problems = [
        f"phase 1 check {r.check.id} fails on this node: lease hardware that passes it"
        for r in before if phase(r.check) == 1 and r.passed is False
    ] + [
        f"phase 3 check {r.check.id} passes before setup.sh: make it fail on a fresh node"
        for r in before if phase(r.check) == 3 and r.passed
    ]
    if problems:
        return problems

    problem = _run_setup(task, host, repo, config, say, sleep, clock)
    if problem:
        return [problem]

    say("After setup.sh:")
    after = probe(host, rubric, config.probe_timeout_s)
    _show(after, say)
    return [
        f"phase {phase(r.check)} check {r.check.id} fails after setup.sh"
        for r in after if r.passed is False
    ]


def _run_setup(
    task: Task,
    host: Host,
    repo: str,
    config: Config,
    say: Callable[[str], None],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> str | None:
    """Run setup.sh to the end, doing what it asks for. Return a problem, or None."""
    copied = host.run(
        f"cat > {SCRIPT} && chmod +x {SCRIPT} && rm -f {LOG}", task.setup_path.read_text(),
    )
    if copied.code != 0:
        return f"cannot copy setup.sh to the host: {copied.stderr.strip()}"
    settings = config.validate
    deadline = clock() + settings.setup_timeout_s
    starts = 0
    start = True
    # The boot ID before a reboot cc-bench asked for, until the host comes back.
    rebooting_from: str | None = None
    while True:
        if start:
            if starts == settings.setup_starts:
                return (
                    f"setup.sh started {starts} times without finishing: "
                    "raise validate.setup_starts"
                )
            starts += 1
            say(f"Starting setup.sh (start {starts}).")
            host.run(_start_command(repo))
            start = False
        sleep(config.poll_s)
        if clock() > deadline:
            return (
                f"setup.sh ran longer than {settings.setup_timeout_s} s: "
                "raise validate.setup_timeout_s"
            )
        status = host.run(_STATUS)
        if status.code == SSH_FAILED:
            continue
        boot, _, state = status.stdout.strip().partition("\n")
        if rebooting_from is not None:
            if boot != rebooting_from:
                rebooting_from = None
                start = True
            continue
        if state == "running":
            continue
        if state == "stopped":
            say("setup.sh stopped without an exit code.")
            start = True
            continue
        if state == str(REBOOT):
            say("setup.sh asked for a reboot.")
            rebooting_from = boot
            host.run(f"rm -f {EXIT} && sudo systemctl reboot")
            continue
        if state == str(FETCH):
            problem = _fetch(host, settings, say)
            if problem:
                return problem
            start = True
            continue
        if state == "0":
            return None
        tail = host.run(f"tail -n 40 {LOG}").stdout
        return f"setup.sh exited {state}. The end of {LOG}:\n{tail}"


def _fetch(host: Host, settings: ValidateSettings, say: Callable[[str], None]) -> str | None:
    request = host.run(f"cat {FETCH_REQUEST}")
    url, _, dest = request.stdout.strip().partition(" ")
    if request.code != 0 or not dest:
        return f"setup.sh exited {FETCH} without writing a URL and a path to {FETCH_REQUEST}"
    say(f"setup.sh could not download {url}. Downloading it here and copying it to the host.")
    got = host.fetch(url, dest, settings.fetch_timeout_s)
    if got.code != 0:
        tail = host.run(f"tail -n 3 {LOG}").stdout
        return (
            f"neither the host nor this machine could download {url}.\n"
            f"The host:\n{tail}This machine:\n{got.stderr.strip()}\n"
            "Run validate again if the error may be transient. "
            f"Otherwise copy the file to {dest} on the host and run validate again."
        )
    host.run(f"rm -f {FETCH_REQUEST}")
    return None


def _start_command(repo: str) -> str:
    inner = f"echo $$ > {PID}; bash {SCRIPT} >> {LOG} 2>&1; echo $? > {EXIT}"
    return (
        f"rm -f {EXIT}; REPO_DIR={shlex.quote(repo)} setsid nohup bash -c {shlex.quote(inner)} "
        "> /dev/null 2>&1 < /dev/null &"
    )


def _show(results: list[Result], say: Callable[[str], None]) -> None:
    for r in results:
        word = {True: "pass", False: "fail", None: "-"}[r.passed]
        measured = "" if r.measured is None else str(r.measured).partition("\n")[0][:60]
        say(f"  {phase(r.check)}  {r.check.id:<32} {word:<5} {measured}")
