"""The cc-bench command."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from cc_bench.config import Config, ConfigError, load_config
from cc_bench.host import SshHost
from cc_bench.report import report
from cc_bench.run import Trial, preflight, run_trials, tear_down_unfinished
from cc_bench.tasks import TaskError, load_task, task_keys
from cc_bench.validate import validate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cc-bench")
    parser.add_argument(
        "--config", type=Path, default=Path("etc/config.toml"),
        help="config file (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "validate", help="check that a rubric fails on a fresh node and passes after setup.sh",
    )
    check.add_argument("--task", required=True, help="folder name under tasks/")
    check.add_argument("--host", required=True, help="user@address of a node you leased")
    check.add_argument("--key", type=Path, help="private key to log in with")
    run = commands.add_parser("run", help="run trials and grade them")
    run.add_argument(
        "--system", action="append", help="a system in etc/config.toml (default: all)",
    )
    run.add_argument("--task", action="append", help="folder name under tasks/ (default: all)")
    run.add_argument("--runs", type=int, help="trials of each task on each system")
    run.add_argument(
        "--together", action="store_true", help="give each system every task in one prompt",
    )
    run.add_argument(
        "--verbose", action="store_true", help="list every check, not just the failed ones",
    )
    commands.add_parser("teardown", help="tear down the trials an interrupted run left unfinished")
    summary = commands.add_parser("report", help="summarize the trials in results_dir")
    summary.add_argument("--results", type=Path, help="results folder (default: results_dir)")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.command == "validate":
            return _validate(args, config)
        if args.command == "run":
            return _run(args, config)
        if args.command == "teardown":
            return 1 if tear_down_unfinished(config, lambda line: print(line, flush=True)) else 0
        for line in report(args.results or config.results_dir):
            print(line)
        return 0
    except (ConfigError, TaskError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def _validate(args: argparse.Namespace, config: Config) -> int:
    task = load_task(args.task, config)
    with tempfile.TemporaryDirectory() as tmp:
        host = SshHost(args.host, args.key, config.ssh_connect_timeout_s, Path(tmp) / "known_hosts")
        problems = validate(task, host, config)
    for problem in problems:
        print(f"FAIL: {problem}")
    if not problems:
        print(f"{task.key} validates.")
    return 1 if problems else 0


def _run(args: argparse.Namespace, config: Config) -> int:
    names = args.system or list(config.systems)
    unknown = [n for n in names if n not in config.systems]
    if unknown:
        raise ConfigError(f"no system {unknown[0]}. Systems: {', '.join(config.systems)}")
    systems = [config.systems[n] for n in names]
    tasks = [load_task(key, config) for key in args.task or task_keys(config)]
    runs = config.run.runs if args.runs is None else args.runs
    if runs < 1:
        raise ConfigError("set --runs to 1 or more")
    problems = preflight(systems, config)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if problems:
        return 2
    groups = [tasks] if args.together else [[t] for t in tasks]
    trials = [
        Trial(system, group, args.together)
        for _ in range(runs) for system in systems for group in groups
    ]
    ran = run_trials(trials, config, verbose=args.verbose)
    if len(ran) < len(trials):
        print(f"Skipped {len(trials) - len(ran)} trials after Ctrl-C.")
        return 130
    return 0 if all(passed for _, passed in ran) else 1
