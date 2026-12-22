# Configuration

Settings are in `etc/config.toml`. Pass `--config` to use another file.

## Top level

| Setting | Value |
|---|---|
| `private_tasks` | The `cc-bench-tasks` checkout, relative to the repo |
| `results_dir` | Where `run` writes trials, relative to the repo |
| `testbed` | The testbed the prompts name |
| `ssh_connect_timeout_s` | SSH connect timeout, in seconds |
| `probe_timeout_s` | Time limit for one run of a rubric on a host, in seconds |
| `poll_s` | Seconds between checks on something running |

## [validate]

| Setting | Value |
|---|---|
| `setup_timeout_s` | Time limit for `setup.sh`, reboots included, in seconds |
| `setup_starts` | Times `setup.sh` may start, first run included |
| `fetch_timeout_s` | Time limit for each step of copying a file to the host, in seconds |

## [run]

| Setting | Value |
|---|---|
| `runs` | Trials of each task on each system. `--runs` overrides it. |
| `parallel` | Trials running at once |
| `teardown_cap_s` | Time the system gets to tear down, in seconds |
| `teardown_wait_s` | Time after teardown for the hosts to stop answering SSH, in seconds |
| `progress_s` | Time between progress lines while a trial runs, in seconds |

A task's `time_cap_s` limits its setup. A `--together` trial gets the sum of its tasks' caps.

## [container]

Used by every system with `adapter = "container"`.

| Setting | Value |
|---|---|
| `image` | The agent image's tag |
| `env` | Environment variables to pass into the container, by name |
| `mounts` | Files to mount read-only, as `{ src, dst }`. `src` may start with `~`. |

Mount whatever the testbed login needs. The agent's home folder is `/home/agent`.

## [systems.\<name\>]

Name each system with lowercase letters, digits and dashes. The name is the folder under `results_dir`.

For `adapter = "container"`:

| Setting | Value |
|---|---|
| `claude_config` | `plain`, or `testbed-skills` for the testbed-skills plugins |
| `model` | The model `claude` runs |

For `adapter = "cloud-conversations"`:

| Setting | Value |
|---|---|
| `url` | The service's API, as in `http://localhost:8080/api` |
| `max_exchanges` | Replies to send before giving up on getting a description |
