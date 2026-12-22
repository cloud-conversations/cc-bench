"""Summarize trial results by task and system."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from cc_bench.run import PHASES, TRIAL, duration

_FAILED = "failed at phase " + " ".join(str(k) for k in PHASES)


def report(results_dir: Path) -> list[str]:
    """Return the lines of a table: pass rate, failed phase, time and cost per task and system."""
    failures: dict[tuple[str, str], list[int | None]] = defaultdict(list)
    times: dict[tuple[str, str], list[int]] = defaultdict(list)
    costs: dict[tuple[str, str], list[float]] = defaultdict(list)
    skipped = unfinished = 0
    for path in sorted(results_dir.glob(f"*/*/*/{TRIAL}")):
        record = json.loads(path.read_text())
        if record.get("finished") is False:
            unfinished += 1
            continue
        if record["testbed_failure"]:
            skipped += 1
            continue
        seconds = [s for s in record.get("seconds", {}).values() if s is not None]
        cost = _cost(record)
        for task, result in record["results"].items():
            key = (task, record["system"])
            failures[key].append(result["failed_at"])
            if seconds:
                times[key].append(sum(seconds))
            if cost is not None:
                costs[key].append(cost)
    lines = [
        f"{'task':<16} {'system':<24} {'trials':>6} {'passed':>6}  {_FAILED}"
        f"  {'median time':>11}  {'mean cost':>9}"
    ]
    for key, failed in sorted(failures.items()):
        counts = " ".join(str(failed.count(k)) for k in PHASES)
        median = duration(round(statistics.median(times[key]))) if times[key] else "-"
        mean = f"${statistics.mean(costs[key]):.2f}" if costs[key] else "-"
        lines.append(
            f"{key[0]:<16} {key[1]:<24} {len(failed):>6} {failed.count(None):>6}  "
            f"{counts:>{len(_FAILED)}}  {median:>11}  {mean:>9}"
        )
    if skipped:
        lines.append(f"Left out {skipped} trials marked testbed_failure.")
    if unfinished:
        lines.append(f"Left out {unfinished} unfinished trials.")
    return lines


def _cost(record: dict[str, Any]) -> float | None:
    usage = record.get("system_details", {}).get("usage")
    if not usage:
        return None
    spent = [u["cost_usd"] for u in usage.values() if u and u.get("cost_usd") is not None]
    return sum(spent) if spent else None
