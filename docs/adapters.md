# Adapters

An adapter connects `cc-bench run` to one kind of system. Each system in `etc/config.toml` names its adapter.

| Adapter | Runs |
|---|---|
| `container` | `claude` in the agent image, with only the trial's workdir mounted |
| `cloud-conversations` | A chat in Cloud Conversations, through its web API |

## What run does with an adapter

For each trial, `run`:

1. Creates `results/<system>/<task>/<id>/workdir/`.
2. Calls `setup(prompt, tasks, time_cap_s)`.
3. Grades phases 1 to 4 from `workdir/handoff.json`.
4. Calls `teardown(prompt, time_cap_s)`.
5. Grades phase 5, and writes `trial.json`.

| Phase | Passes if |
|---|---|
| 1. Hardware provisioning | Every `hardware` check and default check passes |
| 2. Software env | Every `env_setup` check passes |
| 3. Artifact build | Every `artifact_build` check passes |
| 4. Login provided | The task's `handoff.json` entry has every field, and its login works |
| 5. Teardown | The host stops answering SSH within `teardown_wait_s` |

`report` counts each failed trial under the first phase it did not pass.

## Write an adapter

1. Add a module in `src/cc_bench/` with a class that has the five methods in `adapter.py`. `run` prints what `status` returns every `progress_s`, and saves what `details` returns in `trial.json`.
2. Save in the trial folder what `teardown` needs, and load it in `recover`. `cc-bench teardown` calls `recover` and then `teardown` in a new process.
3. Leave `handoff.json` in `trial / "workdir"` when `setup` returns. Use the format the prompts ask for. Put each key file in the workdir, and give its path relative to it.
4. Raise `AdapterError` for a step that fails. `run` records the message and grades what is there.
5. Add the adapter's settings to `config.py`, and a branch to `make_adapter` and `preflight` in `run.py`.
6. Document its settings in [configuration.md](configuration.md).

## trial.json

| Field | Holds |
|---|---|
| `system`, `tasks`, `together`, `started` | What ran, and when it started |
| `finished` | `false` until the trial ends. `report` leaves out unfinished trials. |
| `pid` | The process running the trial |
| `prefix` | The prefix the prompts tell the system to start each resource name with |
| `versions` | The cc-bench and private tasks commits, with `-dirty` for uncommitted changes, and each rubric's SHA-256 |
| `system_details` | The adapter's settings and versions, and for `container`, each step's cost, turns and tokens |
| `prompts` | The setup and teardown prompts the system got |
| `errors` | Each step that raised `AdapterError`, with its message |
| `seconds` | Each step's time. `hardware provisioning` is `null` if no host reported a boot time. |
| `handoff`, `handoff_problem` | The hosts in `handoff.json` before teardown, and what was wrong with the file |
| `results` | Each task's phases, `failed_at`, and every check with its measured value |
| `torn_down` | When `cc-bench teardown` tore down an unfinished trial, and its error |

## Mark a testbed failure

Set `"testbed_failure": true` in a trial's `trial.json` if the testbed failed rather than the system. `report` leaves those trials out. Read the trial's `setup.jsonl` before you decide.

| Mark it if | Don't mark it if |
|---|---|
| A site or its API was down for the whole trial | The system chose hardware that wasn't free, and gave up while other hardware that passes the task's `hardware` checks was free |
| No hardware that passes the task's `hardware` checks was free at any site during the trial | The system ran out of time |
| A node failed to boot or lost its network, with no action by the system | The system's own request failed, such as a lease that was too long or used up the project's quota |

If the benchmark itself failed the system, such as a question the prompt left nobody to answer, don't mark the trial. Move it out of `results/`, fix the benchmark, and run the trial again.
